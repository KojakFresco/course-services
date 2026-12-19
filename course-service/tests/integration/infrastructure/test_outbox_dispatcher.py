from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from course_service.application.services.outbox_dispatcher import OutboxDispatcher
from course_service.infrastructure.messaging.mock_kafka import MockKafkaPublisher
from course_service.infrastructure.persistence.sqlalchemy.models import OutboxModel
from course_service.infrastructure.persistence.sqlalchemy.unit_of_work import (
    UnitOfWork,
)

pytestmark = pytest.mark.integration


def _unit_of_work_factory(
    session_maker: async_sessionmaker[AsyncSession],
    unit_of_work_type: type[UnitOfWork] = UnitOfWork,
) -> Callable[[], AbstractAsyncContextManager[UnitOfWork]]:
    @asynccontextmanager
    async def create_unit_of_work() -> AsyncIterator[UnitOfWork]:
        async with session_maker() as session, unit_of_work_type(session) as uow:
            yield uow

    return create_unit_of_work


async def _seed_outbox_messages(
    session_maker: async_sessionmaker[AsyncSession],
    topics: Sequence[str],
) -> None:
    async with session_maker() as session:
        session.add_all(
            OutboxModel(topic=topic, payload={"topic": topic}) for topic in topics
        )
        await session.commit()


async def _get_outbox_messages(
    session_maker: async_sessionmaker[AsyncSession],
) -> list[OutboxModel]:
    async with session_maker() as session:
        result = await session.execute(select(OutboxModel).order_by(OutboxModel.id))
        return list(result.scalars().all())


@pytest.mark.asyncio
async def test_dispatch_pending_publishes_and_marks_message(
    postgres_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_outbox_messages(postgres_session_maker, ["checks.command"])
    publisher = MockKafkaPublisher()
    dispatcher = OutboxDispatcher(
        _unit_of_work_factory(postgres_session_maker), publisher
    )

    dispatched_count = await dispatcher.dispatch_pending()
    messages = await _get_outbox_messages(postgres_session_maker)

    assert dispatched_count == 1
    assert [(message.topic, message.payload) for message in publisher.messages] == [
        ("checks.command", {"topic": "checks.command"})
    ]
    assert len(messages) == 1
    assert messages[0].published is True


@pytest.mark.asyncio
async def test_dispatch_pending_leaves_message_unpublished_on_publish_error(
    postgres_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_outbox_messages(postgres_session_maker, ["checks.command"])

    class FailingPublisher:
        async def publish(self, topic: str, payload: dict[str, object]) -> None:
            raise RuntimeError("publisher unavailable")

    dispatcher = OutboxDispatcher(
        _unit_of_work_factory(postgres_session_maker), FailingPublisher()
    )

    with pytest.raises(ExceptionGroup, match="Failed to publish"):
        await dispatcher.dispatch_pending()

    messages = await _get_outbox_messages(postgres_session_maker)
    assert len(messages) == 1
    assert messages[0].published is False


@pytest.mark.asyncio
async def test_dispatch_pending_continues_after_one_message_fails(
    postgres_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_outbox_messages(
        postgres_session_maker,
        ["checks.command", "failed.command", "similarity.command"],
    )

    class SelectivePublisher:
        def __init__(self) -> None:
            self.topics: list[str] = []

        async def publish(self, topic: str, payload: dict[str, object]) -> None:
            self.topics.append(topic)
            if topic == "failed.command":
                raise RuntimeError("publisher unavailable")

    publisher = SelectivePublisher()
    dispatcher = OutboxDispatcher(
        _unit_of_work_factory(postgres_session_maker), publisher
    )

    with pytest.raises(ExceptionGroup, match="Failed to publish"):
        await dispatcher.dispatch_pending()

    messages = await _get_outbox_messages(postgres_session_maker)
    assert publisher.topics == [
        "checks.command",
        "failed.command",
        "similarity.command",
    ]
    assert [(message.topic, message.published) for message in messages] == [
        ("checks.command", True),
        ("failed.command", False),
        ("similarity.command", True),
    ]


@pytest.mark.asyncio
async def test_dispatcher_uses_its_own_sessions(
    postgres_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_outbox_messages(postgres_session_maker, ["checks.command"])
    request_session = postgres_session_maker()
    created_sessions: list[AsyncSession] = []

    class TrackingUnitOfWork(UnitOfWork):
        def __init__(self, session: AsyncSession) -> None:
            super().__init__(session)
            created_sessions.append(session)

    try:
        dispatcher = OutboxDispatcher(
            _unit_of_work_factory(postgres_session_maker, TrackingUnitOfWork),
            MockKafkaPublisher(),
        )
        await dispatcher.dispatch_pending()
    finally:
        await request_session.close()

    assert len(created_sessions) == 2
    assert all(session is not request_session for session in created_sessions)
    assert created_sessions[0] is not created_sessions[1]
