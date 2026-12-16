"""The walkthrough's quiz: at an only-move of the line, the player guesses the move.

Deterministic and free: the line comes from the cached deep_analysis, and a wrong guess is
rated with evaluate_move, so the answer can say how much worse it is. No LLM call.
"""

from __future__ import annotations

import uuid

from app.api.events import Event
from app.coach.deep import build_walkthrough
from app.coach.levels import Level
from app.games.play import PlayError
from app.services import Services
from app.tools.context import TurnContext
from app.tools.registry import registry
from app.tools.schemas import ToolInputError, parse_move


async def quiz_result(
    services: Services,
    *,
    game_id: uuid.UUID,
    game_ply: int,
    line_ply: int,
    guess: str,
    level: Level,
) -> Event:
    ctx = TurnContext.start(max_tool_calls=2)
    walk = await build_walkthrough(services, game_id, game_ply, level, ctx)
    line = walk.analysis["line"]
    if not 2 <= line_ply <= len(line) or line[line_ply - 1]["by"] != walk.analysis["mover"]:
        raise PlayError("bad_ply", "the quiz asks about the mover's moves after the first")
    step = line[line_ply - 1]
    pos, fen = step["position"]["pos"], step["position"]["fen"]
    board = ctx.board(pos)
    try:
        move = parse_move(board, guess)
    except ToolInputError as exc:
        raise PlayError("illegal_move", exc.message, **exc.details) from None

    answer = {"san": step["move"], "uci": step["uci"], "mover_win_pct": step["mover_win_pct"]}
    answer_tag = f"[[move:{step['move']}|pos:{pos}]]"
    san = board.san(move)
    guess_tag = f"[[move:{san}|pos:{pos}]]"
    out = {"game_ply": game_ply, "line_ply": line_ply, "answer": answer}

    if move.uci() == step["uci"]:
        out |= {
            "correct": True,
            "guess": {**answer, "classification": "best"},
            "text": f"Right: {answer_tag} is the move.",
        }
        return Event("quiz_result", out)

    async with services.engines.take(2):
        result = await registry.call("evaluate_move", {"fen": fen, "move": move.uci()}, ctx)
    if not result.ok or result.output is None:
        assert result.error is not None
        raise PlayError(result.error.code, result.error.message)
    rated = result.output
    mover = walk.analysis["mover"].capitalize()
    also_good = rated["classification"] in ("best", "brilliant")
    if also_good:
        text = f"{guess_tag} works too. The line continues with {answer_tag}."
    else:
        text = (
            f"{guess_tag} leaves {mover} at {rated['mover_win_pct_after']:g}%. "
            f"{answer_tag} keeps {step['mover_win_pct']:g}%."
        )
    out |= {
        "correct": also_good,
        "guess": {
            "san": san,
            "uci": move.uci(),
            "mover_win_pct": rated["mover_win_pct_after"],
            "classification": rated["classification"],
        },
        "text": text,
    }
    return Event("quiz_result", out)
