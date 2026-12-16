"""Check that the coach's strength slider means something: the picker plays itself.

For each strength, plays games from the start position (the coach on both sides) and reports
how much win% its moves give up against the best candidate: the average, and how often a move
gives up 5, 10 or 15 points or more (evaluate_move's inaccuracy, mistake and blunder lines).
Losses are measured by the picker's own search (depth 12, five candidates), so they are what
the coach believed when it chose; the full-depth ratings players see can differ a little.

    uv run python scripts/eval_opponent.py                  # 800, 1400 and 2000; 4 games each
    uv run python scripts/eval_opponent.py --ratings 1200 2200 --games 8 --plies 80
"""

from __future__ import annotations

import argparse
import asyncio
import statistics
import time

import chess

from app.games.opponent import max_loss, pick_reply, temperature
from app.tools.engine import winpct
from app.tools.runtime import start_tools, stop_tools


async def play(pool, rating: int, game: int, plies: int) -> list[float]:
    board = chess.Board()
    losses = []
    for ply in range(1, plies + 1):
        if board.is_game_over(claim_draw=True):
            break
        pick = await pick_reply(pool, board, rating, f"eval:{rating}:{game}:{ply}")
        chosen = next(c for c in pick.candidates if c.move == pick.move)
        losses.append(chosen.loss)
        board.push(pick.move)
    return losses


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--ratings", type=int, nargs="+", default=[800, 1400, 2000])
    parser.add_argument("--games", type=int, default=4)
    parser.add_argument("--plies", type=int, default=60)
    args = parser.parse_args()

    pool = await start_tools()
    try:
        print(
            f"{'rating':>6} {'T':>5} {'cap':>5} {'moves':>6} {'avg loss':>9} "
            f"{'>=5':>6} {'>=10':>6} {'>=15':>6} {'s/move':>7}"
        )
        for rating in args.ratings:
            started = time.perf_counter()
            games = await asyncio.gather(
                *(play(pool, rating, g, args.plies) for g in range(args.games))
            )
            losses = [loss for game in games for loss in game]
            elapsed = (time.perf_counter() - started) / max(len(losses), 1)

            def share(threshold: float, losses: list[float] = losses) -> str:
                return f"{100 * sum(x >= threshold for x in losses) / len(losses):5.1f}%"

            print(
                f"{rating:>6} {temperature(rating):>5.1f} {max_loss(rating):>5.1f} "
                f"{len(losses):>6} {statistics.fmean(losses):>9.2f} "
                f"{share(winpct.INACCURACY)} {share(winpct.MISTAKE)} {share(winpct.BLUNDER)} "
                f"{elapsed:>7.2f}"
            )
    finally:
        await stop_tools()


if __name__ == "__main__":
    asyncio.run(main())
