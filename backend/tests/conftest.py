import asyncio
import os
import shutil
from pathlib import Path

import asyncpg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import make_url

from app.coach.llm import FakeLLM
from app.coach.quota import MemoryTurnQuota
from app.db import create_engine, make_sessionmaker
from app.services import Services
from app.settings import Settings
from app.tools.cache import InMemoryToolCache
from app.tools.engine.pool import set_engine_pool
from app.tools.registry import registry
from app.tools.runtime import import_tool_modules

BACKEND = Path(__file__).resolve().parents[1]
STOCKFISH = shutil.which(os.environ.get("STOCKFISH_PATH", "").strip() or "stockfish")
TEST_DATABASE_URL = (
    os.environ.get("TEST_DATABASE_URL", "").strip()
    or "postgresql+asyncpg://chesscoach:chesscoach@localhost:5432/chesscoach_test"
)


def _plain_dsn(url: str, database: str | None = None) -> str:
    """An asyncpg DSN for ``url``, optionally pointing at another database on the server."""
    parsed = make_url(url).set(drivername="postgresql")
    if database is not None:
        parsed = parsed.set(database=database)
    return parsed.render_as_string(hide_password=False)


def _postgres_reachable() -> bool:
    async def ping() -> None:
        conn = await asyncio.wait_for(asyncpg.connect(_plain_dsn(TEST_DATABASE_URL, "postgres")), 2)
        await conn.close()

    try:
        asyncio.run(ping())
    except Exception:
        return False
    return True


def pytest_collection_modifyitems(config, items):
    """Skip ``engine`` tests without Stockfish and ``db`` tests without Postgres."""
    # Check the marker itself: item.keywords also holds directory names (tests/tools/engine).
    needs = {
        name: [item for item in items if item.get_closest_marker(name) is not None]
        for name in ("engine", "db")
    }
    missing = {}
    if needs["engine"] and not STOCKFISH:
        missing["engine"] = "Stockfish not found: brew install stockfish, or set STOCKFISH_PATH"
    if needs["db"] and not _postgres_reachable():
        missing["db"] = "Postgres not reachable: docker compose up -d, or set TEST_DATABASE_URL"
    for name, reason in missing.items():
        for item in needs[name]:
            item.add_marker(pytest.mark.skip(reason=reason))


# Database fixtures (for tests marked ``db``)


@pytest.fixture(scope="session")
def test_database_url() -> str:
    """The test database, created if missing, with a fresh schema from the migrations."""

    async def create_if_missing() -> None:
        name = make_url(TEST_DATABASE_URL).database
        conn = await asyncpg.connect(_plain_dsn(TEST_DATABASE_URL, "postgres"))
        try:
            if not await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", name):
                await conn.execute(f'CREATE DATABASE "{name}"')
        finally:
            await conn.close()

    asyncio.run(create_if_missing())
    config = Config(str(BACKEND / "alembic.ini"))
    config.attributes["database_url"] = TEST_DATABASE_URL
    config.attributes["skip_logging"] = True
    command.downgrade(config, "base")  # also tests that every migration can be undone
    command.upgrade(config, "head")
    return TEST_DATABASE_URL


@pytest.fixture
async def db_engine(test_database_url):
    """An engine on the test database, with every table emptied first."""
    engine = create_engine(test_database_url)
    async with engine.begin() as conn:
        # users cascades to games, sessions, messages, profiles and usage.
        await conn.execute(text("TRUNCATE puzzles, users, explanations CASCADE"))
    yield engine
    await engine.dispose()


@pytest.fixture
async def db_session(db_engine):
    async with make_sessionmaker(db_engine)() as session:
        yield session


# The coach app's services, with fakes for the engine and the LLM


@pytest.fixture
def fake_engine():
    """Install a fake engine pool for the test: ``engine(analyser)``."""

    def install(analyser):
        set_engine_pool(analyser)
        return analyser

    yield install
    set_engine_pool(None)


@pytest.fixture
def tool_cache():
    """The registry with an in-memory result cache, as in production."""
    cache = InMemoryToolCache()
    registry.configure(cache=cache, cache_namespace="test-engine")
    yield cache
    registry.configure(cache=None)


@pytest.fixture
async def services(db_engine):
    import_tool_modules()
    built = Services(
        settings=Settings(),
        sessionmaker=make_sessionmaker(db_engine),
        llm=FakeLLM(),
        quota=MemoryTurnQuota(limit=50),
        engine_budget=3,
    )
    yield built
    await built.tasks.cancel_all()
