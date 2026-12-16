import os
import uuid

import pytest

from app.tools.cache import InMemoryToolCache, RedisToolCache


async def test_in_memory_round_trip_and_expiry():
    now = [0.0]
    cache = InMemoryToolCache(clock=lambda: now[0])
    await cache.set("k", "v", ttl_s=10)
    assert await cache.get("k") == "v"

    now[0] = 10.0
    assert await cache.get("k") is None
    assert len(cache) == 0


async def test_in_memory_evicts_least_recently_used():
    cache = InMemoryToolCache(max_entries=2)
    await cache.set("a", "1", ttl_s=60)
    await cache.set("b", "2", ttl_s=60)
    await cache.get("a")  # "b" is now the least recently used
    await cache.set("c", "3", ttl_s=60)

    assert await cache.get("b") is None
    assert await cache.get("a") == "1"
    assert await cache.get("c") == "3"


@pytest.mark.skipif(not os.environ.get("REDIS_URL"), reason="set REDIS_URL to test against Redis")
async def test_redis_round_trip():
    cache = RedisToolCache.from_url(os.environ["REDIS_URL"])
    key = f"test:{uuid.uuid4()}"
    try:
        await cache.set(key, "value", ttl_s=30)
        assert await cache.get(key) == "value"
    finally:
        await cache.close()
