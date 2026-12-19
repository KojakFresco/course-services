from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import insert
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from course_service.application.ports import ProcessedWebhookRepositoryPort
from course_service.infrastructure.persistence.sqlalchemy.models.processed_webhooks import (
    ProcessedWebhookModel,
)


class ProcessedWebhookRepository(ProcessedWebhookRepositoryPort):
    """Persists webhook idempotency keys without committing the UoW."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_if_new(self, event_id: UUID, source: str, event_type: str) -> bool:
        values = {
            "event_id": event_id,
            "source": source,
            "event_type": event_type,
            "processed_at": datetime.now(UTC),
        }
        dialect_name = self._session.get_bind().dialect.name
        if dialect_name == "postgresql":
            result = await self._session.execute(
                postgresql_insert(ProcessedWebhookModel)
                .values(**values)
                .on_conflict_do_nothing(index_elements=[ProcessedWebhookModel.event_id])
                .returning(ProcessedWebhookModel.event_id)
            )
            return result.scalar_one_or_none() is not None
        if dialect_name == "sqlite":
            result = await self._session.execute(
                sqlite_insert(ProcessedWebhookModel)
                .values(**values)
                .on_conflict_do_nothing(index_elements=[ProcessedWebhookModel.event_id])
                .returning(ProcessedWebhookModel.event_id)
            )
            return result.scalar_one_or_none() is not None

        try:
            async with self._session.begin_nested():
                await self._session.execute(
                    insert(ProcessedWebhookModel).values(**values)
                )
                await self._session.flush()
        except IntegrityError:
            existing = await self._session.get(ProcessedWebhookModel, event_id)
            if existing is not None:
                return False
            raise
        return True
