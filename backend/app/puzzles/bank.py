"""Querying the puzzle bank."""

from __future__ import annotations

import random
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass

import chess
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Puzzle

# Quality filters: well-liked puzzles, played enough for a stable rating. Starting values,
# checked against the dump's distribution (see the README's puzzle section).
MIN_POPULARITY = 50  # Lichess popularity runs from -100 to 100
MIN_PLAYS = 100
MAX_RATING_DEVIATION = 90

# Sampling steps, see sample_puzzles.
WALK_SLICE = 0.001  # of the random_key range: ~6k of the 6.2M puzzles
PROBE_LIMIT = 5_000  # fewer matches than this are sampled from all of them


@dataclass(frozen=True)
class PuzzleStart:
    """A puzzle as the solver meets it."""

    board: chess.Board  # the solver to move
    last_move: chess.Move  # the opponent's move that set the puzzle up
    last_move_san: str
    solution: list[chess.Move]  # the solver's moves and the forced replies, from ``board``
    solution_san: list[str]


def puzzle_start(puzzle: Puzzle) -> PuzzleStart:
    """Play the setup move. Raises ``ValueError`` if the stored moves don't fit the FEN."""
    board = chess.Board(puzzle.fen)
    if len(puzzle.moves) < 2:
        raise ValueError(f"puzzle {puzzle.id} has no solution")
    last_move = board.parse_uci(puzzle.moves[0])
    last_move_san = board.san(last_move)
    board.push(last_move)
    start = board.copy(stack=False)
    solution, solution_san = [], []
    for uci in puzzle.moves[1:]:
        move = board.parse_uci(uci)
        solution.append(move)
        solution_san.append(board.san(move))
        board.push(move)
    return PuzzleStart(start, last_move, last_move_san, solution, solution_san)


async def sample_puzzles(
    session: AsyncSession,
    *,
    themes: Sequence[str],
    rating_min: int,
    rating_max: int,
    n: int,
    exclude_ids: Sequence[str] = (),
    rng: random.Random | None = None,
) -> list[Puzzle]:
    """Up to ``n`` random puzzles that have every theme in ``themes`` and a rating in range.

    Random means: the first matches after a random point in ``random_key`` order, wrapping
    around at 1.0. Every step below returns those same puzzles; each bounds the work of the
    next, so no combination of themes and ratings is slow:

    1. Walk a slice of the ``random_key`` index (``WALK_SLICE`` of it, ~6k rows). Common
       combinations find ``n`` here in a few milliseconds.
    2. Otherwise matches are rare: collect them through the themes and rating indexes, up to
       ``PROBE_LIMIT``. Fewer than that is every match, and the sample comes from them.
    3. Otherwise walk the ``random_key`` index on: with that many matches, the walk is short.

    Each step pins its plan. Left to choose, the planner estimates themes and ratings as
    independent, but they aren't (smothered mates are easy puzzles), and a walk it expects to
    be short but that finds nothing reads all 6M rows.
    """
    conditions = [
        Puzzle.themes.contains(list(themes)),
        Puzzle.rating.between(rating_min, rating_max),
        Puzzle.popularity >= MIN_POPULARITY,
        Puzzle.nb_plays >= MIN_PLAYS,
        Puzzle.rating_deviation <= MAX_RATING_DEVIATION,
    ]
    if exclude_ids:
        conditions.append(Puzzle.id.not_in(list(exclude_ids)))
    pivot = (rng or random).random() * (1 - WALK_SLICE)
    ids = await _sample_ids(session, conditions, pivot, n)
    if not ids:
        return []
    by_id = {p.id: p for p in await session.scalars(select(Puzzle).where(Puzzle.id.in_(ids)))}
    return [by_id[i] for i in ids if i in by_id]


async def _sample_ids(session: AsyncSession, conditions: list, pivot: float, n: int) -> list[str]:
    key = Puzzle.random_key
    walk = select(Puzzle.id).where(*conditions).order_by(key)

    async with _planner(session, **WALK_PLAN):
        ids = list(
            await session.scalars(walk.where(key >= pivot, key < pivot + WALK_SLICE).limit(n))
        )
    if len(ids) == n:
        return ids

    async with _planner(session, **PROBE_PLAN):
        probe = (
            await session.execute(select(Puzzle.id, key).where(*conditions).limit(PROBE_LIMIT))
        ).all()
    if len(probe) < PROBE_LIMIT:
        ordered = sorted(probe, key=lambda row: row[1])
        ids = [i for i, k in ordered if k >= pivot] + [i for i, k in ordered if k < pivot]
        return ids[:n]

    async with _planner(session, **WALK_PLAN):
        ids = list(await session.scalars(walk.where(key >= pivot).limit(n)))
        if len(ids) < n:
            ids += await session.scalars(walk.where(key < pivot).limit(n - len(ids)))
    return ids


# Walk the random_key index; read matches through the themes and rating indexes, with bitmaps
# big enough to stay exact (a theme like fork has 800k puzzles). Always plan for the actual
# themes and ratings: asyncpg prepares statements, and Postgres's generic plan for them doesn't
# know a rating range of 400-3300 filters nothing.
_CUSTOM = {"plan_cache_mode": "force_custom_plan"}
WALK_PLAN = {"enable_seqscan": "off", "enable_bitmapscan": "off", **_CUSTOM}
PROBE_PLAN = {"enable_seqscan": "off", "enable_indexscan": "off", "work_mem": "64MB", **_CUSTOM}


@asynccontextmanager
async def _planner(session: AsyncSession, **settings: str) -> AsyncIterator[None]:
    """Run the enclosed queries with these planner settings, undone afterwards."""
    savepoint = await session.begin_nested()
    try:
        calls = ", ".join(
            f"set_config('{name}', '{value}', true)" for name, value in settings.items()
        )
        await session.execute(text(f"SELECT {calls}"))
        yield
    finally:
        await savepoint.rollback()  # set_config(..., true) is SET LOCAL: this undoes it


async def get_puzzle(session: AsyncSession, puzzle_id: str) -> Puzzle | None:
    return await session.get(Puzzle, puzzle_id)
