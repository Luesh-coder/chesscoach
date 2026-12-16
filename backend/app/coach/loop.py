"""Ask mode: the coach answers a question about the game, with tools (design §4.1).

The loop is ours, not the SDK's, so the claim checker sits between Claude and the player:

1. Claude gets the question, the game so far and the current position (pos 1), and may call
   the engine and board tools. Calls in one reply run concurrently and all their results go
   back in one message; failures go back as ``is_error`` results for Claude to work around.
2. The turn is bounded: ``TurnContext``'s tool-call budget, ``TURN_TIMEOUT_S`` of wall clock and
   ``MAX_REQUESTS`` model requests.
3. The answer is checked against the turn's tool results. A failing answer gets one repair
   request; if that fails too the player gets a plain fallback, never the unchecked text.
4. ``show_on_board`` calls become ``ui_event``s, sent with the answer once it has passed.

Everything is stored in ``coach_messages`` (tool calls with their results, the answer with its
check) and every request in ``llm_usage``.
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
    "show_on_board": "Setting up the board",
}

SHOW_ON_BOARD: dict[str, Any] = {
    "name": "show_on_board",
    "description": (
        "Show a position on the player's board, with arrows and highlighted squares, to "
        "illustrate your answer. It doesn't change the game. 'pos' is a position id from this "
        "turn (1 is the current position). Arrows are drawn from square to square, such as "
        "{from: 'g5', to: 'f7'}. The board is shown with your answer, after it is checked."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "pos": {"type": "integer", "minimum": 1},
            "arrows": {
                "type": "array",
                "maxItems": 8,
                "items": {
                    "type": "object",
                    "properties": {
                        "from": {"type": "string", "pattern": "^[a-h][1-8]$"},
                        "to": {"type": "string", "pattern": "^[a-h][1-8]$"},
                    },
                    "required": ["from", "to"],
                    "additionalProperties": False,
                },
            },
            "highlights": {
                "type": "array",
                "maxItems": 16,
                "items": {"type": "string", "pattern": "^[a-h][1-8]$"},
            },
        },
        "required": ["pos"],
        "additionalProperties": False,
    },
}
MAX_BOARD_CALLS = 3


def _squares(values: Any, limit: int) -> list[str]:
    if not isinstance(values, list) or len(values) > limit:
        raise ValueError(f"at most {limit} squares")
    out = []
    for value in values:
        if not isinstance(value, str) or value not in chess.SQUARE_NAMES:
            raise ValueError(f"{value!r} is not a square")
        out.append(value)
    return out


def show_on_board(args: dict[str, Any], ctx: TurnContext) -> Event:
    """Validate a show_on_board call (ValueError if it's wrong) and build its ui_event."""
    pos = args.get("pos")
    if not isinstance(pos, int) or pos not in ctx.positions:
        raise ValueError(f"no position {pos} in this turn; known: {sorted(ctx.positions)}")
    arrows = args.get("arrows") or []
    if not isinstance(arrows, list) or len(arrows) > 8:
        raise ValueError("at most 8 arrows")
    pairs = []
    for arrow in arrows:
        if not isinstance(arrow, dict):
            raise ValueError("an arrow is {from, to}")
        start, end = _squares([arrow.get("from"), arrow.get("to")], 2)
        pairs.append({"from": start, "to": end})
    highlights = _squares(args.get("highlights") or [], 16)
    return Event(
        "ui_event",
        {
            "type": "show_on_board",
            "pos": pos,
            "fen": ctx.positions[pos],
            "arrows": pairs,
            "highlights": highlights,
        },
    )


@dataclass
class GameContext:
    """What the coach is told about the game: positions and moves only, nothing personal."""

    start_fen: str
    moves_san: list[str]
    user_color: str  # "white" or "black"

    @property
    def current_fen(self) -> str:
        board = chess.Board(self.start_fen)
        for san in self.moves_san:
            board.push_san(san)
        return board.fen()

    def describe(self) -> str:
        board = chess.Board(self.start_fen)
        numbered = []
        for san in self.moves_san:
            number = board.fullmove_number
            if board.turn == chess.WHITE:
                numbered.append(f"{number}. {san}")
            elif not numbered:
                numbered.append(f"{number}... {san}")
            else:
                numbered.append(san)
            board.push_san(san)
        lines = [
            f"The player has {self.user_color}; you, the coach, play the other side.",
            f"Moves so far: {' '.join(numbered) if numbered else '(none)'}",
            f"Current position (pos 1): {board.fen()}, {'white' if board.turn else 'black'} "
            "to move.",
        ]
        if self.start_fen != chess.STARTING_FEN:
            lines.insert(1, f"The game started from: {self.start_fen}")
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
            initial_fen=self.game.current_fen,
            max_tool_calls=MAX_TOOL_CALLS,
            allowed_tools=frozenset(ASK_TOOLS),
            session_id=str(self.session_id) if self.session_id else None,
            user_id=str(self.user_id) if self.user_id else None,
        )
        self.outputs: list[dict[str, Any]] = []  # successful tool outputs, for the checker
        self.board_events: list[Event] = []
        self.model: str | None = None

    # The loop

    async def run(self, emit: Emit) -> None:
        if not await self.services.quota.take(str(self.user_id)):
            await self._answer(emit, DAILY_LIMIT, "template", {"reason": "daily_limit"})
            return
        emit(status("Thinking"))
        try:
            async with asyncio.timeout(TURN_TIMEOUT_S):
                text, check_status, details = await self._converse(emit)
        except TimeoutError:
            text, check_status, details = TIMED_OUT, "template", {"reason": "timeout"}
        await self._answer(emit, text, check_status, details)

    async def _converse(self, emit: Emit) -> tuple[str, str, dict[str, Any]]:
        system = system_prompt("ask", self.level.band)
        tools = [*registry.definitions(ASK_TOOLS), SHOW_ON_BOARD]
        messages: list[dict[str, Any]] = [
            *self.history[-HISTORY_MESSAGES:],
            {
                "role": "user",
                "content": f"<game>\n{self.game.describe()}\n</game>\n\n"
                f"<question>\n{self.question}\n</question>",
            },
        ]
        first_problems: list[dict[str, str]] | None = None
        for _ in range(MAX_REQUESTS):
            response = await self._request(system, messages, tools)
            if response.stop_reason == "refusal":
                return REFUSED, "template", {"reason": "refusal"}
            if response.stop_reason == "max_tokens":
                return FALLBACK, "template", {"reason": "max_tokens"}
            messages.append({"role": "assistant", "content": response.content_dicts()})
            if response.tool_uses:
                results = await self._run_tools(response.tool_uses, emit)
                messages.append({"role": "user", "content": results})
                continue

            text = response.text.strip()
            facts = Facts.from_outputs(self.ctx.positions, self.outputs)
            problems = claims.check(text, facts) if text else [claims.Problem("empty", "")]
            if not problems:
                if first_problems is None:
                    return text, "passed", {}
                return text, "repaired", {"first_try": first_problems}
            if first_problems is not None:
                details = {"first_try": first_problems, "after_repair": _dicts(problems)}
                return FALLBACK, "template", {"reason": "check_failed", **details}
            first_problems = _dicts(problems)
            messages.append({"role": "user", "content": _repair_message(problems)})
        return FALLBACK, "template", {"reason": "too_many_requests"}

    async def _request(
        self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> LLMResponse:
        request = LLMRequest(
            route="ask", system=system, messages=list(messages), tools=tools, max_tokens=MAX_TOKENS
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
        if use.name == "show_on_board":
            try:
                if len(self.board_events) >= MAX_BOARD_CALLS:
                    raise ValueError(f"at most {MAX_BOARD_CALLS} boards per answer")
                event = show_on_board(use.input, self.ctx)
            except ValueError as exc:
                content, is_error = json.dumps({"error": str(exc)}), True
            else:
                self.board_events.append(event)
                content, is_error = json.dumps({"shown": True}), False
            await self._store_call(use, content, is_error)
            return _tool_result(use.id, content, is_error)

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

    async def _answer(
        self, emit: Emit, text: str, check_status: str, details: dict[str, Any]
    ) -> None:
        board_events = self.board_events if check_status in ("passed", "repaired") else []
        for event in board_events:
            emit(event)
        positions = {str(pos): fen for pos, fen in self.ctx.positions.items()}
        await add_message(
            self.services.sessionmaker,
            self.session_id,
            role="assistant",
            kind="text",
            content=text,
            data={"positions": positions},
            ui_events=[event.data for event in board_events] or None,
            check_status=check_status,
            check_details=details or None,
            prompt_version=PROMPT_VERSION,
            model=self.model,
        )
        emit(Event("text", {"text": text, "check_status": check_status, "positions": positions}))


def _tool_result(tool_use_id: str, content: str, is_error: bool) -> dict[str, Any]:
    block: dict[str, Any] = {"type": "tool_result", "tool_use_id": tool_use_id, "content": content}
    if is_error:
        block["is_error"] = True
    return block


def _dicts(problems: list[claims.Problem]) -> list[dict[str, str]]:
    return [p.as_dict() for p in problems]


def _repair_message(problems: list[claims.Problem]) -> str:
    return "\n".join(
        [
            "Before your answer reaches the player, the checker found claims the tool results "
            "don't support:",
            *(f"- {p.message}" for p in problems),
            "Answer again following the rules. You may call tools to establish a fact first; "
            "where you can't, leave the claim out.",
        ]
    )


async def ask_flow(turn: AskTurn) -> AsyncIterator[Event]:
    async for event in merge(turn.run):
        yield event
