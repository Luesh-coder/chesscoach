"""Database setup: the declarative base, the async engine and the app's session factory."""

from __future__ import annotations

import os
from collections.abc import Mapping

from sqlalchemy import MetaData
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine as _create_async_engine
from sqlalchemy.orm import DeclarativeBase

# Matches docker-compose.yml in the repo root.
DEFAULT_DATABASE_URL = "postgresql+asyncpg://chesscoach:chesscoach@localhost:5432/chesscoach"

# Stable constraint names, so migrations can refer to them.
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def database_url_from_env(environ: Mapping[str, str] | None = None) -> str:
    env = os.environ if environ is None else environ
    return env.get("DATABASE_URL", "").strip() or DEFAULT_DATABASE_URL


def create_engine(url: str | None = None) -> AsyncEngine:
    """An async engine for ``url`` (default: ``DATABASE_URL``). Connects lazily."""
    return _create_async_engine(url or database_url_from_env(), pool_pre_ping=True)


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


# The app's session factory, set by app.tools.runtime. Tools look it up when they run.
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def set_sessionmaker(factory: async_sessionmaker[AsyncSession] | None) -> None:
    global _sessionmaker
    _sessionmaker = factory


def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    if _sessionmaker is None:
        raise RuntimeError("database not configured: call app.tools.runtime.start_tools() first")
    return _sessionmaker
