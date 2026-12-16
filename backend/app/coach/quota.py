"""Per-user daily limit on LLM turns (design §4.4). Moves never count: only narrations and
questions, which are the turns that call the LLM."""

from __future__ import annotations

import datetime as dt
from collections import Counter
from typing import Protocol

from redis.asyncio import Redis


class TurnQuota(Protocol):
    limit: int

    async def take(self, user_id: str) -> bool:
        """Count one LLM turn for today; False when the user is over the limit."""
        ...


def _day() -> str:
    return dt.datetime.now(dt.UTC).date().isoformat()


class MemoryTurnQuota:
    def __init__(self, limit: int) -> None:
        self.limit = limit
        self._counts: Counter[tuple[str, str]] = Counter()

    async def take(self, user_id: str) -> bool:
        key = (user_id, _day())
        if self._counts[key] >= self.limit:
            return False
        self._counts[key] += 1
        return True


class RedisTurnQuota:
    def __init__(self, client: Redis, limit: int) -> None:
        self._client = client
        self.limit = limit

    async def take(self, user_id: str) -> bool:
        key = f"llm_turns:{user_id}:{_day()}"
        count = await self._client.incr(key)
        if count == 1:
            await self._client.expire(key, 2 * 24 * 3600)
        return count <= self.limit
