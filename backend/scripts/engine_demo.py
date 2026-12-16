"""Try the engine tools from the command line, through the same registry the coach will use.

    uv run python scripts/engine_demo.py "<FEN>"                # analyze_position
    uv run python scripts/engine_demo.py "<FEN>" --move Qg4     # ... and evaluate_move
    uv run python scripts/engine_demo.py "<FEN>" --repeat 2     # the repeat comes from the cache
    uv run python scripts/engine_demo.py "<FEN>" --cache redis  # cache in Redis (REDIS_URL)
    uv run python scripts/engine_demo.py --bench                # timings for STOCKFISH_MAX_NODES

Engine settings come from STOCKFISH_PATH, STOCKFISH_POOL_SIZE, STOCKFISH_HASH_MB and
STOCKFISH_MAX_NODES. Without --cache redis, results are cached in memory for this run only.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys

from app.tools.cache import InMemoryToolCache, RedisToolCache, ToolCache
from app.tools.context import TurnContext
from app.tools.engine.pool import EngineUnavailableError
from app.tools.engine.tools import DEFAULT_DEPTH, EVALUATE_DEPTH, MAX_DEPTH
from app.tools.registry import registry
from app.tools.runtime import start_tools, stop_tools

DEFAULT_REDIS_URL = "redis://localhost:6379/0"

BENCH_POSITIONS = {
    "italian": "r1bqk2r/pppp1ppp/2n2n2/2b1p3/2B1P3/3P1N2/PPP2PPP/RNBQK2R w KQkq - 1 5",
    "qgd": "rnbqkb1r/ppp2ppp/4pn2/3p4/2PP4/2N5/PP2PPPP/R1BQKBNR w KQkq - 2 4",
    "najdorf": "rnbqkb1r/1p2pppp/p2p1n2/8/3NP3/2N5/PPP2PPP/R1BQKB1R w KQkq - 0 6",
    "closed_ruy": "r1bq1rk1/2p1bppp/p1np1n2/1p2p3/4P3/1BP2N1P/PP1P1PP1/RNBQR1K1 b - - 0 9",
    "pawn_ending": "8/8/4kpp1/3p4/p2P1P2/P3K1P1/8/8 w - - 0 40",
}
BENCH_DEPTHS = (DEFAULT_DEPTH, MAX_DEPTH)
BENCH_MULTIPV = (1, 3, 5)


async def run(name: str, args: dict, fen: str, *, show: bool = True) -> dict | None:
    result = await registry.call(name, args, TurnContext.start(initial_fen=fen))
    status = "cached" if result.cached else "computed"
    print(f"\n{name}: {result.duration_ms:.0f} ms ({status})", file=sys.stderr)
    if show:
        payload = result.output if result.ok else {"error": result.error.model_dump()}
        print(json.dumps(payload, indent=2))
    return result.output


async def demo(options: argparse.Namespace) -> None:
    for _ in range(options.repeat):
        await run(
            "analyze_position",
            {"fen": options.fen, "multipv": options.multipv, "depth": options.depth},
            options.fen,
        )
        if options.move:
            await run("evaluate_move", {"fen": options.fen, "move": options.move}, options.fen)


async def bench() -> None:
    print(f"{'position':<12} {'depth':>5} {'multipv':>7} {'reached':>7} {'ms':>7}")
    for label, fen in BENCH_POSITIONS.items():
        for depth in BENCH_DEPTHS:
            for multipv in BENCH_MULTIPV:
                result = await registry.call(
                    "analyze_position",
                    {"fen": fen, "depth": depth, "multipv": multipv},
                    TurnContext(max_tool_calls=1),
                )
                reached = result.output["depth"] if result.ok else result.error.code
                print(
                    f"{label:<12} {depth:>5} {multipv:>7} {reached!s:>7} {result.duration_ms:>7.0f}"
                )
    print(f"\nevaluate_move (two parallel searches, depth {EVALUATE_DEPTH}):")
    for label, fen in BENCH_POSITIONS.items():
        analysis = await registry.call(
            "analyze_position", {"fen": fen, "multipv": 3}, TurnContext()
        )
        third_best = analysis.output["lines"][-1]["move"]
        result = await registry.call(
            "evaluate_move", {"fen": fen, "move": third_best}, TurnContext()
        )
        verdict = result.output["classification"] if result.ok else result.error.code
        print(f"{label:<12} {third_best:<8} {verdict:<11} {result.duration_ms:>7.0f} ms")


def make_cache(kind: str) -> ToolCache | None:
    if kind == "redis":
        return RedisToolCache.from_url(os.environ.get("REDIS_URL") or DEFAULT_REDIS_URL)
    if kind == "memory":
        return InMemoryToolCache()
    return None


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("fen", nargs="?", help="position to analyse")
    parser.add_argument("--move", help="also judge this move (SAN or UCI)")
    parser.add_argument("--multipv", type=int, default=3)
    parser.add_argument("--depth", type=int, default=18)
    parser.add_argument("--repeat", type=int, default=1, help="run the calls this many times")
    parser.add_argument("--cache", choices=("memory", "redis", "none"), default="memory")
    parser.add_argument("--bench", action="store_true", help="time a fixed set of positions")
    options = parser.parse_args()
    if not options.bench and not options.fen:
        parser.error("give a FEN, or --bench")

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    # The benchmark measures the engine, so it never reads from a cache.
    cache = None if options.bench else make_cache(options.cache)
    try:
        pool = await start_tools(cache=cache)
    except EngineUnavailableError as exc:
        if isinstance(cache, RedisToolCache):
            await cache.close()
        sys.exit(f"error: {exc}")
    print(f"engine: {pool.engine_name} x{pool.size} [{pool.fingerprint}]", file=sys.stderr)
    try:
        await (bench() if options.bench else demo(options))
    finally:
        await stop_tools()
        if isinstance(cache, RedisToolCache):
            await cache.close()


if __name__ == "__main__":
    asyncio.run(main())
