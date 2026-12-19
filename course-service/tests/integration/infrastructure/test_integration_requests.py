import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from course_service.application.models.commands import AssignmentCreateData
from course_service.application.models.integration_requests import (
    IntegrationRequestDTO,
    IntegrationRequestStatus,
)
from course_service.application.ports import (
    CachePort,
    IntegrationRequestRepositoryPort,
)
from course_service.application.services.assignments import AssignmentService
from course_service.application.services.idempotency import IdempotencyService
from course_service.domain import Course, CourseStatus, MaterialsProcessingStatus
from course_service.infrastructure.persistence.locks import KeyedLockRegistry
from course_service.infrastructure.persistence.sqlalchemy.models.integration_requests import (
    IntegrationRequestModel,
)
from course_service.infrastructure.persistence.sqlalchemy.repositories.integration_requests import (
    IntegrationRequestRepository,
)
from course_service.infrastructure.persistence.sqlalchemy.unit_of_work import (
    UnitOfWork,
)


class NoOpCache(CachePort):
    async def get(self, key: str) -> str | None:
        return None

    async def set(self, key: str, value: str, ttl: int) -> None:
        pass

    async def delete(self, key: str) -> None:
        pass

    async def delete_pattern(self, pattern: str) -> None:
        pass


@pytest.mark.asyncio
async def test_assignment_with_materials_creates_pending_import_request_atomically(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime.now(UTC)
    course = Course(
        id=uuid4(),
        title="Materials integration course",
        description="A course for testing material import scheduling.",
        teacher_id=uuid4(),
        status=CourseStatus.ACTIVE,
        created_at=now,
        updated_at=now,
    )
    async with sqlalchemy_session_maker() as session, UnitOfWork(session) as uow:
        await uow.courses.create(course)

    async with sqlalchemy_session_maker() as session:
        service = AssignmentService(
            UnitOfWork(session),
            IdempotencyService(KeyedLockRegistry()),
            NoOpCache(),
        )
        assignment = await service.create(
            AssignmentCreateData(
                title="Materials assignment",
                description="Assignment with materials to be imported.",
                course_id=course.id,
                attempts_limit=2,
                date_start=now.date(),
                date_end=now.date(),
                materials_url="https://example.test/materials.zip",
            ),
            uuid4(),
        )

    async with sqlalchemy_session_maker() as session:
        request = await session.scalar(
            select(IntegrationRequestModel).where(
                IntegrationRequestModel.payload["assignment_id"].as_string()
                == str(assignment.id)
            )
        )

    assert assignment.material_processing_status is MaterialsProcessingStatus.PENDING
    assert request is not None
    assert request.service == "materials_storage"
    assert request.operation == "import_materials"
    assert request.payload == {
        "url": "https://example.test/materials.zip",
        "course_id": str(course.id),
        "assignment_id": str(assignment.id),
    }


@pytest.mark.asyncio
async def test_integration_request_creation_and_pending_filtering(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    async with sqlalchemy_session_maker() as session:
        repository = IntegrationRequestRepository(session)
        assert isinstance(repository, IntegrationRequestRepositoryPort)
        pending = await repository.add(
            "materials_storage", "import_materials", {"url": "https://example.test/a"}
        )
        due_retry = await repository.add(
            "materials_storage", "import_materials", {"url": "https://example.test/b"}
        )
        due_claim = await repository.claim_for_processing(
            due_retry.id, now=now, lease_until=now + timedelta(seconds=30)
        )
        assert due_claim is not None
        assert due_claim.processing_lease_until is not None
        assert await repository.mark_retry(
            due_retry.id,
            lease_until=due_claim.processing_lease_until,
            next_retry_at=now,
            last_error="temporary failure",
        )
        future_retry = await repository.add(
            "materials_storage", "import_materials", {"url": "https://example.test/c"}
        )
        future_claim = await repository.claim_for_processing(
            future_retry.id, now=now, lease_until=now + timedelta(seconds=30)
        )
        assert future_claim is not None
        assert future_claim.processing_lease_until is not None
        assert await repository.mark_retry(
            future_retry.id,
            lease_until=future_claim.processing_lease_until,
            next_retry_at=now + timedelta(seconds=1),
            last_error="retry later",
        )
        processing = await repository.add(
            "materials_storage", "import_materials", {"url": "https://example.test/d"}
        )
        processing_claim = await repository.claim_for_processing(
            processing.id, now=now, lease_until=now + timedelta(seconds=30)
        )
        assert processing_claim is not None
        await session.flush()

        assert isinstance(pending, IntegrationRequestDTO)
        assert pending.status is IntegrationRequestStatus.PENDING
        assert pending.attempts == 0
        assert await repository.get_by_id(pending.id) == pending
        pending_requests = await repository.get_pending(now=now)
        assert {request.id for request in pending_requests} == {
            pending.id,
            due_retry.id,
        }
        assert all(
            isinstance(request, IntegrationRequestDTO) for request in pending_requests
        )


@pytest.mark.asyncio
async def test_claim_transitions_and_error_state_persist(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    next_retry_at = now + timedelta(hours=1)
    async with sqlalchemy_session_maker() as session:
        repository = IntegrationRequestRepository(session)
        retry_request = await repository.add(
            "materials_storage", "import_materials", {"url": "https://example.test"}
        )

        assert (
            await repository.mark_accepted(
                retry_request.id, lease_until=now + timedelta(seconds=30)
            )
            is False
        )
        claimed = await repository.claim_for_processing(
            retry_request.id, now=now, lease_until=now + timedelta(seconds=30)
        )
        assert claimed is not None
        assert claimed.status is IntegrationRequestStatus.PROCESSING
        assert claimed.attempts == 1
        assert claimed.processing_lease_until is not None

        assert await repository.mark_retry(
            retry_request.id,
            lease_until=claimed.processing_lease_until,
            next_retry_at=next_retry_at,
            last_error="temporary failure",
        )
        retry_state = await repository.get_by_id(retry_request.id)
        assert retry_state is not None
        assert retry_state.status is IntegrationRequestStatus.RETRY
        assert retry_state.attempts == 1
        assert retry_state.last_error == "temporary failure"
        assert retry_state.next_retry_at == next_retry_at.replace(tzinfo=None)
        assert retry_state.processing_lease_until is None

        second_claim = await repository.claim_for_processing(
            retry_request.id,
            now=next_retry_at,
            lease_until=next_retry_at + timedelta(seconds=30),
        )
        assert second_claim is not None
        assert second_claim.attempts == 2
        assert second_claim.processing_lease_until is not None
        assert await repository.mark_accepted(
            retry_request.id,
            lease_until=second_claim.processing_lease_until,
        )
        accepted_state = await repository.get_by_id(retry_request.id)
        assert accepted_state is not None
        assert accepted_state.status is IntegrationRequestStatus.ACCEPTED
        assert accepted_state.last_error is None
        assert accepted_state.next_retry_at is None
        assert accepted_state.processing_lease_until is None

        failed_request = await repository.add(
            "materials_storage", "import_materials", {"url": "https://example.test"}
        )
        failed_claim = await repository.claim_for_processing(
            failed_request.id, now=now, lease_until=now + timedelta(seconds=30)
        )
        assert failed_claim is not None
        assert failed_claim.processing_lease_until is not None
        assert await repository.mark_failed(
            failed_request.id,
            lease_until=failed_claim.processing_lease_until,
            last_error="permanent failure",
        )
        failed_state = await repository.get_by_id(failed_request.id)
        assert failed_state is not None
        assert failed_state.status is IntegrationRequestStatus.FAILED
        assert failed_state.attempts == 1
        assert failed_state.last_error == "permanent failure"
        assert (
            await repository.mark_retry(
                failed_request.id,
                lease_until=failed_claim.processing_lease_until,
                next_retry_at=next_retry_at,
                last_error="stale update",
            )
            is False
        )


@pytest.mark.asyncio
async def test_concurrent_claims_only_admit_one_attempt(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    async with sqlalchemy_session_maker() as session, UnitOfWork(session) as uow:
        request = await uow.integration_requests.add(
            "materials_storage", "import_materials", {"url": "https://example.test"}
        )
        request_id = request.id

    now = datetime.now(UTC)

    async def claim() -> IntegrationRequestDTO | None:
        async with sqlalchemy_session_maker() as session, UnitOfWork(session) as uow:
            return await uow.integration_requests.claim_for_processing(
                request_id,
                now=now,
                lease_until=now + timedelta(seconds=30),
            )

    claims = await asyncio.gather(claim(), claim())
    assert sum(claimed is not None for claimed in claims) == 1

    async with sqlalchemy_session_maker() as session:
        persisted = await session.get(IntegrationRequestModel, request_id)
    assert persisted is not None
    assert persisted.status is IntegrationRequestStatus.PROCESSING
    assert persisted.attempts == 1


@pytest.mark.asyncio
async def test_expired_processing_lease_can_be_reclaimed_and_fences_old_worker(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    async with sqlalchemy_session_maker() as session:
        repository = IntegrationRequestRepository(session)
        request = await repository.add(
            "materials_storage", "import_materials", {"url": "https://example.test"}
        )
        first_claim = await repository.claim_for_processing(
            request.id, now=now, lease_until=now + timedelta(seconds=10)
        )
        assert first_claim is not None
        assert first_claim.processing_lease_until is not None
        await session.commit()

    reclaim_time = now + timedelta(seconds=11)
    async with sqlalchemy_session_maker() as session:
        repository = IntegrationRequestRepository(session)
        ready = await repository.get_pending(now=reclaim_time)
        assert [item.id for item in ready] == [request.id]
        second_claim = await repository.claim_for_processing(
            request.id,
            now=reclaim_time,
            lease_until=reclaim_time + timedelta(seconds=10),
            expected_lease_until=first_claim.processing_lease_until,
        )
        assert second_claim is not None
        assert second_claim.processing_lease_until is not None
        assert second_claim.attempts == 2
        assert (
            await repository.mark_accepted(
                request.id,
                lease_until=first_claim.processing_lease_until,
            )
            is False
        )
        assert await repository.mark_accepted(
            request.id,
            lease_until=second_claim.processing_lease_until,
        )


@pytest.mark.asyncio
async def test_defer_until_retries_without_attempt_and_respects_lease(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    retry_at = now + timedelta(seconds=15)
    async with sqlalchemy_session_maker() as session:
        repository = IntegrationRequestRepository(session)
        pending = await repository.add("materials_storage", "import_materials", {})
        assert await repository.defer_until(
            pending.id,
            expected_attempts=pending.attempts,
            expected_status=pending.status,
            now=now,
            retry_at=retry_at,
            last_error="Circuit breaker is open",
        )

        processing = await repository.add("materials_storage", "import_materials", {})
        active_lease = now + timedelta(seconds=30)
        claimed = await repository.claim_for_processing(
            processing.id, now=now, lease_until=active_lease
        )
        assert claimed is not None
        assert not await repository.defer_until(
            processing.id,
            expected_attempts=claimed.attempts,
            expected_status=claimed.status,
            now=now,
            retry_at=retry_at,
            last_error="Circuit breaker is open",
            expected_lease_until=active_lease,
        )
        assert await repository.defer_until(
            processing.id,
            expected_attempts=claimed.attempts,
            expected_status=claimed.status,
            now=active_lease + timedelta(seconds=1),
            retry_at=retry_at,
            last_error="Circuit breaker is open",
            expected_lease_until=active_lease,
        )
        await session.commit()

    async with sqlalchemy_session_maker() as session:
        persisted_pending = await session.get(IntegrationRequestModel, pending.id)
        persisted_processing = await session.get(IntegrationRequestModel, processing.id)
    assert persisted_pending is not None
    assert persisted_pending.status is IntegrationRequestStatus.RETRY
    assert persisted_pending.attempts == 0
    assert persisted_pending.next_retry_at == retry_at.replace(tzinfo=None)
    assert persisted_pending.last_error == "Circuit breaker is open"
    assert persisted_processing is not None
    assert persisted_processing.status is IntegrationRequestStatus.RETRY
    assert persisted_processing.attempts == 1
    assert persisted_processing.processing_lease_until is None


@pytest.mark.asyncio
async def test_defer_until_rejects_stale_dto_after_retry_schedule_changes(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    read_at = datetime.now(UTC).replace(microsecond=0)
    retry_becomes_due_at = read_at + timedelta(seconds=2)
    actual_next_retry_at = retry_becomes_due_at

    async with sqlalchemy_session_maker() as session:
        repository = IntegrationRequestRepository(session)
        created = await repository.add("materials_storage", "import_materials", {})
        await session.flush()
        stale_dto = (await repository.get_pending(now=read_at))[0]
        assert stale_dto.status is IntegrationRequestStatus.PENDING
        assert stale_dto.attempts == 0

        first_claim = await repository.claim_for_processing(
            created.id,
            now=read_at,
            lease_until=read_at + timedelta(seconds=30),
        )
        assert first_claim is not None
        assert first_claim.processing_lease_until is not None
        assert await repository.mark_retry(
            created.id,
            lease_until=first_claim.processing_lease_until,
            next_retry_at=read_at + timedelta(seconds=1),
            last_error="first transient failure",
        )

        second_claim = await repository.claim_for_processing(
            created.id,
            now=read_at + timedelta(seconds=1),
            lease_until=read_at + timedelta(seconds=31),
        )
        assert second_claim is not None
        assert second_claim.processing_lease_until is not None
        assert second_claim.attempts == 2
        assert await repository.mark_retry(
            created.id,
            lease_until=second_claim.processing_lease_until,
            next_retry_at=actual_next_retry_at,
            last_error="latest transient failure",
        )
        await session.commit()

    async with sqlalchemy_session_maker() as session:
        repository = IntegrationRequestRepository(session)
        updated = await repository.defer_until(
            created.id,
            expected_attempts=stale_dto.attempts,
            expected_status=stale_dto.status,
            now=retry_becomes_due_at,
            retry_at=retry_becomes_due_at + timedelta(hours=1),
            last_error="stale Circuit Breaker deferral",
            expected_lease_until=stale_dto.processing_lease_until,
        )
        assert updated is False
        await session.commit()

    async with sqlalchemy_session_maker() as session:
        persisted = await session.get(IntegrationRequestModel, created.id)
    assert persisted is not None
    assert persisted.status is IntegrationRequestStatus.RETRY
    assert persisted.attempts == 2
    assert persisted.next_retry_at == actual_next_retry_at.replace(tzinfo=None)
    assert persisted.last_error == "latest transient failure"


@pytest.mark.asyncio
async def test_unit_of_work_shares_session_and_commits_integration_request(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    async with sqlalchemy_session_maker() as session:
        unit_of_work = UnitOfWork(session)
        async with unit_of_work:
            request = await unit_of_work.integration_requests.add(
                "materials_storage", "import_materials", {"url": "https://example.test"}
            )
            assert unit_of_work._integration_requests._session is session
            assert isinstance(request, IntegrationRequestDTO)
            request_id = request.id

    async with sqlalchemy_session_maker() as verification_session:
        persisted = await verification_session.get(IntegrationRequestModel, request_id)
    assert persisted is not None
    assert persisted.payload == {"url": "https://example.test"}


@pytest.mark.asyncio
async def test_unit_of_work_rolls_back_integration_request_creation(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    async with sqlalchemy_session_maker() as session:
        unit_of_work = UnitOfWork(session)
        with pytest.raises(RuntimeError, match="rollback transaction"):
            async with unit_of_work:
                request = await unit_of_work.integration_requests.add(
                    "materials_storage", "import_materials", {"url": "rollback"}
                )
                request_id = request.id
                raise RuntimeError("rollback transaction")

    async with sqlalchemy_session_maker() as verification_session:
        persisted = await verification_session.get(IntegrationRequestModel, request_id)
        rows = await verification_session.scalars(
            select(IntegrationRequestModel).where(
                IntegrationRequestModel.id == request_id
            )
        )
    assert persisted is None
    assert rows.all() == []
