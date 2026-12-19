from collections.abc import AsyncIterator, Iterator
from fnmatch import fnmatch
from pathlib import Path

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from course_service.application.ports import CachePort
from course_service.core.config import Settings, get_settings
from course_service.infrastructure.persistence.sqlalchemy.models.base import Base
from course_service.web.api.v1 import api_router
from course_service.web.app import create_app


class InMemoryCache(CachePort):
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    async def get(self, key: str) -> str | None:
        return self.values.get(key)

    async def set(self, key: str, value: str, ttl: int) -> None:
        self.values[key] = value

    async def delete(self, key: str) -> None:
        self.values.pop(key, None)

    async def delete_pattern(self, pattern: str) -> None:
        for key in tuple(self.values):
            if fnmatch(key, pattern):
                del self.values[key]


class InMemoryRateLimiter:
    def __init__(self) -> None:
        self.counts: dict[str, int] = {}

    async def increment(self, key: str, ttl: int) -> int:
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]


@pytest_asyncio.fixture
async def sqlalchemy_session_maker(
    settings: Settings,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(settings.database_url)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return get_settings().model_copy(
        update={"database_url": f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"}
    )


@pytest.fixture
def in_memory_rate_limiter() -> InMemoryRateLimiter:
    return InMemoryRateLimiter()


@pytest.fixture
def in_memory_cache() -> InMemoryCache:
    return InMemoryCache()


@pytest.fixture
def app(
    settings: Settings,
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
    in_memory_rate_limiter: InMemoryRateLimiter,
    in_memory_cache: InMemoryCache,
) -> FastAPI:
    application = create_app(settings, (api_router,))
    application.state.application.cache = in_memory_cache
    application.state.application.integration_request_dispatcher._cache = (
        in_memory_cache
    )
    application.state.rate_limiter = in_memory_rate_limiter
    return application


@pytest.fixture
def app_client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as client:
        yield client
