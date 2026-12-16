"""When a move counts as brilliant.

A brilliant move is a sound sacrifice the player wasn't already winning without:

* it is the engine's best move, or within ``MAX_DROP`` points of win% of it;
* it sacrifices at least ``features.SACRIFICE_MIN_POINTS`` (a minor piece for a pawn, or the
  exchange): the move offers it, or the engine's best reply takes it
  (``features.find_sacrifice``). An offer the opponent does better to decline counts: leaving
  the queen en prise when taking it loses is the classic brilliant move;
* the mover isn't worse afterwards (win% at least ``MIN_AFTER``);
* the mover wasn't completely winning without it: the strongest other move scores under
  ``ALREADY_WON``. This also needs another legal move to exist.

Pure, so the analysis worker can reuse it. The thresholds are tuned with
``scripts/eval_brilliance.py``. Rating-dependent leniency waits for the learner model.

Measured on 2026-12-13 with ``eval_brilliance.py --n 100``: puzzles rated 1000-2400, Stockfish 19
at depth 18. The rates:

* 95% of solver moves that are sacrifices, in puzzles tagged ``sacrifice``, rate brilliant. The
  other 5% are offers the engine's best reply declines, and then the offer isn't real: no
  sacrifice in the engine's line.
* 0% of puzzle setup moves rate brilliant. These are the blunders that allow the tactic.
* 1% of solver moves in untagged puzzles rate brilliant. QI05s Bd6 is an untagged sacrifice:
  Qxd6 allows Qf7#.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.tools.engine.judge import Judgement

MAX_DROP = 2.0
MIN_AFTER = 50.0
ALREADY_WON = 90.0


def is_brilliant(judgement: Judgement) -> bool:
    alternative = judgement.alternative
    return (
        judgement.sacrifice is not None
        and judgement.drop < MAX_DROP
        and not judgement.missed_mate
        and judgement.mover_win_pct_after >= MIN_AFTER
        and alternative is not None
        and alternative.mover_win_pct < ALREADY_WON
    )
