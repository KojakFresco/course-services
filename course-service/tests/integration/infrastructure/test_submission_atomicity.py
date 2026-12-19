from collections.abc import Sequence
from datetime import UTC, date, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from course_service.application.message_contracts import (
    CHECKS_COMMAND_TOPIC,
    SIMILARITY_COMMAND_TOPIC,
)
from course_service.application.models.commands import SubmissionCreateData
from course_service.application.services.idempotency import IdempotencyService
from course_service.application.services.submissions import SubmissionService
from course_service.domain.entities import CourseStatus, Submission
from course_service.infrastructure.persistence.locks import KeyedLockRegistry
from course_service.infrastructure.persistence.sqlalchemy.models import (
    AssignmentModel,
    CourseModel,
    IdempotencyModel,
    OutboxModel,
    SubmissionModel,
)
from course_service.infrastructure.persistence.sqlalchemy.unit_of_work import (
    UnitOfWork,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def submission_request() -> SubmissionCreateData:
    return SubmissionCreateData(
        assignment_id=uuid4(),
        student_id=uuid4(),
        repository_url="https://github.com/student/atomicity",
    )


async def _seed_assignment(
    session_maker: async_sessionmaker[AsyncSession],
    assignment_id: UUID,
) -> None:
    now = datetime.now(UTC)
    course_id = uuid4()
    async with session_maker() as session:
        session.add_all(
            [
                CourseModel(
                    id=course_id,
                    title="Integration course",
                    description="Course for submission atomicity tests",
                    teacher_id=uuid4(),
                    status=CourseStatus.ACTIVE,
                    created_at=now,
                    updated_at=now,
                ),
                AssignmentModel(
                    id=assignment_id,
                    course_id=course_id,
                    title="Integration assignment",
                    description="Assignment for submission atomicity tests",
                    attempts_limit=3,
                    date_start=date(2026, 1, 1),
                    date_end=date(2026, 12, 31),
                    created_at=now,
                    updated_at=now,
                ),
            ]
        )
        await session.commit()


async def _create_submission_service(
    session_maker: async_sessionmaker[AsyncSession],
    request: SubmissionCreateData,
    key: UUID,
) -> Submission:
    async with session_maker() as session:
        service = SubmissionService(
            UnitOfWork(session),
            IdempotencyService(KeyedLockRegistry()),
        )
        return await service.create(request, key)


@pytest.mark.asyncio
async def test_submission_creation_commits_submission_idempotency_and_outbox(
    postgres_session_maker: async_sessionmaker[AsyncSession],
    submission_request: SubmissionCreateData,
) -> None:
    key = uuid4()
    await _seed_assignment(postgres_session_maker, submission_request.assignment_id)

    submission = await _create_submission_service(
        postgres_session_maker, submission_request, key
    )

    async with postgres_session_maker() as verification_session:
        persisted_submission = await verification_session.get(
            SubmissionModel, submission.id
        )
        persisted_key = await verification_session.get(
            IdempotencyModel, ("create_submission", str(key))
        )
        outbox_result = await verification_session.execute(
            select(OutboxModel).order_by(OutboxModel.topic)
        )
        outbox_messages: Sequence[OutboxModel] = outbox_result.scalars().all()

    assert persisted_submission is not None
    assert persisted_submission.assignment_id == submission_request.assignment_id
    assert persisted_submission.student_id == submission_request.student_id
    assert persisted_key is not None
    assert persisted_key.entity_id == submission.id
    assert [(message.topic, message.payload) for message in outbox_messages] == [
        (
            CHECKS_COMMAND_TOPIC,
            {
                "submission_id": str(submission.id),
                "assignment_id": str(submission_request.assignment_id),
                "repository_url": str(submission_request.repository_url),
            },
        ),
        (
            SIMILARITY_COMMAND_TOPIC,
            {
                "submission_id": str(submission.id),
                "assignment_id": str(submission_request.assignment_id),
                "repository_url": str(submission_request.repository_url),
            },
        ),
    ]


@pytest.mark.asyncio
async def test_submission_creation_rolls_back_when_idempotency_save_fails(
    postgres_session_maker: async_sessionmaker[AsyncSession],
    submission_request: SubmissionCreateData,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = uuid4()
    await _seed_assignment(postgres_session_maker, submission_request.assignment_id)

    async with postgres_session_maker() as setup_session:
        await setup_session.execute(
            text(
                """
                CREATE FUNCTION reject_submission_idempotency_key()
                RETURNS trigger
                LANGUAGE plpgsql
                AS $$
                BEGIN
                    IF NEW.operation = 'create_submission' THEN
                        IF (SELECT count(*) FROM submissions) = 1
                            AND (
                                SELECT count(*)
                                FROM outbox_messages
                                WHERE topic IN (
                                    'checks.command',
                                    'similarity.command'
                                )
                            ) = 2
                            AND (
                                SELECT count(*)
                                FROM outbox_messages
                                WHERE topic = 'checks.command'
                            ) = 1
                            AND (
                                SELECT count(*)
                                FROM outbox_messages
                                WHERE topic = 'similarity.command'
                            ) = 1 THEN
                            RAISE EXCEPTION 'forced idempotency save failure';
                        ELSE
                            RAISE EXCEPTION
                                'submission and outbox were not flushed before idempotency key';
                        END IF;
                    END IF;
                    RETURN NEW;
                END;
                $$;

                """
            )
        )
        await setup_session.execute(
            text(
                """
                CREATE TRIGGER reject_submission_idempotency_key
                BEFORE INSERT ON idempotency_keys
                FOR EACH ROW
                EXECUTE FUNCTION reject_submission_idempotency_key()
                """
            )
        )
        await setup_session.commit()

    with pytest.raises(DBAPIError, match="forced idempotency save failure"):
        async with postgres_session_maker() as session:
            uow = UnitOfWork(session)
            save_idempotency_key = uow.idempotency.save

            async def flush_before_idempotency_save(
                operation: str, key: str, entity_id: UUID
            ) -> None:
                await session.flush()
                await save_idempotency_key(operation, key, entity_id)

            monkeypatch.setattr(uow.idempotency, "save", flush_before_idempotency_save)
            service = SubmissionService(
                uow,
                IdempotencyService(KeyedLockRegistry()),
            )
            await service.create(submission_request, key)

    async with postgres_session_maker() as verification_session:
        submission_count = await verification_session.scalar(
            select(func.count()).select_from(SubmissionModel)
        )
        idempotency_count = await verification_session.scalar(
            select(func.count()).select_from(IdempotencyModel)
        )
        outbox_count = await verification_session.scalar(
            select(func.count()).select_from(OutboxModel)
        )

    assert submission_count == 0
    assert idempotency_count == 0
    assert outbox_count == 0
