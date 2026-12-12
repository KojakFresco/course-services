import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from course_service.application.models.integration_requests import (
    IntegrationRequestDTO,
    IntegrationRequestStatus,
)
from course_service.application.ports import IntegrationRequestRepositoryPort
from course_service.infrastructure.persistence.sqlalchemy.models.integration_requests import (
    IntegrationRequestModel,
)
from course_service.infrastructure.persistence.sqlalchemy.repositories.integration_requests import (
    IntegrationRequestRepository,
)
from course_service.infrastructure.persistence.sqlalchemy.unit_of_work import (
    UnitOfWork,
)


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
