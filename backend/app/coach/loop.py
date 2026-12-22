"""Ask mode: the coach answers a question about the game, with tools (design §4.1).

The loop is ours, not the SDK's, so the claim checker sits between Claude and the player:

1. Claude gets the question, the game so far and the current position (pos 1), or, for a
   question about an earlier move, the positions before and after it; and may call the engine
   and board tools. Calls in one reply run concurrently and all their results go
   back in one message; failures go back as ``is_error`` results for Claude to work around.
2. The turn is bounded: ``TurnContext``'s tool-call budget, ``TURN_TIMEOUT_S`` of wall clock and
   ``MAX_REQUESTS`` model requests.
3. The answer is JSON (``ANSWER_SCHEMA``), laid out by the client as a card: a one-sentence
   summary, up to three points (each may carry a board with arrows, and an engine line the
   player can step through), a next step and a lesson.
4. Every text in it is checked against the turn's tool results, field by field; a board must
   use a position of this turn and a line must follow an engine line a tool returned. A failing
   answer gets one repair request. What still fails after it is dropped (``partial``); if the
   summary fails, the player gets a plain fallback, never the unchecked text.

Everything is stored in ``coach_messages`` (tool calls with their results, the answer with its
check) and every request in ``llm_usage``. The answer's ``content`` is a plain-text flattening,
replayed as history in later turns; the laid-out answer is in ``data["answer"]``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import chess

from app.api.events import Emit, Event, merge, status
from app.coach import claims
from app.coach.claims import Facts
from app.coach.levels import Level
from app.coach.llm import LLMRequest, LLMResponse, ToolUse
from app.coach.prompts import PROMPT_VERSION, system_prompt
from app.coach.records import add_message, record_usage
from app.services import Services
from app.tools.context import TurnContext
from app.tools.registry import registry

logger = logging.getLogger(__name__)

ASK_TOOLS = (
    "analyze_position",
    "evaluate_move",
    "position_features",
    "detect_motifs",
    "deep_analysis",
)
MAX_TOOL_CALLS = 6
MAX_REQUESTS = 8
TURN_TIMEOUT_S = 60
MAX_TOKENS = 16_000
HISTORY_MESSAGES = 12  # earlier questions and answers replayed, as plain text

FALLBACK = (
    "I couldn't back my answer up with the analysis, so I'd rather not guess. "
    "Try asking about a specific move or position."
)
REFUSED = "I can't help with that one. Ask me about the game or a position and I'll dig in."
TIMED_OUT = "That took me too long to work out. Try a narrower question, such as one move."
DAILY_LIMIT = "You've asked all the questions I can answer today. I'll be back tomorrow."

TOOL_STATUS = {
    "analyze_position": "Analysing the position",
    "evaluate_move": "Rating a move",
    "position_features": "Looking at the position",
    "detect_motifs": "Looking for tactics",
    "deep_analysis": "Looking deeper at a move",
}

# The answer. Structured outputs don't enforce array lengths, so the limits are applied here.
MAX_POINTS = 3
MAX_LINE_MOVES = 8
MAX_ARROWS = 8
MAX_HIGHLIGHTS = 16

_SQUARE: dict[str, Any] = {"type": "string", "enum": list(chess.SQUARE_NAMES)}
_BOARD: dict[str, Any] = {
    "type": "object",
    "properties": {
        "pos": {"type": "integer"},
        "arrows": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"from": _SQUARE, "to": _SQUARE},
                "required": ["from", "to"],
                "additionalProperties": False,
            },
        },
        "highlights": {"type": "array", "items": _SQUARE},
    },
    "required": ["pos", "arrows", "highlights"],
    "additionalProperties": False,
}
_LINE: dict[str, Any] = {
    "type": "object",
    "properties": {
        "pos": {"type": "integer"},
        "moves": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["pos", "moves", "notes"],
    "additionalProperties": False,
}
ANSWER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "points": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "board": {"anyOf": [_BOARD, {"type": "null"}]},
                    "line": {"anyOf": [_LINE, {"type": "null"}]},
                },
                "required": ["text", "board", "line"],
                "additionalProperties": False,
            },
        },
        "next_step": {"type": "string"},
        "lesson": {"type": "string"},
    },
    "required": ["summary", "points", "next_step", "lesson"],
    "additionalProperties": False,
}


@dataclass
class Board:
    pos: int
    arrows: list[dict[str, str]]
    highlights: list[str]


@dataclass
class Line:
    pos: int
    moves: list[str]
    notes: list[str]  # one per move, "" for none


@dataclass
class Point:
    text: str
    board: Board | None
    line: Line | None


@dataclass
class Draft:
    """The answer as Claude wrote it, before its boards and lines are resolved."""

    summary: str
    points: list[Point]
    next_step: str
    lesson: str

    def flatten(self) -> str:
        """Plain text, tags kept: stored as the message's content and replayed as history."""
        parts = [self.summary, *(f"- {point.text}" for point in self.points)]
        if self.next_step:
            parts.append(f"Next step: {self.next_step}")
        if self.lesson:
            parts.append(f"Lesson: {self.lesson}")
        return "\n".join(parts)


def _text(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("expected a string")
    return value.strip()


def _parse_board(value: Any) -> Board | None:
    if value is None:
        return None
    pos = value["pos"]
    if not isinstance(pos, int) or isinstance(pos, bool):
        raise TypeError("pos is an integer")
    arrows = [{"from": _text(a["from"]), "to": _text(a["to"])} for a in value["arrows"]]
    highlights = [_text(square) for square in value["highlights"]]
    return Board(pos, arrows[:MAX_ARROWS], highlights[:MAX_HIGHLIGHTS])


def _parse_line(value: Any) -> Line | None:
    if value is None:
        return None
    pos = value["pos"]
    if not isinstance(pos, int) or isinstance(pos, bool):
        raise TypeError("pos is an integer")
    moves = [_text(move) for move in value["moves"]][:MAX_LINE_MOVES]
    notes = [_text(note) for note in value["notes"]][: len(moves)]
    return Line(pos, moves, notes + [""] * (len(moves) - len(notes)))


def parse_answer(text: str) -> Draft | None:
    """Claude's answer, or None if it isn't the JSON asked for. Points past ``MAX_POINTS`` and
    points with no text are dropped."""
    try:
        data = json.loads(text)
        points = []
        for item in data["points"]:
            board, line = _parse_board(item["board"]), _parse_line(item["line"])
            point = Point(_text(item["text"]), board, line)
            if point.text:
                points.append(point)
        return Draft(
            summary=_text(data["summary"]),
            points=points[:MAX_POINTS],
            next_step=_text(data["next_step"]),
            lesson=_text(data["lesson"]),
        )
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def _board_problem(board: Board, positions: dict[int, str]) -> claims.Problem | None:
    if board.pos not in positions:
        return claims.Problem(
            "unknown_position", f"board: no position {board.pos}; known: {sorted(positions)}"
        )
    squares = [s for a in board.arrows for s in (a["from"], a["to"])] + board.highlights
    bad = [s for s in squares if s not in chess.SQUARE_NAMES]
    if bad:
        return claims.Problem("bad_square", f"board: {', '.join(bad)} not a square")
    return None


def _line_problem(line: Line, facts: Facts) -> claims.Problem | None:
    if line.pos not in facts.positions:
        return claims.Problem(
            "unknown_position", f"line: no position {line.pos}; known: {sorted(facts.positions)}"
        )
    if not line.moves or not facts.supports_line(line.pos, line.moves):
        return claims.Problem(
            "unsupported_line",
            f"line {' '.join(line.moves) or '(empty)'} from position {line.pos} doesn't follow "
            "an engine line a tool returned from that position: copy the moves from one",
        )
    return None


def _note_subjects(line: Line, positions: dict[int, str]) -> list[tuple[int, str] | None]:
    """The move each note is about, as (pos, SAN), where this turn has an id for the position it
    is played from; else None."""
    ids = {fen: pos for pos, fen in positions.items()}
    board = chess.Board(positions[line.pos])
    out: list[tuple[int, str] | None] = []
    for san in line.moves:
        move = board.parse_san(san)
        pos = ids.get(board.fen())
        out.append((pos, board.san(move)) if pos is not None else None)
        board.push(move)
    return out


def check_answer(draft: Draft, facts: Facts) -> dict[str, list[claims.Problem]]:
    """Every problem with the answer, by field: "summary", "point 1", "point 1 board",
    "point 1 line", "point 1 note 2", "next_step", "lesson". Empty means it passed."""
    found: dict[str, list[claims.Problem]] = {}

    def text(name: str, value: str, subject: tuple[int, str] | None = None) -> None:
        if value and (problems := claims.check(value, facts, subject)):
            found[name] = problems

    text("summary", draft.summary)
    if not draft.summary:
        found["summary"] = [claims.Problem("empty", "the summary is empty")]
    for i, point in enumerate(draft.points, 1):
        text(f"point {i}", point.text)
        if point.board and (problem := _board_problem(point.board, dict(facts.positions))):
            found[f"point {i} board"] = [problem]
        if point.line:
            if problem := _line_problem(point.line, facts):
                found[f"point {i} line"] = [problem]
            else:
                subjects = _note_subjects(point.line, dict(facts.positions))
                notes = zip(point.line.notes, subjects, strict=True)
                for j, (note, subject) in enumerate(notes, 1):
                    text(f"point {i} note {j}", note, subject)
    text("next_step", draft.next_step)
    text("lesson", draft.lesson)
    return found


def drop_failing(draft: Draft, problems: dict[str, list[claims.Problem]]) -> Draft:
    """The answer without the parts that failed: a point whose text failed goes; a failing
    board, line or note goes and its point stays."""
    points = []
    for i, point in enumerate(draft.points, 1):
        if f"point {i}" in problems:
            continue
        board = None if f"point {i} board" in problems else point.board
        line = None if f"point {i} line" in problems else point.line
        if line is not None:
            notes = [
                "" if f"point {i} note {j}" in problems else note
                for j, note in enumerate(line.notes, 1)
            ]
            line = Line(line.pos, line.moves, notes)
        points.append(Point(point.text, board, line))
    return Draft(
        summary=draft.summary,
        points=points,
        next_step="" if "next_step" in problems else draft.next_step,
        lesson="" if "lesson" in problems else draft.lesson,
    )


def expand(draft: Draft, positions: dict[int, str], user_color: str) -> dict[str, Any]:
    """The checked answer as the client lays it out: boards as FENs, lines as steps."""

    def board_out(board: Board | None) -> dict[str, Any] | None:
        if board is None:
            return None
        return {"fen": positions[board.pos], "arrows": board.arrows, "highlights": board.highlights}

    def line_out(line: Line | None) -> dict[str, Any] | None:
        if line is None:
            return None
        board = chess.Board(positions[line.pos])
        start_fen, steps = board.fen(), []
        for san, note in zip(line.moves, line.notes, strict=True):
            move = board.parse_san(san)
            white = board.turn == chess.WHITE
            by = "user" if white == (user_color == "white") else "coach"
            step = {"san": board.san(move), "uci": move.uci(), "by": by}
            board.push(move)
            steps.append({**step, "fen": board.fen(), "note": note})
        return {"start_fen": start_fen, "steps": steps}

    return {
        "summary": draft.summary,
        "points": [
            {"text": p.text, "board": board_out(p.board), "line": line_out(p.line)}
            for p in draft.points
        ],
        "next_step": draft.next_step,
        "lesson": draft.lesson,
    }


@dataclass
class Reply:
    text: str
    check_status: str
    details: dict[str, Any] = field(default_factory=dict)
    draft: Draft | None = None  # None for the plain templates


START_LABEL = "the starting position"


@dataclass
class GameContext:
    """What the coach is told about the game: positions and moves only, nothing personal.

    ``ply`` is the earlier move the player is looking at (0: the starting position), when the
    question is about that rather than the current position."""

    start_fen: str
    moves_san: list[str]
    user_color: str  # "white" or "black"
    ply: int | None = None

    def fen_after(self, plies: int) -> str:
        board = chess.Board(self.start_fen)
        for san in self.moves_san[:plies]:
            board.push_san(san)
        return board.fen()

    @property
    def current_fen(self) -> str:
        return self.fen_after(len(self.moves_san))

    @property
    def fens(self) -> list[str]:
        """The positions ``describe`` names, in pos id order (ids start at 1)."""
        if self.ply is None:
            return [self.current_fen]
        plies = (max(self.ply - 1, 0), self.ply, len(self.moves_san))
        return list(dict.fromkeys(self.fen_after(n) for n in plies))

    @property
    def label(self) -> str | None:
        """The selected move as "7. Nf3" or "7... Nf6"; None without one."""
        if self.ply is None:
            return None
        if self.ply == 0:
            return START_LABEL
        board = chess.Board(self.fen_after(self.ply - 1))
        dots = "." if board.turn == chess.WHITE else "..."
        return f"{board.fullmove_number}{dots} {self.moves_san[self.ply - 1]}"

    def _numbered(self, start: int, end: int) -> str:
        """Moves ``start`` to ``end`` (as list indices) with their move numbers."""
        board = chess.Board(self.fen_after(start))
        numbered: list[str] = []
        for san in self.moves_san[start:end]:
            number = board.fullmove_number
            if board.turn == chess.WHITE:
                numbered.append(f"{number}. {san}")
            elif not numbered:
                numbered.append(f"{number}... {san}")
            else:
                numbered.append(san)
            board.push_san(san)
        return " ".join(numbered) or "(none)"

    def describe(self) -> str:
        if self.ply is not None:
            return self._describe_selected(self.ply)
        board = chess.Board(self.current_fen)
        lines = [
            f"The player has {self.user_color}; you, the coach, play the other side.",
            f"Moves so far: {self._numbered(0, len(self.moves_san))}",
            f"Current position (pos 1): {board.fen()}, {'white' if board.turn else 'black'} "
            "to move.",
        ]
        if self.start_fen != chess.STARTING_FEN:
            lines.insert(1, f"The game started from: {self.start_fen}")
        return "\n".join(lines)

    def _describe_selected(self, ply: int) -> str:
        fens, total = self.fens, len(self.moves_san)

        def position(name: str, plies: int) -> str:
            fen = self.fen_after(plies)
            turn = "white" if chess.Board(fen).turn else "black"
            return f"{name} (pos {fens.index(fen) + 1}): {fen}, {turn} to move."

        lines = [f"The player has {self.user_color}; you, the coach, play the other side."]
        if self.start_fen != chess.STARTING_FEN:
            lines.append(f"The game started from: {self.start_fen}")
        if ply == 0:
            lines += [
                "The player is looking back at the starting position, and asks about that.",
                position("Selected position", 0),
            ]
        else:
            mover = "white" if chess.Board(self.fen_after(ply - 1)).turn else "black"
            who = "the player" if mover == self.user_color else "the other side"
            lines += [
                f"The player is looking back at an earlier move, {self.label}, played by {who}, "
                "and asks about that.",
                f"Moves before it: {self._numbered(0, ply - 1)}",
                position("Position before it", ply - 1),
                position("Position after it, on the player's board", ply),
            ]
        lines += [
            f"Moves played afterwards: {self._numbered(ply, total)}",
            position("Latest position in the game", total),
        ]
        return "\n".join(lines)


@dataclass
class AskTurn:
    services: Services
    game: GameContext
    question: str
    level: Level
    history: list[dict[str, str]] = field(default_factory=list)  # [{role, content}], plain text
    user_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None

    def __post_init__(self) -> None:
        self.ctx = TurnContext.start(
            max_tool_calls=MAX_TOOL_CALLS,
            allowed_tools=frozenset(ASK_TOOLS),
            session_id=str(self.session_id) if self.session_id else None,
            user_id=str(self.user_id) if self.user_id else None,
        )
        for fen in self.game.fens:
            self.ctx.register_position(fen)
        self.outputs: list[dict[str, Any]] = []  # successful tool outputs, for the checker
        self.model: str | None = None

    # The loop

    async def run(self, emit: Emit) -> None:
        if not await self.services.quota.take(str(self.user_id)):
            await self._answer(emit, Reply(DAILY_LIMIT, "template", {"reason": "daily_limit"}))
            return
        emit(status("Thinking"))
        try:
            async with asyncio.timeout(TURN_TIMEOUT_S):
                reply = await self._converse(emit)
        except TimeoutError:
            reply = Reply(TIMED_OUT, "template", {"reason": "timeout"})
        await self._answer(emit, reply)

    async def _converse(self, emit: Emit) -> Reply:
        system = system_prompt("ask", self.level.band)
        tools = registry.definitions(ASK_TOOLS)
        messages: list[dict[str, Any]] = [
            *self.history[-HISTORY_MESSAGES:],
            {
                "role": "user",
                "content": f"<game>\n{self.game.describe()}\n</game>\n\n"
                f"<question>\n{self.question}\n</question>",
            },
        ]
        first_problems: dict[str, list[dict[str, str]]] | None = None
        for _ in range(MAX_REQUESTS):
            response = await self._request(system, messages, tools)
            if response.stop_reason == "refusal":
                return Reply(REFUSED, "template", {"reason": "refusal"})
            if response.stop_reason == "max_tokens":
                return Reply(FALLBACK, "template", {"reason": "max_tokens"})
            messages.append({"role": "assistant", "content": response.content_dicts()})
            if response.tool_uses:
                results = await self._run_tools(response.tool_uses, emit)
                messages.append({"role": "user", "content": results})
                continue

            draft = parse_answer(response.text)
            facts = Facts.from_outputs(self.ctx.positions, self.outputs)
            problems = check_answer(draft, facts) if draft else _NOT_AN_ANSWER
            if not problems:
                if first_problems is None:
                    return Reply(draft.flatten(), "passed", draft=draft)
                return Reply(draft.flatten(), "repaired", {"first_try": first_problems}, draft)
            if first_problems is not None:
                details = {"first_try": first_problems, "after_repair": _dicts(problems)}
                if draft is None or "summary" in problems:
                    return Reply(FALLBACK, "template", {"reason": "check_failed", **details})
                kept = drop_failing(draft, problems)
                return Reply(kept.flatten(), "partial", details, kept)
            first_problems = _dicts(problems)
            messages.append({"role": "user", "content": _repair_message(problems)})
        return Reply(FALLBACK, "template", {"reason": "too_many_requests"})

    async def _request(
        self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> LLMResponse:
        request = LLMRequest(
            route="ask",
            system=system,
            messages=list(messages),
            tools=tools,
            output_schema=ANSWER_SCHEMA,
            max_tokens=MAX_TOKENS,
        )
        response = await self.services.llm.complete(request)
        self.model = response.model
        await record_usage(
            self.services.sessionmaker,
            response,
            route="ask",
            user_id=self.user_id,
            session_id=self.session_id,
        )
        return response

    async def _run_tools(self, uses: list[ToolUse], emit: Emit) -> list[dict[str, Any]]:
        for label in dict.fromkeys(TOOL_STATUS.get(use.name, "Working") for use in uses):
            emit(status(label))
        return list(await asyncio.gather(*(self._run_tool(use) for use in uses)))

    async def _run_tool(self, use: ToolUse) -> dict[str, Any]:
        result = await registry.call(use.name, use.input, self.ctx, call_id=use.id)
        if result.ok and result.output is not None:
            self.outputs.append(result.output)
        content = result.content()
        await self._store_call(use, content, not result.ok)
        return _tool_result(use.id, content, not result.ok)

    async def _store_call(self, use: ToolUse, content: str, is_error: bool) -> None:
        await add_message(
            self.services.sessionmaker,
            self.session_id,
            role="assistant",
            kind="tool_call",
            tool_name=use.name,
            tool_args=use.input,
            tool_result={"content": json.loads(content), "is_error": is_error},
        )

    async def _answer(self, emit: Emit, reply: Reply) -> None:
        positions = {str(pos): fen for pos, fen in self.ctx.positions.items()}
        answer = None
        if reply.draft is not None:
            answer = expand(reply.draft, dict(self.ctx.positions), self.game.user_color)
        await add_message(
            self.services.sessionmaker,
            self.session_id,
            role="assistant",
            kind="text",
            content=reply.text,
            data={"positions": positions, "answer": answer},
            check_status=reply.check_status,
            check_details=reply.details or None,
            prompt_version=PROMPT_VERSION,
            model=self.model,
        )
        emit(
            Event(
                "text",
                {
                    "text": reply.text,
                    "check_status": reply.check_status,
                    "positions": positions,
                    "answer": answer,
                },
            )
        )


_NOT_AN_ANSWER = {
    "answer": [
        claims.Problem(
            "bad_answer", "the answer must be the JSON object asked for, with every field"
        )
    ]
}


def _tool_result(tool_use_id: str, content: str, is_error: bool) -> dict[str, Any]:
    block: dict[str, Any] = {"type": "tool_result", "tool_use_id": tool_use_id, "content": content}
    if is_error:
        block["is_error"] = True
    return block


def _dicts(problems: dict[str, list[claims.Problem]]) -> dict[str, list[dict[str, str]]]:
    return {name: [p.as_dict() for p in found] for name, found in problems.items()}


def _repair_message(problems: dict[str, list[claims.Problem]]) -> str:
    return "\n".join(
        [
            "Before your answer reaches the player, the checker found claims the tool results "
            "don't support:",
            *(f"- {name}: {p.message}" for name, found in problems.items() for p in found),
            "Answer again with the whole JSON, following the rules. You may call tools to "
            "establish a fact first; where you can't, leave the claim out.",
        ]
    )


async def ask_flow(turn: AskTurn) -> AsyncIterator[Event]:
    async for event in merge(turn.run):
        yield event
