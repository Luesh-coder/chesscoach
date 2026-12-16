"""Judging one move: the searches behind ``evaluate_move``, shared with ``deep_analysis`` so
both report the same numbers for the same move.

Two searches from the position before the move, in parallel and at the same depth, so their
scores compare directly:

* the best moves, at multipv 2, which gives the strongest alternative to the move played;
* the played move alone (UCI ``searchmoves``), which gives its score and the line after it.

With one thread and a fixed depth the engine is deterministic, so calling this twice for the
same move gives identical results.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace

import chess
import chess.engine

from app.tools.engine import brilliance, winpct
from app.tools.engine.pool import Analyser
from app.tools.features import Sacrifice, find_sacrifice

JUDGE_DEPTH = 18
ONLY_MOVE_GAP = winpct.MISTAKE  # every other move is at least a mistake by comparison


def main_line(info: chess.engine.InfoDict) -> tuple[chess.engine.PovScore, list[chess.Move]]:
    score, pv = info.get("score"), info.get("pv")
    if score is None or not pv:
        raise RuntimeError(f"engine returned an incomplete result: {info!r}")
    return score, list(pv)


@dataclass(frozen=True)
class Alternative:
    """The strongest move other than the one played."""

    score: chess.engine.PovScore
    pv: list[chess.Move]  # starts with the move
    mover_win_pct: float

    @property
    def move(self) -> chess.Move:
        return self.pv[0]


@dataclass(frozen=True)
class Judgement:
    board: chess.Board  # before the move
    move: chess.Move
    best_score: chess.engine.PovScore
    best_pv: list[chess.Move]
    played_score: chess.engine.PovScore
    played_pv: list[chess.Move]  # starts with the move
    alternative: Alternative | None  # None when the move was the only legal one
    is_best: bool
    mover_win_pct_before: float  # with best play from ``board``
    mover_win_pct_after: float  # after the move, with best play from there
    drop: float
    missed_mate: bool
    only_move: bool  # the only legal move, or every other move is ONLY_MOVE_GAP worse
    sacrifice: Sacrifice | None  # judged on the engine's line after the move
    classification: winpct.Classification
    depth: int | None

    @property
    def mover(self) -> chess.Color:
        return self.board.turn

    @property
    def after(self) -> chess.Board:
        board = self.board.copy(stack=False)
        board.push(self.move)
        return board


async def judge_move(
    analyser: Analyser, board: chess.Board, move: chess.Move, *, depth: int = JUDGE_DEPTH
) -> Judgement:
    """Judge ``move`` (legal in ``board``, with the game not over)."""
    mover = board.turn
    async with asyncio.TaskGroup() as tasks:
        best_task = tasks.create_task(analyser.analyse(board, depth=depth, multipv=2))
        played_task = tasks.create_task(analyser.analyse(board, depth=depth, root_moves=[move]))
    lines = [main_line(info) for info in best_task.result()]
    best_score, best_pv = lines[0]
    played_score, played_pv = main_line(played_task.result()[0])

    is_best = move == best_pv[0]
    if is_best:
        # Both searches looked at this move; use one score so the drop is exactly zero.
        played_score, played_pv = best_score, best_pv
    before = round(winpct.win_pct(best_score.pov(mover)), 1)
    after = round(winpct.win_pct(played_score.pov(mover)), 1)
    drop = 0.0 if is_best else max(0.0, round(before - after, 1))
    missed_mate = winpct.is_winning_mate(best_score.pov(mover)) and not winpct.is_winning_mate(
        played_score.pov(mover)
    )

    others = [(score, pv) for score, pv in lines if pv[0] != move]
    alternative = None
    if others:
        score, pv = others[0]
        alternative = Alternative(score, pv, round(winpct.win_pct(score.pov(mover)), 1))
    only_move = alternative is None or (
        is_best and after - alternative.mover_win_pct >= ONLY_MOVE_GAP
    )
    sacrifice = find_sacrifice(board, played_pv[:3])

    judgement = Judgement(
        board=board.copy(stack=False),
        move=move,
        best_score=best_score,
        best_pv=best_pv,
        played_score=played_score,
        played_pv=played_pv,
        alternative=alternative,
        is_best=is_best,
        mover_win_pct_before=before,
        mover_win_pct_after=after,
        drop=drop,
        missed_mate=missed_mate,
        only_move=only_move,
        sacrifice=sacrifice,
        classification=winpct.classify(drop, is_best=is_best, missed_mate=missed_mate),
        depth=best_task.result()[0].get("depth"),
    )
    if brilliance.is_brilliant(judgement):
        judgement = replace(judgement, classification="brilliant")
    return judgement
