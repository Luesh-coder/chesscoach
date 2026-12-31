"""Claude's summary of a game review, and the player's second try at a mistake.

The review itself is computed (``games.review``); Claude only words a few sentences on top of it.
As with narrations, every text is checked against the engine's results, a failing one gets one
repair request, and what still fails is dropped. A summary is kept in ``explanations``, so
opening the review again costs nothing, and two requests for it at once share one Claude call.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import uuid
from dataclasses import dataclass
from typing import Any

import chess
from sqlalchemy.dialects.postgresql import insert

from app.api.events import EventError
from app.coach import claims
from app.coach.claims import Facts, Problem
from app.coach.levels import Level
from app.coach.llm import LLMRequest, LLMResponse
from app.coach.prompts import PROMPT_VERSION, system_prompt
from app.coach.records import record_usage
from app.games.review import Review
from app.models import Explanation
from app.services import Services
from app.tools.context import TurnContext
from app.tools.engine.winpct import BAD_MOVES
from app.tools.registry import registry
from app.tools.schemas import ToolInputError, parse_move

logger = logging.getLogger(__name__)

ROUTE = "review"
FIELDS = ("overview", "went_well", "work_on", "lesson")
MAX_TOKENS = 8_000
MAX_MISTAKES = 6
STOPPED = ("refusal", "max_tokens")

SUMMARY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {name: {"type": "string"} for name in FIELDS},
    "required": list(FIELDS),
    "additionalProperties": False,
}


# The summary


def summary_input(review: Review, level: Level) -> dict[str, Any]:
    """What Claude sees: the grades, the costliest mistakes and the best finds."""
    game = review.game
    winner = {"1-0": "white", "0-1": "black"}.get(game.result or "")
    result = "draw" if winner is None else "won" if winner == game.user_color else "lost"
    costly = sorted(
        review.moments, key=lambda m: m["win_pct_before"] - m["win_pct_after"], reverse=True
    )[:MAX_MISTAKES]
    grades = review.sides["user"]["grades"]
    return {
        "level": level.band,
        "game": {
            "player_color": game.user_color,
            "player_result": result,
            "ended_by": game.termination,
            "opening": review.opening.name if review.opening else None,
        },
        "grades": {
            name: {k: v for k, v in grade.items() if k not in ("score", "reason")}
            for name, grade in grades.items()
        },
        "mistakes": [
            {
                "number": m["label"],
                "move": m["played"]["san"],
                "pos": m["pos"],
                "rating": m["classification"],
                "win_pct_before": m["win_pct_before"],
                "win_pct_after": m["win_pct_after"],
                "best_move": m["best"]["san"],
                "note": m["note"],
            }
            for m in sorted(costly, key=lambda m: m["ply"])
        ],
        "more_mistakes": len(review.moments) - len(costly),
        "good_moves": review.highlights,
    }


def _key(services: Services, review: Review, level: Level) -> str:
    """Everything the text depends on, and the positions its move tags cite."""
    parts = [
        summary_input(review, level),
        list(review.positions.items()),
        PROMPT_VERSION,
        services.llm.model_for(ROUTE),
    ]
    return f"game_review:{hashlib.sha256(json.dumps(parts).encode()).hexdigest()}"


def _parse(text: str) -> dict[str, str] | None:
    try:
        data = json.loads(text)
        return {name: str(data[name]).strip() for name in FIELDS}
    except (ValueError, KeyError, TypeError):
        return None


def _facts(review: Review) -> Facts:
    facts = Facts.from_outputs(review.positions, review.outputs)
    if review.game.termination == "checkmate":
        facts.themes.add("mate")  # how the game ended, whatever the moves cited show
    return facts


def _check(fields: dict[str, str], review: Review) -> dict[str, list[Problem]]:
    facts = _facts(review)
    # An opening's name isn't a claim: "Pin Variation" names no tactic. Whole or in part.
    name = review.opening.name if review.opening else ""
    names = [part for part in (name, *re.split(r"[:,] ", name)) if part]

    def problems(text: str) -> list[Problem]:
        for part in names:
            text = text.replace(part, "opening")
        return claims.check(text, facts)

    found = {field: problems(text) for field, text in fields.items()}
    return {field: wrong for field, wrong in found.items() if wrong}


def _repair_message(problems: dict[str, list[Problem]]) -> str:
    lines = [f"- {name}: {p.message}" for name, found in problems.items() for p in found]
    return (
        "The checker rejected parts of the summary:\n"
        + "\n".join(lines)
        + "\nRewrite them using only what the review says, and return the whole JSON again."
    )


def _out(content: dict[str, Any], review: Review) -> dict[str, Any]:
    positions = {str(pos): fen for pos, fen in review.positions.items()}
    return {**content, "positions": positions}


async def saved_summary(services: Services, review: Review, level: Level) -> dict[str, Any] | None:
    """The summary written earlier for this very review, if there is one."""
    key = _key(services, review, level)
    async with services.sessionmaker() as session:
        row = await session.get(Explanation, key)
    return None if row is None else _out(row.content, review)


@dataclass(frozen=True)
class Written:
    content: dict[str, Any] | None
    reason: str | None = None  # why there is no summary


async def write_summary(
    services: Services,
    review: Review,
    level: Level,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
) -> tuple[dict[str, Any] | None, str | None]:
    """The saved summary, else a new one from Claude; or None and why."""
    if (saved := await saved_summary(services, review, level)) is not None:
        return saved, None
    key = _key(services, review, level)
    task = services.summaries.get(key)
    if task is None:
        task = services.tasks.spawn(
            _write(services, review, level, key, user_id, session_id), name=f"review:{session_id}"
        )
        services.summaries[key] = task
        task.add_done_callback(lambda _: services.summaries.pop(key, None))
    # Shielded: a player who leaves the page finds the summary when they come back.
    written: Written = await asyncio.shield(task)
    return (_out(written.content, review) if written.content else None), written.reason


async def _write(
    services: Services,
    review: Review,
    level: Level,
    key: str,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
) -> Written:
    if not await services.quota.take(str(user_id)):
        return Written(None, "daily_limit")
    system = system_prompt("game_review", level.band)
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": json.dumps(summary_input(review, level))}
    ]

    async def ask() -> LLMResponse | str:
        request = LLMRequest(
            route=ROUTE,
            system=system,
            messages=list(messages),
            output_schema=SUMMARY_SCHEMA,
            max_tokens=MAX_TOKENS,
        )
        try:
            response = await services.llm.complete(request)
        except Exception:
            logger.exception("game review request failed")
            return "llm_error"
        await record_usage(
            services.sessionmaker, response, route=ROUTE, user_id=user_id, session_id=session_id
        )
        return response.stop_reason if response.stop_reason in STOPPED else response

    first = await ask()
    if isinstance(first, str):
        return Written(None, first)
    fields = _parse(first.text)
    if fields is None:
        return Written(None, "bad_output")
    status = "passed"
    if problems := _check(fields, review):
        messages += [
            {"role": "assistant", "content": first.content_dicts()},
            {"role": "user", "content": _repair_message(problems)},
        ]
        second = await ask()
        repaired = _parse(second.text) if not isinstance(second, str) else None
        if repaired is not None:
            # Only the parts that failed are replaced: the others already passed.
            fields |= {name: repaired[name] for name in problems}
        still = _check(fields, review)
        fields |= dict.fromkeys(still, "")
        status = "partial" if still else "repaired"
        logger.info("game review: %s", {name: [p.code for p in ps] for name, ps in still.items()})
    if not any(fields.values()):
        return Written(None, "empty_output")

    content = {**fields, "check_status": status}
    async with services.sessionmaker() as session:
        await session.execute(
            insert(Explanation)
            .values(
                key=key,
                kind="game_review",
                content=content,
                model=first.model,
                prompt_version=PROMPT_VERSION,
            )
            .on_conflict_do_nothing()
        )
        await session.commit()
    return Written(content)


# A second try


async def retry_move(services: Services, review: Review, ply: int, uci: str) -> dict[str, Any]:
    """Judge the player's second try at one of their mistakes. The answer never names the better
    move: they may want to try again."""
    judged = review.judged.get(ply)
    if judged is None or not any(m["ply"] == ply for m in review.moments):
        raise EventError("bad_ply", "there is no mistake to retry at that move")
    board: chess.Board = judged.before
    try:
        move = parse_move(board, uci)
    except ToolInputError as exc:
        raise EventError("illegal_move", exc.message, **exc.details) from None

    e = judged.evaluation
    san = board.san(move)
    if san == e["best_move"]:
        rating, pct = "best", e["mover_win_pct_before"]
        text = f"{san} is the move: it keeps {pct:g}%."
    elif move == judged.move:
        rating, pct = e["classification"], e["mover_win_pct_after"]
        text = f"{san} is what you played. Look for something else."
    else:
        async with services.engines.take(2):
            result = await registry.call(
                "evaluate_move",
                {"fen": board.fen(), "move": move.uci()},
                TurnContext(max_tool_calls=1),
            )
        if not result.ok or result.output is None:
            assert result.error is not None
            raise EventError(result.error.code, result.error.message)
        rating, pct = result.output["classification"], result.output["mover_win_pct_after"]
        if rating in BAD_MOVES:
            text = f"{san} leaves you at {pct:g}%. There is better."
        else:
            text = f"{san} works too: it keeps {pct:g}%."
    return {
        "correct": rating not in BAD_MOVES,
        "guess": {
            "san": san,
            "uci": move.uci(),
            "mover_win_pct": pct,
            "classification": rating,
        },
        "text": text,
    }
