"""Call any registered tool from the command line, through the registry the coach uses.

    uv run python scripts/tool_call.py --list
    uv run python scripts/tool_call.py position_features '{"fen": "<FEN>", "move": "Qg4"}'
    uv run python scripts/tool_call.py detect_motifs '{"fen": "<FEN>", "line": ["Nc7+", "Kd7"]}'
    uv run python scripts/tool_call.py find_puzzles \\
        '{"themes": ["fork"], "rating_min": 1200, "rating_max": 1400}' --repeat 5

Prints the result as the model would see it (JSON) and the time each call took. Uses the
STOCKFISH_* and DATABASE_URL settings; --cache redis uses REDIS_URL.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

from app.tools.cache import InMemoryToolCache, RedisToolCache, ToolCache
from app.tools.context import TurnContext
from app.tools.engine.pool import EngineUnavailableError
from app.tools.registry import registry
from app.tools.runtime import start_tools, stop_tools


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("tool", nargs="?", help="tool name")
    parser.add_argument("arguments", nargs="?", default="{}", help="tool arguments as JSON")
    parser.add_argument("--list", action="store_true", help="list the tools and stop")
    parser.add_argument("--repeat", type=int, default=1, help="call it this many times")
    parser.add_argument("--cache", choices=("none", "memory", "redis"), default="none")
    options = parser.parse_args()
    if not options.list and not options.tool:
        parser.error("give a tool name, or --list")

    cache: ToolCache | None = None
    if options.cache == "memory":
        cache = InMemoryToolCache()
    elif options.cache == "redis":
        cache = RedisToolCache.from_url(os.environ.get("REDIS_URL") or "redis://localhost:6379/0")
    try:
        await start_tools(cache=cache)
    except EngineUnavailableError as exc:
        sys.exit(f"error: {exc}")
    try:
        if options.list:
            for definition in registry.definitions():
                first_line = definition["description"].split(".")[0]
                print(f"{definition['name']:<20} {first_line}.")
            return
        result = None
        for _ in range(options.repeat):
            result = await registry.call(options.tool, options.arguments, TurnContext())
            print(f"{options.tool}: {result.duration_ms:.1f} ms", file=sys.stderr)
        assert result is not None
        payload = result.output if result.ok else {"error": result.error.model_dump()}
        print(json.dumps(payload, indent=2))
    finally:
        await stop_tools()
        if isinstance(cache, RedisToolCache):
            await cache.close()


if __name__ == "__main__":
    asyncio.run(main())
