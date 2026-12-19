from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from course_service.application.ports import OutboxMessage, OutboxPort
from course_service.infrastructure.persistence.sqlalchemy.models import OutboxModel


class OutboxRepository(OutboxPort):
    def __init__(self, session: AsyncSession):
        self._session = session

    async def add(self, topic: str, payload: dict[str, object]) -> None:
        message = OutboxModel(topic=topic, payload=payload)
        self._session.add(message)

    async def pending(self) -> list[OutboxMessage]:
        query = (
            select(OutboxModel)
            .where(OutboxModel.published.is_(False))
            .order_by(OutboxModel.id)
        )
        result = await self._session.execute(query)
        messages = result.scalars().all()
        return [
            OutboxMessage(
                id=message.id,
                topic=message.topic,
                payload=message.payload,
                published=message.published,
            )
            for message in messages
        ]

    async def mark_published(self, message_id: int) -> None:
        result = await self._session.get(OutboxModel, message_id)
        if result:
            result.published = True
