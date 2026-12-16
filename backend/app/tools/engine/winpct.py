"""Win% from engine scores, and move classification by win% drop.

Win% is the expected score, from 0 to 100, for the side a score is relative to (a draw counts
as half). It uses the Lichess model, which is fitted to Lichess games and shared by lila and
scalachess::

    win% = 50 + 50 * (2 / (1 + exp(-0.00368208 * cp)) - 1),   cp clamped to +-1000

The one deliberate difference from Lichess: a forced mate is 100 (or 0), not +-1000 cp (97.5).
For a coach, "forced mate" and "+10" should read differently.

Classification uses the mover's win% drop, with Lichess's thresholds. Lichess states them as
0.1 / 0.2 / 0.3 in winning-chance units (-1..1), which are 5 / 10 / 15 points of win%.

Everything here is pure, so the analysis worker can reuse it without the tool layer.
"""

from __future__ import annotations

import math
from typing import Literal

import chess.engine

CP_CEILING = 1000
LICHESS_MULTIPLIER = 0.00368208  # lila PR #11148

# Minimum win% drop for each label, in points of win% (0-100).
INACCURACY = 5.0
MISTAKE = 10.0
BLUNDER = 15.0

# "brilliant" is never returned by classify(): it needs more than the drop (see brilliance.py).
Classification = Literal["brilliant", "best", "good", "inaccuracy", "mistake", "blunder"]
BAD_MOVES: frozenset[Classification] = frozenset({"inaccuracy", "mistake", "blunder"})

_ZERO = chess.engine.Cp(0)


def win_pct_from_cp(cp: int) -> float:
    """Win% for the side the centipawn score is relative to."""
    clamped = max(-CP_CEILING, min(CP_CEILING, cp))
    chances = 2 / (1 + math.exp(-LICHESS_MULTIPLIER * clamped)) - 1
    return 50 + 50 * chances


def is_winning_mate(score: chess.engine.Score) -> bool:
    """True if the side the score is relative to mates (or has already mated)."""
    return score.is_mate() and score > _ZERO


def win_pct(score: chess.engine.Score) -> float:
    """Win% for the side ``score`` is relative to. Mates count as 100 for the side mating.

    Compares the score instead of reading ``mate()``, because python-chess's ``MateGiven``
    (the side has already mated) reports ``mate() == 0``, the same as being mated.
    """
    if score.is_mate():
        return 100.0 if score > _ZERO else 0.0
    cp = score.score()
    assert cp is not None  # not a mate, so there is a centipawn value
    return win_pct_from_cp(cp)


def classify(drop: float, *, is_best: bool = False, missed_mate: bool = False) -> Classification:
    """Label a move from the mover's win% drop (points of win%, 0-100).

    ``best`` is the engine's top move, whatever the drop. Giving up a forced mate is at least
    an inaccuracy, as in Lichess: the drop alone (e.g. 100 -> 97.5 for mate -> +10) can be tiny.
    """
    if is_best:
        return "best"
    if drop >= BLUNDER:
        return "blunder"
    if drop >= MISTAKE:
        return "mistake"
    if drop >= INACCURACY or missed_mate:
        return "inaccuracy"
    return "good"
