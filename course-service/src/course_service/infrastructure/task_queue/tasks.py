import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from taskiq import Context, TaskiqDepends, TaskiqEvents, TaskiqState

from course_service.application.ports import UnitOfWorkPort
from course_service.application.services.outbox_dispatcher import OutboxDispatcher
from course_service.core.config import get_settings
from course_service.infrastructure.messaging.mock_kafka import MockKafkaPublisher
from course_service.infrastructure.persistence.sqlalchemy.database import Database
from course_service.infrastructure.persistence.sqlalchemy.unit_of_work import (
    UnitOfWork,
)
from course_service.infrastructure.task_queue.broker import broker

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

logger = logging.getLogger(__name__)


@broker.on_event(TaskiqEvents.WORKER_STARTUP)
async def on_worker_startup(state: TaskiqState) -> None:
    settings = get_settings()
    database = Database(settings.database_url)
    publisher = MockKafkaPublisher()

    @asynccontextmanager
    async def unit_of_work() -> AsyncIterator[UnitOfWorkPort]:
        async with (
            database.session_maker() as session,
            UnitOfWork(session) as uow,
        ):
            yield uow

    state.database = database
    state.outbox_dispatcher = OutboxDispatcher(
        unit_of_work_factory=unit_of_work,
        publisher=publisher,
    )


@broker.on_event(TaskiqEvents.WORKER_SHUTDOWN)
async def on_worker_shutdown(state: TaskiqState) -> None:
    await state.database.dispose()


@broker.task(
    schedule=[{"interval": 5}],
    retry_on_error=True,
    max_retries=3,
)
async def dispatch_outbox(
    context: Annotated[Context, TaskiqDepends()],
) -> int:
    logger.info("Starting outbox dispatch task")

    dispatcher: OutboxDispatcher = context.state.outbox_dispatcher
    published_count = await dispatcher.dispatch_pending()

    logger.info(
        "Outbox dispatch task completed: %d messages published",
        published_count,
    )
    return published_count
