"""Measure how much win% the coach gives up per move at each strength, for a game's Elo.

The coach plays itself from the start position, and every move is judged as in a game
(``judge_move``, the searches behind evaluate_move). Reports, for each strength, the average
loss over the moves that count (``games.strength.counted_loss``), the constants of
``games.strength`` fitted to them, and how far one side's single game strays.

    uv run python scripts/eval_game_elo.py                   # 8 strengths, 3 games each
    uv run python scripts/eval_game_elo.py --out losses.json # also keep every move's numbers
    uv run python scripts/eval_game_elo.py --read losses.json # report on them again

Slow: every move takes two depth-18 searches. Set STOCKFISH_POOL_SIZE to use more cores.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import time
from pathlib import Path
from statistics import fmean, median

import chess

from app.games.opponent import pick_reply
from app.games.strength import EASY_PLIES, FEWEST_MOVES, counted_loss, game_elo, strength_of
from app.tools.engine.judge import judge_move
from app.tools.engine.pool import EngineConfig, EnginePool

RATINGS = [600, 800, 1000, 1250, 1500, 1800, 2100, 2400]


async def play(pool: EnginePool, rating: int, game: int, plies: int) -> list[dict]:
    """One game of the coach against itself: each move's side, win% before and loss."""
    board = chess.Board()
    moves = []
    for ply in range(1, plies + 1):
        if board.is_game_over(claim_draw=True):
            break
        pick = await pick_reply(pool, board, rating, f"elo:{rating}:{game}:{ply}")
        judged = await judge_move(pool, board, pick.move)
        moves.append(
            {
                "white": board.turn == chess.WHITE,
                "before": judged.mover_win_pct_before,
                "drop": judged.drop,
                "forced": judged.alternative is None,
            }
        )
        board.push(pick.move)
    return moves


def losses(moves: list[dict], white: bool) -> list[float]:
    counted = (
        counted_loss(m["before"], m["drop"], forced=m["forced"])
        for m in moves[EASY_PLIES:]
        if m["white"] == white
    )
    return [loss for loss in counted if loss is not None]


def report(played: dict[int, list[list[dict]]]) -> None:
    """The averages, and the constants of ``games.strength`` fitted to them."""
    sides = [
        (rating, side)
        for rating, games in sorted(played.items())
        for moves in games
        for white in (True, False)
        if len(side := losses(moves, white)) >= FEWEST_MOVES
    ]
    print(f"{'rating':>6} {'moves':>6} {'loss':>6}   average loss of each side's game")
    for rating in sorted({rating for rating, _ in sides}):
        own = [side for r, side in sides if r == rating]
        every = [loss for side in own for loss in side]
        each = " ".join(f"{fmean(side):.1f}" for side in own)
        print(f"{rating:>6} {len(every):>6} {fmean(every):>6.2f}   {each}")

    # A line through log2(average loss) against strength, each side weighing as its moves.
    weights = [len(side) for _, side in sides]
    ratings = [float(rating) for rating, _ in sides]
    logs = [math.log2(max(fmean(side), 0.01)) for _, side in sides]
    x, y = fmean(ratings, weights), fmean(logs, weights)
    terms = list(zip(weights, ratings, logs, strict=True))
    slope = sum(w * (r - x) * (v - y) for w, r, v in terms) / sum(
        w * (r - x) ** 2 for w, r, _ in terms
    )
    strays = [(v - y - slope * (r - x)) * math.sqrt(w) for w, r, v in terms]
    print(f"\nLOSS_AT_1500 = {2 ** (y + slope * (1500 - x)):.2f}")
    print(f"HALVES_EVERY = {-1 / slope:.0f}")
    print(f"SPREAD = {math.sqrt(fmean(v * v for v in strays)):.1f} (against a person it is wider)")

    errors = [abs(strength_of(fmean(side)) - rating) for rating, side in sides]
    ranges = [(rating, game_elo(side)) for rating, side in sides]
    inside = fmean(elo.low <= rating <= elo.high for rating, elo in ranges)
    print("With the constants in games.strength now, one side of one game:")
    print(f"  misses its strength by {median(errors):.0f} points (median)")
    print(f"  has it inside the range given {inside:.0%} of the time")


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--ratings", type=int, nargs="+", default=RATINGS)
    parser.add_argument("--games", type=int, default=3)
    parser.add_argument("--plies", type=int, default=60)
    parser.add_argument("--out", type=Path, help="write every move's numbers here, as JSON")
    parser.add_argument("--read", type=Path, help="report on an earlier --out file: no games")
    args = parser.parse_args()
    if args.read:
        saved = json.loads(args.read.read_text())
        report({int(rating): games for rating, games in saved.items()})
        return

    pool = EnginePool(EngineConfig.from_env())
    await pool.start()
    played: dict[int, list[list[dict]]] = {rating: [] for rating in args.ratings}
    started = time.perf_counter()
    # Two searches per move: this many games keep every engine busy.
    slots = asyncio.Semaphore(max(1, pool.config.pool_size // 2))

    async def one(rating: int, game: int) -> None:
        async with slots:
            played[rating].append(await play(pool, rating, game, args.plies))
        if args.out:
            args.out.write_text(json.dumps(played))
        done = sum(map(len, played.values()))
        print(f"game {done} ({rating}) after {time.perf_counter() - started:.0f} s", flush=True)

    try:
        # Every strength's first game, then every second one: stopping early still says something.
        await asyncio.gather(*(one(r, g) for g in range(args.games) for r in args.ratings))
    finally:
        await pool.close()
    report(played)


if __name__ == "__main__":
    asyncio.run(main())
