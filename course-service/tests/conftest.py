from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from course_service.core.config import Settings, get_settings
from course_service.infrastructure.persistence.sqlalchemy.models.base import Base
from course_service.web.api.v1 import api_router
from course_service.web.app import create_app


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
def app(
    settings: Settings,
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> FastAPI:
    return create_app(settings, (api_router,))


@pytest.fixture
def app_client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as client:
        yield client
