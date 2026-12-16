import dataclasses

import pytest

from app.tools.engine.pool import EngineConfig, EnginePool


@pytest.fixture
async def engine_pool():
    """A real two-engine pool. Only for tests marked ``engine``."""
    pool = EnginePool(dataclasses.replace(EngineConfig.from_env(), pool_size=2))
    await pool.start()
    try:
        yield pool
    finally:
        await pool.close()
