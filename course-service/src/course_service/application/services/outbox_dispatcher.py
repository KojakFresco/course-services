import logging
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

from course_service.application.ports import (
    EventPublisherPort,
    UnitOfWorkPort,
)

logger = logging.getLogger(__name__)


class OutboxDispatcher:
    def __init__(
        self,
        unit_of_work_factory: Callable[[], AbstractAsyncContextManager[UnitOfWorkPort]],
        publisher: EventPublisherPort,
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._publisher = publisher

    async def dispatch_pending(self) -> int:
        async with self._unit_of_work_factory() as uow:
            messages = await uow.outbox.pending()
        logger.info("Found %d pending outbox messages", len(messages))

        published_count = 0
        failures: list[Exception] = []

        for message in messages:
            try:
                await self._publisher.publish(message.topic, message.payload)
            except Exception as error:
                logger.exception("Failed to publish outbox message %s", message.id)
                failures.append(error)
                continue

            async with self._unit_of_work_factory() as uow:
                await uow.outbox.mark_published(message.id)
                logger.info(
                    "Published outbox message %s to topic %s",
                    message.id,
                    message.topic,
                )

            published_count += 1

        if failures:
            raise ExceptionGroup(
                "Failed to publish one or more outbox messages", failures
            )

        return published_count
