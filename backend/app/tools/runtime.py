"""Starting and stopping the tool layer.

One place that wires the engine pool, the database, the result cache and tool registration
together, for the FastAPI lifespan, the Arq worker and scripts::

    pool = await start_tools(cache=RedisToolCache.from_url(redis_url))
    ...
    await stop_tools()
"""

from __future__ import annotations

import importlib

from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import create_engine, make_sessionmaker, set_sessionmaker
from app.tools.cache import ToolCache
from app.tools.deep.line import set_search_limit
from app.tools.engine.pool import EngineConfig, EnginePool, set_engine_pool
from app.tools.registry import registry

# Modules whose tools register into the app registry when imported.
TOOL_MODULES = (
    "app.tools.engine.tools",
    "app.tools.features",
    "app.tools.motifs.tool",
    "app.tools.puzzles",
    "app.tools.deep.tool",
)

_pool: EnginePool | None = None
_db_engine: AsyncEngine | None = None


def import_tool_modules() -> None:
    for name in TOOL_MODULES:
        importlib.import_module(name)


async def start_tools(
    *,
    engine_config: EngineConfig | None = None,
    cache: ToolCache | None = None,
    database_url: str | None = None,
) -> EnginePool:
    """Register the tools, start the engine pool, set up the database and the cache.

    Cached results are namespaced by the pool's fingerprint (Stockfish version, hash size and
    node cap), so upgrading Stockfish never serves results from the old one. The database
    (``database_url``, default ``DATABASE_URL``) is connected to lazily, on first use. The caller
    owns ``cache`` and closes it after ``stop_tools``.
    """
    global _pool, _db_engine
    if _pool is not None:
        raise RuntimeError("tools already started")
    import_tool_modules()
    pool = EnginePool(engine_config or EngineConfig.from_env())
    await pool.start()
    _pool = pool
    set_engine_pool(pool)
    # Deep analyses leave one engine free for every other tool call.
    set_search_limit(pool.config.pool_size - 1)
    _db_engine = create_engine(database_url)
    set_sessionmaker(make_sessionmaker(_db_engine))
    registry.configure(cache=cache, cache_namespace=pool.fingerprint)
    return pool


async def stop_tools() -> None:
    global _pool, _db_engine
    pool, _pool = _pool, None
    db_engine, _db_engine = _db_engine, None
    set_engine_pool(None)
    set_search_limit(None)
    set_sessionmaker(None)
    registry.configure(cache=None)
    if pool is not None:
        await pool.close()
    if db_engine is not None:
        await db_engine.dispose()
