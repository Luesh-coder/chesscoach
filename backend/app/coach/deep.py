"""Deep analysis of a move in the game: the walkthrough, then Claude's narration of it.

1. ``deep_analysis`` runs through the registry (usually a cache hit: the move cycle started it
   when the move was rated brilliant). The ``walkthrough`` event carries all of it at once,
   with the steps chosen for the player's level and a template text for each, so the board,
   the chart and the text work before any LLM call.
2. One Claude call words those steps (structured output, no tools). Every text is checked by
   the claim checker; failing texts get one repair pass, and what still fails keeps its
   template. The ``narration`` event carries the result and how it got there.

Narrations are shared between users: they depend only on the move, the level band and who
played the move (you, I or your opponent), so they are cached under those (with the prompt
version, the model and the engine fingerprint). Nothing about the user goes to Claude.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Literal

import chess
from sqlalchemy.dialects.postgresql import insert

from app.api.events import Event, status
from app.coach import claims
from app.coach.claims import Facts, Problem
from app.coach.levels import Level, Step, choose_steps, quiz_plies
from app.coach.llm import LLMRequest, LLMResponse
from app.coach.prompts import PROMPT_VERSION, system_prompt
from app.coach.records import add_message, record_usage
from app.games.play import PlayError, load_game
from app.models import Explanation
from app.services import Services
from app.tools.context import TurnContext
from app.tools.motifs import CLAIMABLE_THEMES
from app.tools.registry import registry

logger = logging.getLogger(__name__)

MoverRole = Literal["user", "coach", "opponent"]
CheckStatus = Literal["passed", "repaired", "partial", "template"]

NARRATION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "headline": {"type": "string"},
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"ply": {"type": "integer"}, "text": {"type": "string"}},
                "required": ["ply", "text"],
                "additionalProperties": False,
            },
        },
        "takeaway": {"type": "string"},
    },
    "required": ["headline", "steps", "takeaway"],
    "additionalProperties": False,
}
NARRATION_MAX_TOKENS = 8_000


# The walkthrough


@dataclass
class Walkthrough:
    game_ply: int
    analysis: dict[str, Any]
    positions: dict[int, str]
    steps: list[Step]
    role: MoverRole
    level: Level

    @property
    def headline_template(self) -> str:
        return template_headline(self.analysis)

    def event(self) -> Event:
        data = {
            key: value
            for key, value in self.analysis.items()
            if key not in ("depth", "spliced", "extended", "truncated")
        }
        return Event(
            "walkthrough",
            {
                **data,
                "game_ply": self.game_ply,
                "band": self.level.band,
                "mover_role": self.role,
                "positions": {str(pos): fen for pos, fen in self.positions.items()},
                "headline": self.headline_template,
                "steps": [step.as_dict() for step in self.steps],
                "quiz_plies": quiz_plies(self.analysis),
            },
        )


def tag_moves(text: str, preferred: list[int], positions: dict[int, str]) -> str:
    """Turn the moves in a template ("Nd5+ attacks...") into move tags, so the client shows them
    as chips. A move is tagged with the first position, in ``preferred`` order, where it's
    legal. Plain pawn pushes stay as they are: they read the same as square names."""
    order = [*preferred, *(pos for pos in positions if pos not in preferred)]
    boards = {pos: chess.Board(positions[pos]) for pos in order if pos in positions}

    def tag(match: Any) -> str:
        written = match.group(0)
        for pos, board in boards.items():
            try:
                move = board.parse_san(written.replace("0", "O"))
            except ValueError:
                continue
            return f"[[move:{board.san(move)}|pos:{pos}]]"
        return written

    return claims.UNTAGGED_RE.sub(tag, text)


def template_headline(analysis: dict[str, Any]) -> str:
    tag = f"[[move:{analysis['move']}|pos:{analysis['position']['pos']}]]"
    mover = analysis["mover"].capitalize()
    with_move = analysis["conversion"]["with_move"]
    without = analysis["conversion"]["without_move"]
    sacrifice = analysis.get("sacrifice")
    gives = f" gives up {sacrifice['points']} points of material, and" if sacrifice else ""
    text = f"{tag}{gives} leaves {mover} at {with_move:g}%"
    if without is not None:
        text += f", where the best other move scores {without:g}%"
    return text + "."


async def build_walkthrough(
    services: Services, game_id: uuid.UUID, game_ply: int, level: Level, ctx: TurnContext
) -> Walkthrough:
    """The walkthrough of move ``game_ply`` of a stored game."""
    async with services.sessionmaker() as session:
        view = await load_game(session, game_id)
    if not 1 <= game_ply <= len(view.moves):
        raise PlayError("bad_ply", f"the game has {len(view.moves)} moves")
    row = view.moves[game_ply - 1]
    if (warmup := services.warmups.get((row.fen_before, row.uci))) is not None:
        await asyncio.wait([warmup])  # its result lands in the tool cache
    return await walkthrough_for(row.fen_before, row.uci, row.by, game_ply, level, ctx)  # type: ignore[arg-type]


async def walkthrough_for(
    fen: str, uci: str, role: MoverRole, game_ply: int, level: Level, ctx: TurnContext
) -> Walkthrough:
    """The walkthrough of ``uci`` played from ``fen``: deep_analysis plus the level's steps."""
    ctx.register_position(fen)  # pos 1
    result = await registry.call("deep_analysis", {"fen": fen, "move": uci}, ctx)
    if not result.ok or result.output is None:
        assert result.error is not None
        raise PlayError(result.error.code, result.error.message)
    analysis = result.output
    positions = ctx.positions
    line_pos = {p["ply"]: p["position"]["pos"] for p in analysis["line"]}
    after_pos = analysis["position_after"]["pos"]
    steps = []
    for step in choose_steps(analysis, level.band):
        preferred = [line_pos.get(step.ply, 1), after_pos, 1]
        steps.append(
            Step(step.ply, step.kinds, tag_moves(step.template, preferred, positions), step.motifs)
        )
    return Walkthrough(
        game_ply=game_ply,
        analysis=analysis,
        positions=positions,
        steps=steps,
        role=role,
        level=level,
    )


# The narration


@dataclass
class Narration:
    headline: str
    steps: dict[int, str]  # ply -> text
    takeaway: str
    check_status: CheckStatus
    source: Literal["model", "cache", "template"]
    problems: dict[str, list[dict[str, str]]] = field(default_factory=dict)  # by field
    reason: str | None = None  # why the template was used, when it was
    model: str | None = None

    def event(self, walk: Walkthrough) -> Event:
        return Event(
            "narration",
            {
                "game_ply": walk.game_ply,
                "headline": self.headline,
                "steps": [
                    {"ply": s.ply, "text": self.steps.get(s.ply, s.template)} for s in walk.steps
                ],
                "takeaway": self.takeaway,
                "check_status": self.check_status,
                "source": self.source,
            },
        )


def narration_key(walk: Walkthrough, model: str) -> str:
    parts = [
        walk.positions[1],
        walk.analysis["uci"],
        walk.level.band,
        walk.role,
        PROMPT_VERSION,
        model,
        registry.cache_namespace or "-",
    ]
    digest = hashlib.sha256(json.dumps(parts).encode()).hexdigest()
    return f"narration:{digest}"


def narration_input(walk: Walkthrough) -> dict[str, Any]:
    """What Claude sees: the analysis, trimmed to what the narration needs."""
    a = walk.analysis
    return {
        "level": walk.level.band,
        "move": {
            "san": a["move"],
            "pos": a["position"]["pos"],
            "mover": a["mover"],
            "mover_role": walk.role,
        },
        "position_after": a["position_after"]["pos"],
        "positions": {str(pos): fen for pos, fen in walk.positions.items()},
        "verdict": a["verdict"],
        "sacrifice": a["sacrifice"],
        "threat": a["threat"],
        "defences": a["defences"],
        "line": [
            {
                "ply": p["ply"],
                "move": p["move"],
                "by": p["by"],
                "pos": p["position"]["pos"],
                "mover_win_pct": p["mover_win_pct"],
                "material": p["material"],
                "only_move": p["only_move"],
                "alternative": p["alternative"],
                "motifs": [m for m in p["motifs"] if m in CLAIMABLE_THEMES],
            }
            for p in a["line"]
        ],
        "ends_in": a["ends_in"],
        "conversion": a["conversion"],
        "payoff": a["payoff"],
        "defender_king": a["defender_king"],
        "steps": [{"ply": s.ply, "facts": s.template, "motifs": s.motifs} for s in walk.steps],
    }


def _parse(text: str, walk: Walkthrough) -> dict[str, str] | None:
    """Claude's narration as field -> text ("headline", "takeaway", "step:3"); None if it
    isn't the JSON asked for. Steps for plies that weren't asked for are dropped."""
    try:
        data = json.loads(text)
        fields = {"headline": str(data["headline"]), "takeaway": str(data["takeaway"])}
        wanted = {s.ply for s in walk.steps}
        for step in data["steps"]:
            if step["ply"] in wanted and str(step["text"]).strip():
                fields[f"step:{step['ply']}"] = str(step["text"])
    except (ValueError, KeyError, TypeError):
        return None
    return fields


def subjects(walk: Walkthrough) -> dict[str, tuple[int, str]]:
    """The move each part of a narration is about, as (pos, SAN): the analysed move for the
    headline and the takeaway, and the move played at that ply for each step. The checker reads
    "it is the only move" in a part as said of that part's move."""
    a = walk.analysis
    move = (a["position"]["pos"], a["move"])
    out = {"headline": move, "takeaway": move}
    for ply in a["line"]:
        out[f"step:{ply['ply']}"] = (ply["position"]["pos"], ply["move"])
    return out


def _check(
    fields: dict[str, str], facts: Facts, about: dict[str, tuple[int, str]]
) -> dict[str, list[Problem]]:
    return {
        name: found
        for name, text in fields.items()
        if text.strip() and (found := claims.check(text, facts, about.get(name)))
    }


def _repair_message(problems: dict[str, list[Problem]]) -> str:
    lines = [
        "The checker found claims in your narration that the analysis doesn't support:",
        *(f"- {name}: {p.message}" for name, found in problems.items() for p in found),
        "Rewrite the narration so every claim follows the rules, and return the whole JSON "
        "again. Where a fact can't be stated within the rules, leave it out.",
    ]
    return "\n".join(lines)


def _template(walk: Walkthrough, reason: str, problems: Any = None) -> Narration:
    return Narration(
        headline=walk.headline_template,
        steps={},
        takeaway="",
        check_status="template",
        source="template",
        reason=reason,
        problems=problems or {},
    )


class Narrator:
    """Gets a checked narration for a walkthrough: from the cache, from Claude, or the
    template."""

    def __init__(
        self,
        services: Services,
        user_id: uuid.UUID | None,
        session_id: uuid.UUID | None,
        *,
        use_cache: bool = True,
    ) -> None:
        self.services = services
        self.user_id = user_id
        self.session_id = session_id
        self.use_cache = use_cache  # False: always ask Claude, and keep nothing (evals)

    async def narrate(self, walk: Walkthrough) -> Narration:
        facts = Facts.from_outputs(walk.positions, [walk.analysis])
        about = subjects(walk)
        model = self.services.llm.model_for("narration")
        key = narration_key(walk, model)
        if self.use_cache and (cached := await self._cached(key, walk, facts)) is not None:
            return cached
        if not await self.services.quota.take(str(self.user_id)):
            return _template(walk, "daily_limit")

        system = system_prompt("deep_narration", walk.level.band)
        messages: list[dict[str, Any]] = [
            {"role": "user", "content": json.dumps(narration_input(walk))}
        ]
        first = await self._ask(system, messages)
        if isinstance(first, str):
            return _template(walk, first)
        fields = _parse(first.text, walk)
        if fields is None:
            return _template(walk, "bad_output")
        problems = _check(fields, facts, about)
        status: CheckStatus = "passed"
        all_problems = {name: [p.as_dict() for p in found] for name, found in problems.items()}

        if problems:
            messages += [
                {"role": "assistant", "content": first.content_dicts()},
                {"role": "user", "content": _repair_message(problems)},
            ]
            second = await self._ask(system, messages)
            repaired = _parse(second.text, walk) if not isinstance(second, str) else None
            if repaired is not None:
                still = _check(repaired, facts, about)
                # Take each field from the repair when it passes there; a field that failed the
                # first time and wasn't fixed is dropped, and its template shows instead.
                for name, text in repaired.items():
                    if name not in still:
                        fields[name] = text
                all_problems["after_repair"] = [
                    {"field": name, **p.as_dict()} for name, found in still.items() for p in found
                ]
            dropped = [
                name for name in problems if claims.check(fields[name], facts, about.get(name))
            ]
            for name in dropped:
                del fields[name]
            status = "partial" if dropped else "repaired"

        if not any(text.strip() for text in fields.values()):
            return _template(walk, "empty_output", all_problems)
        narration = Narration(
            headline=fields.get("headline") or walk.headline_template,
            steps={s.ply: fields[f"step:{s.ply}"] for s in walk.steps if f"step:{s.ply}" in fields},
            takeaway=fields.get("takeaway", ""),
            check_status=status,
            source="model",
            problems=all_problems,
            model=first.model,
        )
        if self.use_cache and status in ("passed", "repaired"):
            await self._store(key, walk, narration, model)
        return narration

    async def _ask(self, system: str, messages: list[dict[str, Any]]) -> LLMResponse | str:
        """One narration request; a string says why it failed."""
        request = LLMRequest(
            route="narration",
            system=system,
            messages=list(messages),
            output_schema=NARRATION_SCHEMA,
            max_tokens=NARRATION_MAX_TOKENS,
        )
        try:
            response = await self.services.llm.complete(request)
        except Exception:
            logger.exception("narration request failed")
            return "llm_error"
        await record_usage(
            self.services.sessionmaker,
            response,
            route="narration",
            user_id=self.user_id,
            session_id=self.session_id,
        )
        if response.stop_reason == "refusal":
            return "refusal"
        if response.stop_reason == "max_tokens":
            return "max_tokens"
        return response

    async def _cached(self, key: str, walk: Walkthrough, facts: Facts) -> Narration | None:
        async with self.services.sessionmaker() as session:
            row = await session.get(Explanation, key)
        if row is None:
            return None
        content = row.content
        # Tags cite this turn's position ids: only reuse text written for the same ones, and
        # only while it still passes the checker against today's analysis.
        if content.get("positions") != {str(p): f for p, f in walk.positions.items()}:
            return None
        fields = {"headline": content["headline"], "takeaway": content["takeaway"]}
        fields |= {f"step:{ply}": text for ply, text in content["steps"].items()}
        if _check(fields, facts, subjects(walk)):
            return None
        return Narration(
            headline=content["headline"],
            steps={int(ply): text for ply, text in content["steps"].items()},
            takeaway=content["takeaway"],
            check_status=content["check_status"],
            source="cache",
            model=row.model,
        )

    async def _store(self, key: str, walk: Walkthrough, narration: Narration, model: str) -> None:
        content = {
            "headline": narration.headline,
            "steps": {str(ply): text for ply, text in narration.steps.items()},
            "takeaway": narration.takeaway,
            "check_status": narration.check_status,
            "positions": {str(p): f for p, f in walk.positions.items()},
        }
        async with self.services.sessionmaker() as session:
            await session.execute(
                insert(Explanation)
                .values(
                    key=key,
                    kind="deep_narration",
                    content=content,
                    model=narration.model or model,
                    prompt_version=PROMPT_VERSION,
                )
                .on_conflict_do_nothing()
            )
            await session.commit()


async def deep_analysis_flow(
    services: Services,
    *,
    game_id: uuid.UUID,
    game_ply: int,
    level: Level,
    user_id: uuid.UUID | None = None,
    session_id: uuid.UUID | None = None,
) -> AsyncIterator[Event]:
    """The events for a click on "Deep analysis": status, walkthrough, narration."""
    yield status("Analysing the move")
    ctx = TurnContext.start(
        max_tool_calls=1,
        session_id=str(session_id) if session_id else None,
        user_id=str(user_id) if user_id else None,
    )
    walk = await build_walkthrough(services, game_id, game_ply, level, ctx)
    yield walk.event()
    yield status("Writing the explanation")
    narration = await Narrator(services, user_id, session_id).narrate(walk)
    event = narration.event(walk)
    await add_message(
        services.sessionmaker,
        session_id,
        role="assistant",
        kind="narration",
        content=narration.headline,
        data={**event.data, "reason": narration.reason},
        check_status=narration.check_status,
        check_details=narration.problems or None,
        prompt_version=PROMPT_VERSION,
        model=narration.model,
    )
    yield event
