import contextlib

import httpx
import pytest

from app.main import create_app


@pytest.fixture
async def client(services):
    @contextlib.asynccontextmanager
    async def test_services(settings):
        yield services

    app = create_app(services.settings, services_factory=test_services)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client
