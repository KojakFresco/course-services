from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from course_service.application.ports import IdempotencyRepositoryPort
from course_service.infrastructure.persistence.sqlalchemy.models.idempotency import (
    IdempotencyModel,
)


class IdempotencyRepository(IdempotencyRepositoryPort):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, operation: str, key: str) -> UUID | None:
        idempotency_model = await self._session.get(IdempotencyModel, (operation, key))
        if idempotency_model is None:
            return None
        return idempotency_model.entity_id

    async def save(self, operation: str, key: str, entity_id: UUID) -> None:
        self._session.add(
            IdempotencyModel(
                operation=operation,
                key=key,
                entity_id=entity_id,
            )
        )
