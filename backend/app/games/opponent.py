"""The coach's moves: Stockfish's candidates, sampled to play like a given rating.

By the design's rule the LLM never picks moves. The coach searches a few candidates with a
light search (it only picks a move; every move is then rated at full depth by evaluate_move),
measures how much win% each gives up against the best, and samples with weight
``exp(-loss / T(rating))``, never choosing a move that loses more than ``cap(rating)``. A
1200-strength coach sometimes plays an inaccuracy; a 2200 one almost never does.

The random choice is seeded by (game, ply), so a game can be replayed exactly (the engine
pool is deterministic). Maia, a human-like engine, replaces this later (design §5).
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

import chess
import chess.engine

from app.tools.engine import winpct
from app.tools.engine.judge import main_line
from app.tools.engine.pool import Analyser

PICK_DEPTH = 12
CANDIDATES = 5
MIN_RATING, MAX_RATING = 600, 2400

# (rating, temperature, cap): win% points. Interpolated linearly between the rows.
_STRENGTH = (
    (600, 14.0, 45.0),
    (1000, 8.0, 30.0),
    (1400, 4.5, 18.0),
    (1800, 2.5, 10.0),
    (2200, 1.2, 5.0),
    (2400, 0.8, 3.0),
)


def clamp_rating(rating: int) -> int:
    return max(MIN_RATING, min(MAX_RATING, rating))


def _interpolate(rating: int, column: int) -> float:
    rating = clamp_rating(rating)
    for lower, upper in zip(_STRENGTH, _STRENGTH[1:], strict=False):
        if lower[0] <= rating <= upper[0]:
            t = (rating - lower[0]) / (upper[0] - lower[0])
            return lower[column] + t * (upper[column] - lower[column])
    return _STRENGTH[-1][column]


def temperature(rating: int) -> float:
    return _interpolate(rating, 1)


def max_loss(rating: int) -> float:
    return _interpolate(rating, 2)


@dataclass(frozen=True)
class Candidate:
    move: chess.Move
    mover_win_pct: float
    loss: float  # win% points below the best candidate


@dataclass(frozen=True)
class Pick:
    move: chess.Move
    candidates: list[Candidate]


def choose(candidates: list[Candidate], rating: int, rng: random.Random) -> Candidate:
    """Sample a candidate for ``rating``. The best candidate is always allowed."""
    if not candidates:
        raise ValueError("no candidates to choose from")
    cap, temp = max_loss(rating), temperature(rating)
    allowed = [c for c in candidates if c.loss <= cap] or [min(candidates, key=lambda c: c.loss)]
    weights = [math.exp(-c.loss / temp) for c in allowed]
    return rng.choices(allowed, weights=weights, k=1)[0]


def seed_for(game_id: str, ply: int) -> str:
    return f"{game_id}:{ply}"


async def pick_reply(analyser: Analyser, board: chess.Board, rating: int, seed: str) -> Pick:
    """The coach's move in ``board`` (which must have a legal move)."""
    legal = list(board.legal_moves)
    if not legal:
        raise ValueError("no legal moves")
    if len(legal) == 1:
        only = Candidate(legal[0], mover_win_pct=50.0, loss=0.0)
        return Pick(move=legal[0], candidates=[only])
    infos = await analyser.analyse(board, depth=PICK_DEPTH, multipv=min(CANDIDATES, len(legal)))
    scored = []
    for info in infos:
        score, pv = main_line(info)
        scored.append((pv[0], winpct.win_pct(score.pov(board.turn))))
    best = max(pct for _, pct in scored)
    candidates = [Candidate(move, pct, round(best - pct, 2)) for move, pct in scored]
    chosen = choose(candidates, rating, random.Random(seed))
    return Pick(move=chosen.move, candidates=candidates)
