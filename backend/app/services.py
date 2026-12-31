"""Long-lived objects the API shares across requests, built once in the app's lifespan.

Tests build their own ``Services`` around fakes (a scripted engine, ``FakeLLM``) and hand it to
``create_app``, so nothing here reaches for globals.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator, Coroutine
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.events import Event
from app.coach.llm import LLM
from app.coach.quota import TurnQuota
from app.settings import Settings

logger = logging.getLogger(__name__)


class EventBroker:
    """In-process publish/subscribe of events by topic (a game id).

    Used for work that outlives the request that started it, such as rating an imported game.
    One process for now; a Redis-backed broker can take its place when there are several.
    """

    def __init__(self) -> None:
        self._queues: dict[str, set[asyncio.Queue[Event]]] = defaultdict(set)

    def publish(self, topic: str, event: Event) -> None:
        for queue in list(self._queues.get(topic, ())):
            queue.put_nowait(event)

    @contextlib.asynccontextmanager
    async def subscribe(self, topic: str) -> AsyncIterator[asyncio.Queue[Event]]:
        queue: asyncio.Queue[Event] = asyncio.Queue()
        self._queues[topic].add(queue)
        try:
            yield queue
        finally:
            self._queues[topic].discard(queue)
            if not self._queues[topic]:
                del self._queues[topic]


class BackgroundTasks:
    """Fire-and-forget tasks that are kept referenced, logged when they fail, and cancelled at
    shutdown."""

    def __init__(self) -> None:
        self._tasks: set[asyncio.Task[Any]] = set()

    def spawn(self, coro: Coroutine[Any, Any, Any], *, name: str) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro, name=name)
        self._tasks.add(task)
        task.add_done_callback(self._finished)
        return task

    def _finished(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and (exc := task.exception()) is not None:
            logger.error("background task %s failed", task.get_name(), exc_info=exc)

    async def drain(self) -> None:
        """Wait for every running task (tests use this to let background work finish)."""
        while self._tasks:
            pending = [task for task in self._tasks if not task.done()]
            if pending:
                await asyncio.wait(pending)
            else:
                # Finished, but their done callbacks haven't run yet. Yield so they can: gather
                # would complete eagerly here without yielding, and this loop would spin.
                await asyncio.sleep(0)

    async def cancel_all(self) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


class EngineBudget:
    """How many engines the move cycle may keep busy at once, counted per search.

    Rating a move takes two (evaluate_move searches the best move and the played move at the
    same time); picking the coach's reply takes one. A request waits until its whole share is
    free, so no request holds part of the budget while waiting for the rest.

    Ratings run in the background and can queue up when the player moves fast; the coach's pick
    is ``urgent``, since the player waits for it. While an urgent request waits, no other request
    starts: the next free engine goes to it.
    """

    def __init__(self, size: int) -> None:
        self.size = max(1, size)
        self._used = 0
        self._urgent_waiting = 0
        self._condition: asyncio.Condition | None = None

    @property
    def in_use(self) -> int:
        return self._used

    @contextlib.asynccontextmanager
    async def take(self, engines: int = 1, *, urgent: bool = False) -> AsyncIterator[None]:
        engines = max(1, min(engines, self.size))
        if self._condition is None:
            self._condition = asyncio.Condition()
        condition = self._condition

        def free() -> bool:
            fits = self._used + engines <= self.size
            return fits if urgent else fits and self._urgent_waiting == 0

        async with condition:
            if urgent:
                self._urgent_waiting += 1
            try:
                await condition.wait_for(free)
            finally:
                if urgent:
                    self._urgent_waiting -= 1
                    condition.notify_all()  # requests held back for this one can look again
            self._used += engines
        try:
            yield
        finally:
            async with condition:
                self._used -= engines
                condition.notify_all()


@dataclass
class Services:
    settings: Settings
    sessionmaker: async_sessionmaker[AsyncSession]
    llm: LLM
    quota: TurnQuota
    # Engines the move cycle may keep busy (ratings and the coach's picks): the pool less one,
    # so a deep analysis or a question to the coach always finds an engine free.
    engine_budget: int = 1
    broker: EventBroker = field(default_factory=EventBroker)
    tasks: BackgroundTasks = field(default_factory=BackgroundTasks)
    engines: EngineBudget = field(init=False)
    # Deep analyses running in the background for brilliant moves, by (fen, uci).
    warmups: dict[tuple[str, str], asyncio.Task[Any]] = field(default_factory=dict, repr=False)
    # Games whose unrated moves are being rated, by game id (see games.rating).
    rating_games: set[uuid.UUID] = field(default_factory=set, repr=False)
    # Review summaries being written, by their key (see coach.review).
    summaries: dict[str, asyncio.Task[Any]] = field(default_factory=dict, repr=False)
    _game_locks: dict[str, asyncio.Lock] = field(default_factory=dict, init=False, repr=False)

    def __post_init__(self) -> None:
        self.engines = EngineBudget(self.engine_budget)

    def game_lock(self, game_id: str) -> asyncio.Lock:
        """One move cycle per game at a time (a second move waits for the coach's reply)."""
        lock = self._game_locks.get(game_id)
        if lock is None:
            lock = self._game_locks[game_id] = asyncio.Lock()
        return lock
