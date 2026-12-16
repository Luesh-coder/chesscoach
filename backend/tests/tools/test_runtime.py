import dataclasses

import chess
import pytest

from app.tools.cache import InMemoryToolCache
from app.tools.context import TurnContext
from app.tools.deep import line as deep_line
from app.tools.engine.pool import EngineConfig, EngineUnavailableError, get_engine_pool
from app.tools.registry import registry
from app.tools.runtime import start_tools, stop_tools


async def test_start_fails_cleanly_without_stockfish():
    with pytest.raises(EngineUnavailableError):
        await start_tools(engine_config=EngineConfig(path="/nonexistent/stockfish", pool_size=1))
    with pytest.raises(RuntimeError, match="not started"):
        get_engine_pool()
    await stop_tools()  # harmless when nothing started


@pytest.mark.engine
async def test_start_and_stop():
    cache = InMemoryToolCache()
    config = dataclasses.replace(EngineConfig.from_env(), pool_size=1)
    pool = await start_tools(engine_config=config, cache=cache)
    try:
        assert set(registry.names()) >= {
            "analyze_position",
            "evaluate_move",
            "position_features",
            "detect_motifs",
            "find_puzzles",
            "deep_analysis",
        }
        # Deep analyses leave one engine free; with a single engine they still get one.
        assert deep_line._limit_size == 1
        assert registry.cache is cache
        assert registry.cache_namespace == pool.fingerprint
        result = await registry.call(
            "analyze_position", {"fen": chess.STARTING_FEN, "depth": 10}, TurnContext()
        )
        assert result.ok, result.error
        assert len(cache) == 1
    finally:
        await stop_tools()

    assert registry.cache is None
    assert deep_line._limit_size == deep_line.DEFAULT_SEARCH_LIMIT
    with pytest.raises(RuntimeError, match="not started"):
        get_engine_pool()
