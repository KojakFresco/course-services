import asyncio
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import create_async_engine

pytestmark = pytest.mark.integration


def test_alembic_upgrade_head_on_postgresql(
    postgres_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin_url = make_url(postgres_url).set(database="postgres")
    database_name = f"migration_test_{uuid4().hex}"
    migration_url = make_url(postgres_url).set(database=database_name)

    async def create_database() -> None:
        engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
        try:
            async with engine.connect() as connection:
                await connection.execute(text(f'CREATE DATABASE "{database_name}"'))
        finally:
            await engine.dispose()

    async def drop_database() -> None:
        engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
        try:
            async with engine.connect() as connection:
                await connection.execute(
                    text(
                        "SELECT pg_terminate_backend(pid) "
                        "FROM pg_stat_activity WHERE datname = :database_name"
                    ),
                    {"database_name": database_name},
                )
                await connection.execute(text(f'DROP DATABASE "{database_name}"'))
        finally:
            await engine.dispose()

    asyncio.run(create_database())
    try:
        monkeypatch.setenv(
            "DATABASE_URL",
            migration_url.render_as_string(hide_password=False),
        )
        monkeypatch.setenv(
            "JWT_SECRET", "test-only-migration-secret-not-for-production"
        )
        monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
        alembic_config = Config(str(Path(__file__).parents[3] / "alembic.ini"))
        command.upgrade(alembic_config, "head")
        expected_revision = ScriptDirectory.from_config(
            alembic_config
        ).get_current_head()

        async def read_revision() -> str | None:
            engine = create_async_engine(migration_url, pool_pre_ping=True)
            try:
                async with engine.connect() as connection:
                    revision = await connection.scalar(
                        text("SELECT version_num FROM alembic_version")
                    )
                    return revision if isinstance(revision, str) else None
            finally:
                await engine.dispose()

        assert asyncio.run(read_revision()) == expected_revision
    finally:
        asyncio.run(drop_database())
