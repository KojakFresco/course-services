import logging

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from course_service.application.ports import EventPublisherPort
from course_service.infrastructure.persistence.sqlalchemy.unit_of_work import (
    UnitOfWork,
)

logger = logging.getLogger(__name__)


class OutboxDispatcher:
    def __init__(
        self,
        session_maker: async_sessionmaker[AsyncSession],
        publisher: EventPublisherPort,
    ) -> None:
        self._session_maker = session_maker
        self._publisher = publisher

    async def dispatch_pending(self) -> int:
        async with self._session_maker() as session, UnitOfWork(session) as uow:
            messages = await uow.outbox.pending()

        published_count = 0
        failures: list[Exception] = []
        for message in messages:
            try:
                await self._publisher.publish(message.topic, message.payload)
            except Exception as error:
                logger.exception("Failed to publish outbox message %s", message.id)
                failures.append(error)
                continue

            async with self._session_maker() as session, UnitOfWork(session) as uow:
                await uow.outbox.mark_published(message.id)
            published_count += 1

        if failures:
            raise ExceptionGroup(
                "Failed to publish one or more outbox messages", failures
            )
        return published_count
