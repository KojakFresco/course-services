from collections.abc import AsyncIterator, Callable, Iterator
from datetime import UTC, datetime, timedelta
from fnmatch import fnmatch
from pathlib import Path

import jwt
import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import make_url
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from testcontainers.community.postgres import PostgresContainer

from course_service.application.ports import CachePort
from course_service.core.config import AppSettings, Settings
from course_service.infrastructure.persistence.sqlalchemy.models.base import Base
from course_service.web.api.v1 import api_router
from course_service.web.app import create_app
from course_service.web.security import UserRole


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


@pytest.fixture(scope="session")
def postgres_container() -> Iterator[PostgresContainer]:
    with PostgresContainer("postgres:16-alpine") as container:
        yield container


@pytest.fixture(scope="session")
def postgres_url(postgres_container: PostgresContainer) -> str:
    return (
        make_url(postgres_container.get_connection_url())
        .set(drivername="postgresql+asyncpg")
        .render_as_string(hide_password=False)
    )


@pytest_asyncio.fixture
async def postgres_session_maker(
    postgres_url: str,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(postgres_url, pool_pre_ping=True)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)
        await engine.dispose()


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
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)
        await engine.dispose()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        app=AppSettings(_env_file=None),
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        redis_url="redis://localhost:6379/0",
        jwt_secret=SecretStr("course-service-integration-test-secret"),
        _env_file=None,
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
def create_access_token(app: FastAPI) -> Callable[[UserRole], str]:
    def create_token(role: UserRole) -> str:
        return jwt.encode(
            {
                "sub": "00000000-0000-0000-0000-000000000001",
                "role": role.value,
                "exp": datetime.now(UTC) + timedelta(minutes=5),
            },
            app.state.application.settings.jwt_secret.get_secret_value(),
            algorithm="HS256",
        )

    return create_token


@pytest.fixture
def app_client(
    app: FastAPI,
    create_access_token: Callable[[UserRole], str],
) -> Iterator[TestClient]:
    with TestClient(
        app,
        headers={"Authorization": f"Bearer {create_access_token(UserRole.ADMIN)}"},
    ) as client:
        yield client
