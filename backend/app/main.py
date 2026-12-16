"""The API app.

Run it with ``uv run uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000``.
Settings come from the environment (``app.settings``); ``COACH_LLM=fake`` runs without Claude.
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis

from app.api import me, sessions
from app.coach.llm import LLM, AnthropicLLM, FakeLLM
from app.coach.quota import RedisTurnQuota
from app.db import get_sessionmaker
from app.services import Services
from app.settings import Settings
from app.tools.cache import RedisToolCache
from app.tools.runtime import start_tools, stop_tools

ServicesFactory = Callable[[Settings], AbstractAsyncContextManager[Services]]


@contextlib.asynccontextmanager
async def production_services(settings: Settings) -> AsyncIterator[Services]:
    """Stockfish, Postgres, Redis and Claude (or the fake LLM), for the app's lifetime."""
    cache = RedisToolCache.from_url(settings.redis_url)
    redis = Redis.from_url(settings.redis_url)
    llm: LLM = AnthropicLLM(settings) if settings.coach_llm == "anthropic" else FakeLLM()
    pool = await start_tools(cache=cache)
    services = Services(
        settings=settings,
        sessionmaker=get_sessionmaker(),
        llm=llm,
        quota=RedisTurnQuota(redis, settings.daily_llm_turns),
        engine_budget=max(1, pool.config.pool_size - 1),
    )
    try:
        yield services
    finally:
        await services.tasks.cancel_all()
        await stop_tools()
        await cache.close()
        await llm.close()
        await redis.aclose()


def create_app(
    settings: Settings | None = None, services_factory: ServicesFactory | None = None
) -> FastAPI:
    settings = settings or Settings.from_env()
    factory = services_factory or production_services

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with factory(settings) as services:
            app.state.services = services
            yield

    app = FastAPI(title="Chesscoach", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_methods=["GET", "POST", "PATCH"],
        allow_headers=["content-type"],
    )
    app.include_router(sessions.router)
    app.include_router(me.router)

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        return {"ok": True}

    return app
