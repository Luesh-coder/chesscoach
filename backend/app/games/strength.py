"""A game's Elo: the coach strengths whose play gives up about as much win% per move.

One scale for both sides: the coach's own strength setting (``games.opponent``). It says "you
played like the coach at 900 to 1400", not what a rating site would. The scale was measured by
having the coach play itself, judged as every move of a game is (``scripts/eval_game_elo.py``).
It is a range because one game says no more: see ``SPREAD``.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from statistics import fmean

DECIDED = 5.0
# Moves in a game from the start position before they count, both sides together. The first
# moves are easy: at 1000 the coach gives up a third as much in them as later, so counting them
# would make short games look strong.
EASY_PLIES = 10
FEWEST_MOVES = 10

# The average counted loss by strength: it halves every HALVES_EVERY points.
LOSS_AT_1500 = 1.47
HALVES_EVERY = 560
WEAKEST, STRONGEST = 600, 2400  # the coach's settings, and all that was measured
# How far one side of one game strays: the standard deviation of the logarithm (base 2) of its
# average loss is about SPREAD / sqrt(moves). 2.4 in self-play, more in games against a person.
SPREAD = 3.0
STEP = 50


def is_decided(win_pct_before: float) -> bool:
    """Whether the game was already won or lost before a move (the mover's win% with best play)."""
    return not DECIDED <= win_pct_before <= 100 - DECIDED


def counted_loss(win_pct_before: float, drop: float, *, forced: bool) -> float | None:
    """The win% a move gave up, or None if it doesn't count towards the game's Elo: only moves
    with something to decide do. Shuffling in a won position says little."""
    if forced or is_decided(win_pct_before):
        return None
    return drop


@dataclass(frozen=True)
class GameElo:
    """The strength is probably between these; None when too few moves count to tell.

    Limited to the scale: ``low`` at ``WEAKEST`` means "or weaker", and ``high`` at
    ``STRONGEST`` "or stronger"."""

    low: int | None = None
    high: int | None = None

    def as_dict(self) -> dict[str, int | None]:
        return asdict(self)


def strength_of(loss: float) -> float:
    """The strength that gives up this much win% per move on average. Not limited to the scale."""
    return 1500 - HALVES_EVERY * math.log2(max(loss, 0.01) / LOSS_AT_1500)


def _on_scale(strength: float) -> int:
    return round(min(max(strength, WEAKEST), STRONGEST) / STEP) * STEP


def game_elo(losses: Sequence[float]) -> GameElo:
    """The Elo of one side's game, from the ``counted_loss`` of its moves."""
    if len(losses) < FEWEST_MOVES:
        return GameElo()
    strength = strength_of(fmean(losses))
    margin = HALVES_EVERY * SPREAD / math.sqrt(len(losses))
    return GameElo(low=_on_scale(strength - margin), high=_on_scale(strength + margin))
