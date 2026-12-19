import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from course_service.application.errors import (
    PermanentIntegrationRequestError,
    RetryableIntegrationRequestError,
)
from course_service.application.models.integration_requests import (
    IntegrationRequestDTO,
    IntegrationRequestStatus,
)
from course_service.application.models.materials import MaterialsImportReceipt
from course_service.application.ports import CachePort, UnitOfWorkPort
from course_service.application.services.bulkhead import BulkheadRegistry
from course_service.application.services.circuit_breaker import (
    CircuitBreakerRegistry,
    CircuitState,
)
from course_service.application.services.integration_request_dispatcher import (
    IntegrationRequestDispatcher,
    calculate_retry_at,
    calculate_retry_delay,
)
from course_service.application.services.integration_request_handlers import (
    MaterialsStorageImportHandler,
)
from course_service.core.config import (
    AppSettings,
    IntegrationRequestsSettings,
    Settings,
)
from course_service.domain import CourseStatus, MaterialsProcessingStatus
from course_service.infrastructure.persistence.sqlalchemy.models.assignments import (
    AssignmentModel,
)
from course_service.infrastructure.persistence.sqlalchemy.models.courses import (
    CourseModel,
)
from course_service.infrastructure.persistence.sqlalchemy.models.integration_requests import (
    IntegrationRequestModel,
)
from course_service.infrastructure.persistence.sqlalchemy.repositories.integration_requests import (
    IntegrationRequestRepository,
)
from course_service.infrastructure.persistence.sqlalchemy.unit_of_work import (
    UnitOfWork,
)

pytestmark = pytest.mark.integration

MATERIALS_SERVICE = "materials_storage"
IMPORT_OPERATION = "import_materials"


class NoOpCache(CachePort):
    async def get(self, key: str) -> str | None:
        return None

    async def set(self, key: str, value: str, ttl: int) -> None:
        pass

    async def delete(self, key: str) -> None:
        pass

    async def delete_pattern(self, pattern: str) -> None:
        pass


class ScriptedMaterialsStorage:
    def __init__(self) -> None:
        self.calls: list[tuple[str, UUID, UUID, str]] = []
        self.outcomes: list[Exception | None] = []
        self.on_call: Callable[[], None] | None = None

    async def import_materials(
        self,
        source_url: str,
        course_id: UUID,
        assignment_id: UUID,
        idempotency_key: str,
    ) -> MaterialsImportReceipt:
        self.calls.append((source_url, course_id, assignment_id, idempotency_key))
        if self.on_call is not None:
            self.on_call()
        outcome = self.outcomes.pop(0) if self.outcomes else None
        if outcome is not None:
            raise outcome
        return MaterialsImportReceipt(id="storage-job", status="processing")


def _uow_factory(
    session_maker: async_sessionmaker[AsyncSession],
    on_active_change: Callable[[int], None] | None = None,
) -> Callable[[], AbstractAsyncContextManager[UnitOfWorkPort]]:
    @asynccontextmanager
    async def create_uow() -> AsyncIterator[UnitOfWorkPort]:
        async with session_maker() as session, UnitOfWork(session) as unit_of_work:
            if on_active_change is not None:
                on_active_change(1)
            try:
                yield unit_of_work
            finally:
                if on_active_change is not None:
                    on_active_change(-1)

    return create_uow


def _dispatcher(
    session_maker: async_sessionmaker[AsyncSession],
    storage: ScriptedMaterialsStorage,
    *,
    now: datetime,
    active_transactions: list[int] | None = None,
    max_concurrency: int = 4,
    max_attempts: int = 4,
    retry_after_random: float = 0.0,
    circuit_breakers: CircuitBreakerRegistry | None = None,
    bulkheads: BulkheadRegistry | None = None,
) -> IntegrationRequestDispatcher:
    def track_active(delta: int) -> None:
        if active_transactions is not None:
            active_transactions[0] += delta

    return IntegrationRequestDispatcher(
        cache=NoOpCache(),
        unit_of_work_factory=_uow_factory(session_maker, track_active),
        handlers={
            (MATERIALS_SERVICE, IMPORT_OPERATION): MaterialsStorageImportHandler(
                storage, configured=True
            )
        },
        circuit_breakers=circuit_breakers
        or CircuitBreakerRegistry(
            window_size=50,
            minimum_requests=10,
            error_threshold=0.5,
            open_seconds=15,
            half_open_max_probes=2,
            clock=lambda: now,
        ),
        bulkheads=bulkheads
        or BulkheadRegistry(
            limits={MATERIALS_SERVICE: max_concurrency},
            default_limit=max_concurrency,
        ),
        poll_interval=0.01,
        batch_size=max_concurrency,
        max_attempts=max_attempts,
        base_delay=2.0,
        max_delay=30.0,
        jitter_ratio=0.2,
        processing_lease_seconds=45.0,
        clock=lambda: now,
        random_uniform=lambda low, high: min(high, max(low, retry_after_random)),
    )


async def _add_request(
    session_maker: async_sessionmaker[AsyncSession],
    *,
    payload: dict[str, object] | None = None,
    service: str = MATERIALS_SERVICE,
    operation: str = IMPORT_OPERATION,
) -> IntegrationRequestDTO:
    async with session_maker() as session, UnitOfWork(session) as uow:
        return await uow.integration_requests.add(
            service,
            operation,
            payload
            if payload is not None
            else {
                "url": "https://example.test/materials.zip",
                "course_id": str(uuid4()),
                "assignment_id": str(uuid4()),
            },
        )


async def _load_request(
    session_maker: async_sessionmaker[AsyncSession], request_id: UUID
) -> IntegrationRequestModel:
    async with session_maker() as session:
        request = await session.get(IntegrationRequestModel, request_id)
    assert request is not None
    return request


@pytest.mark.asyncio
async def test_dispatch_sends_once_and_accepts_outside_database_transaction(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime.now(UTC)
    request = await _add_request(sqlalchemy_session_maker)
    storage = ScriptedMaterialsStorage()
    active_transactions = [0]

    def assert_no_transaction() -> None:
        assert active_transactions[0] == 0

    storage.on_call = assert_no_transaction
    dispatcher = _dispatcher(
        sqlalchemy_session_maker,
        storage,
        now=now,
        active_transactions=active_transactions,
    )

    await dispatcher.dispatch_pending_once()

    persisted = await _load_request(sqlalchemy_session_maker, request.id)
    assert len(storage.calls) == 1
    assert storage.calls[0][3] == str(request.id)
    assert persisted.status is IntegrationRequestStatus.ACCEPTED
    assert persisted.attempts == 1
    assert persisted.processing_lease_until is None
    assert active_transactions == [0]


@pytest.mark.asyncio
async def test_material_processing_status_tracks_retry_acceptance_and_failure(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime.now(UTC)
    course_id = uuid4()
    assignment_id = uuid4()
    async with sqlalchemy_session_maker() as session:
        session.add(
            CourseModel(
                id=course_id,
                title="Materials status course",
                description="A course for testing material status transitions.",
                teacher_id=uuid4(),
                status=CourseStatus.ACTIVE,
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            AssignmentModel(
                id=assignment_id,
                course_id=course_id,
                title="Materials status assignment",
                description="An assignment with a queued material import.",
                attempts_limit=2,
                date_start=now.date(),
                date_end=now.date(),
                materials_url="https://example.test/materials.zip",
                material_processing_status=MaterialsProcessingStatus.PENDING,
                created_at=now,
                updated_at=now,
            )
        )
        await session.commit()

    request = await _add_request(
        sqlalchemy_session_maker,
        payload={
            "url": "https://example.test/materials.zip",
            "course_id": str(course_id),
            "assignment_id": str(assignment_id),
        },
    )
    storage = ScriptedMaterialsStorage()
    storage.outcomes = [RetryableIntegrationRequestError("temporary"), None]
    first_dispatcher = _dispatcher(sqlalchemy_session_maker, storage, now=now)

    await first_dispatcher.dispatch_pending_once()
    async with sqlalchemy_session_maker() as session:
        assignment = await session.get(AssignmentModel, assignment_id)
    assert assignment is not None
    assert assignment.material_processing_status is MaterialsProcessingStatus.PENDING

    retrying = await _load_request(sqlalchemy_session_maker, request.id)
    assert retrying.next_retry_at is not None
    second_dispatcher = _dispatcher(
        sqlalchemy_session_maker,
        storage,
        now=retrying.next_retry_at + timedelta(seconds=1),
    )
    await second_dispatcher.dispatch_pending_once()
    async with sqlalchemy_session_maker() as session:
        assignment = await session.get(AssignmentModel, assignment_id)
    assert assignment is not None
    assert assignment.material_processing_status is MaterialsProcessingStatus.PROCESSING

    failed_assignment_id = uuid4()
    async with sqlalchemy_session_maker() as session:
        session.add(
            AssignmentModel(
                id=failed_assignment_id,
                course_id=course_id,
                title="Rejected materials assignment",
                description="An assignment whose import is permanently rejected.",
                attempts_limit=2,
                date_start=now.date(),
                date_end=now.date(),
                materials_url="https://example.test/invalid.zip",
                material_processing_status=MaterialsProcessingStatus.PENDING,
                created_at=now,
                updated_at=now,
            )
        )
        await session.commit()
    await _add_request(
        sqlalchemy_session_maker,
        payload={
            "url": "https://example.test/invalid.zip",
            "course_id": str(course_id),
            "assignment_id": str(failed_assignment_id),
        },
    )
    rejected_storage = ScriptedMaterialsStorage()
    rejected_storage.outcomes = [
        PermanentIntegrationRequestError("unsupported file", status_code=400)
    ]
    rejected_dispatcher = _dispatcher(
        sqlalchemy_session_maker, rejected_storage, now=now
    )
    await rejected_dispatcher.dispatch_pending_once()
    async with sqlalchemy_session_maker() as session:
        failed_assignment = await session.get(AssignmentModel, failed_assignment_id)
    assert failed_assignment is not None
    assert (
        failed_assignment.material_processing_status is MaterialsProcessingStatus.FAILED
    )
    assert failed_assignment.material_processing_error == "unsupported file"


@pytest.mark.asyncio
async def test_retry_uses_backoff_and_stable_idempotency_key(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime(2026, 12, 13, 12, tzinfo=UTC)
    request = await _add_request(sqlalchemy_session_maker)
    storage = ScriptedMaterialsStorage()
    storage.outcomes = [
        RetryableIntegrationRequestError(
            "temporary", retry_after_at=now + timedelta(seconds=20)
        ),
        None,
    ]
    dispatcher = _dispatcher(
        sqlalchemy_session_maker,
        storage,
        now=now,
        retry_after_random=0.5,
    )

    await dispatcher.dispatch_pending_once()
    retrying = await _load_request(sqlalchemy_session_maker, request.id)
    assert retrying.status is IntegrationRequestStatus.RETRY
    assert retrying.attempts == 1
    assert retrying.next_retry_at == (now + timedelta(seconds=20)).replace(tzinfo=None)

    assert retrying.next_retry_at is not None
    second_dispatcher = _dispatcher(
        sqlalchemy_session_maker,
        storage,
        now=retrying.next_retry_at.replace(tzinfo=UTC),
    )
    await second_dispatcher.dispatch_pending_once()
    accepted = await _load_request(sqlalchemy_session_maker, request.id)
    assert accepted.status is IntegrationRequestStatus.ACCEPTED
    assert accepted.attempts == 2
    assert [call[3] for call in storage.calls] == [str(request.id), str(request.id)]


@pytest.mark.asyncio
async def test_permanent_error_and_attempt_exhaustion_mark_failed(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime.now(UTC)
    permanent_request = await _add_request(sqlalchemy_session_maker)
    permanent_storage = ScriptedMaterialsStorage()
    permanent_storage.outcomes = [PermanentIntegrationRequestError("bad request")]
    await _dispatcher(
        sqlalchemy_session_maker,
        permanent_storage,
        now=now,
    ).dispatch_pending_once()
    permanent = await _load_request(sqlalchemy_session_maker, permanent_request.id)
    assert permanent.status is IntegrationRequestStatus.FAILED
    assert permanent.attempts == 1

    exhausted_request = await _add_request(sqlalchemy_session_maker)
    retrying_storage = ScriptedMaterialsStorage()
    retrying_storage.outcomes = [RetryableIntegrationRequestError("timeout")]
    await _dispatcher(
        sqlalchemy_session_maker,
        retrying_storage,
        now=now,
        max_attempts=1,
    ).dispatch_pending_once()
    exhausted = await _load_request(sqlalchemy_session_maker, exhausted_request.id)
    assert exhausted.status is IntegrationRequestStatus.FAILED
    assert exhausted.attempts == 1


@pytest.mark.asyncio
async def test_permanent_http_4xx_does_not_count_as_circuit_failure(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime.now(UTC)
    request = await _add_request(sqlalchemy_session_maker)
    storage = ScriptedMaterialsStorage()
    storage.outcomes = [
        PermanentIntegrationRequestError("bad request", status_code=400)
    ]
    breaker_registry = CircuitBreakerRegistry(
        window_size=10,
        minimum_requests=10,
        error_threshold=0.5,
        open_seconds=15,
        half_open_max_probes=2,
        clock=lambda: now,
    )

    await _dispatcher(
        sqlalchemy_session_maker,
        storage,
        now=now,
        circuit_breakers=breaker_registry,
    ).dispatch_pending_once()

    snapshot = await breaker_registry.for_service(MATERIALS_SERVICE).snapshot()
    persisted = await _load_request(sqlalchemy_session_maker, request.id)
    assert snapshot.observations == (True,)
    assert persisted.status is IntegrationRequestStatus.FAILED


@pytest.mark.asyncio
async def test_missing_handler_and_invalid_payload_do_not_consume_attempts(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime.now(UTC)
    missing_request = await _add_request(
        sqlalchemy_session_maker,
        service="unknown_storage",
    )
    storage = ScriptedMaterialsStorage()
    missing_dispatcher = IntegrationRequestDispatcher(
        cache=NoOpCache(),
        unit_of_work_factory=_uow_factory(sqlalchemy_session_maker),
        handlers={},
        circuit_breakers=CircuitBreakerRegistry(
            window_size=10,
            minimum_requests=10,
            error_threshold=0.5,
            open_seconds=15,
            half_open_max_probes=2,
            clock=lambda: now,
        ),
        bulkheads=BulkheadRegistry(limits={MATERIALS_SERVICE: 10}, default_limit=10),
        poll_interval=1,
        batch_size=4,
        max_attempts=4,
        base_delay=1,
        max_delay=10,
        jitter_ratio=0,
        processing_lease_seconds=30,
        clock=lambda: now,
        random_uniform=lambda low, high: 0,
    )
    await missing_dispatcher.dispatch_pending_once()
    missing = await _load_request(sqlalchemy_session_maker, missing_request.id)
    assert missing.status is IntegrationRequestStatus.FAILED
    assert missing.attempts == 0
    assert storage.calls == []

    invalid_request = await _add_request(
        sqlalchemy_session_maker,
        payload={"url": "", "course_id": "invalid", "assignment_id": "invalid"},
    )
    await _dispatcher(
        sqlalchemy_session_maker,
        storage,
        now=now,
    ).dispatch_pending_once()
    invalid = await _load_request(sqlalchemy_session_maker, invalid_request.id)
    assert invalid.status is IntegrationRequestStatus.FAILED
    assert invalid.attempts == 0
    assert storage.calls == []


@pytest.mark.asyncio
async def test_failed_atomic_claim_does_not_call_http(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = await _add_request(sqlalchemy_session_maker)
    storage = ScriptedMaterialsStorage()

    async def fail_claim(
        repository: IntegrationRequestRepository,
        request_id: UUID,
        *,
        now: datetime,
        lease_until: datetime,
        expected_lease_until: datetime | None = None,
    ) -> IntegrationRequestDTO | None:
        return None

    monkeypatch.setattr(
        IntegrationRequestRepository, "claim_for_processing", fail_claim
    )
    await _dispatcher(
        sqlalchemy_session_maker,
        storage,
        now=datetime.now(UTC),
    ).dispatch_pending_once()

    persisted = await _load_request(sqlalchemy_session_maker, request.id)
    assert storage.calls == []
    assert persisted.status is IntegrationRequestStatus.PENDING
    assert persisted.attempts == 0


@pytest.mark.asyncio
async def test_open_circuit_defers_request_without_attempt_or_http_call(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime(2026, 12, 13, 12, tzinfo=UTC)
    request = await _add_request(sqlalchemy_session_maker)
    breaker_registry = CircuitBreakerRegistry(
        window_size=1,
        minimum_requests=1,
        error_threshold=0.5,
        open_seconds=15,
        half_open_max_probes=2,
        clock=lambda: now,
    )
    breaker = breaker_registry.for_service(MATERIALS_SERVICE)
    permit = (await breaker.try_acquire()).permit
    assert permit is not None
    await permit.record_dependency_failure()

    storage = ScriptedMaterialsStorage()
    await _dispatcher(
        sqlalchemy_session_maker,
        storage,
        now=now,
        circuit_breakers=breaker_registry,
    ).dispatch_pending_once()

    persisted = await _load_request(sqlalchemy_session_maker, request.id)
    assert storage.calls == []
    assert persisted.status is IntegrationRequestStatus.RETRY
    assert persisted.attempts == 0
    assert persisted.next_retry_at == (now + timedelta(seconds=15)).replace(tzinfo=None)


@pytest.mark.asyncio
async def test_failed_claim_releases_half_open_probe_reservation(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [datetime(2026, 12, 13, 12, tzinfo=UTC)]
    request = await _add_request(sqlalchemy_session_maker)
    breaker_registry = CircuitBreakerRegistry(
        window_size=1,
        minimum_requests=1,
        error_threshold=0.5,
        open_seconds=15,
        half_open_max_probes=2,
        clock=lambda: now[0],
    )
    breaker = breaker_registry.for_service(MATERIALS_SERVICE)
    permit = (await breaker.try_acquire()).permit
    assert permit is not None
    await permit.record_dependency_failure()
    now[0] += timedelta(seconds=15)

    async def fail_claim(
        repository: IntegrationRequestRepository,
        request_id: UUID,
        *,
        now: datetime,
        lease_until: datetime,
        expected_lease_until: datetime | None = None,
    ) -> IntegrationRequestDTO | None:
        return None

    monkeypatch.setattr(
        IntegrationRequestRepository, "claim_for_processing", fail_claim
    )
    storage = ScriptedMaterialsStorage()
    await _dispatcher(
        sqlalchemy_session_maker,
        storage,
        now=now[0],
        circuit_breakers=breaker_registry,
    ).dispatch_pending_once()

    snapshot = await breaker.snapshot()
    persisted = await _load_request(sqlalchemy_session_maker, request.id)
    assert snapshot.state is CircuitState.HALF_OPEN
    assert snapshot.half_open_in_flight == 0
    assert snapshot.half_open_successes == 0
    assert storage.calls == []
    assert persisted.attempts == 0


@pytest.mark.asyncio
async def test_cancellation_releases_half_open_probe_and_bulkhead_slot(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    now = [datetime(2026, 12, 13, 12, tzinfo=UTC)]
    await _add_request(sqlalchemy_session_maker)
    breaker_registry = CircuitBreakerRegistry(
        window_size=1,
        minimum_requests=1,
        error_threshold=0.5,
        open_seconds=15,
        half_open_max_probes=2,
        clock=lambda: now[0],
    )
    breaker = breaker_registry.for_service(MATERIALS_SERVICE)
    permit = (await breaker.try_acquire()).permit
    assert permit is not None
    await permit.record_dependency_failure()
    now[0] += timedelta(seconds=15)

    storage = ScriptedMaterialsStorage()
    request_started = asyncio.Event()
    hold_request = asyncio.Event()

    async def blocked_import(
        source_url: str,
        course_id: UUID,
        assignment_id: UUID,
        idempotency_key: str,
    ) -> MaterialsImportReceipt:
        request_started.set()
        await hold_request.wait()
        return MaterialsImportReceipt(id="job", status="processing")

    storage.import_materials = blocked_import  # type: ignore[method-assign]
    bulkheads = BulkheadRegistry(limits={MATERIALS_SERVICE: 1}, default_limit=1)
    dispatcher = _dispatcher(
        sqlalchemy_session_maker,
        storage,
        now=now[0],
        circuit_breakers=breaker_registry,
        bulkheads=bulkheads,
    )
    dispatch_task = asyncio.create_task(dispatcher.dispatch_pending_once())
    await request_started.wait()
    dispatch_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await dispatch_task

    snapshot = await breaker.snapshot()
    assert snapshot.state is CircuitState.OPEN
    assert snapshot.half_open_in_flight == 0
    async with bulkheads.acquire(MATERIALS_SERVICE):
        pass


@pytest.mark.asyncio
async def test_each_retry_attempt_updates_circuit_breaker_statistics(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    now = [datetime(2026, 12, 13, 12, tzinfo=UTC)]
    request = await _add_request(sqlalchemy_session_maker)
    breaker_registry = CircuitBreakerRegistry(
        window_size=3,
        minimum_requests=3,
        error_threshold=0.5,
        open_seconds=15,
        half_open_max_probes=2,
        clock=lambda: now[0],
    )
    storage = ScriptedMaterialsStorage()
    storage.outcomes = [RetryableIntegrationRequestError("timeout"), None]
    dispatcher = _dispatcher(
        sqlalchemy_session_maker,
        storage,
        now=now[0],
        circuit_breakers=breaker_registry,
    )

    await dispatcher.dispatch_pending_once()
    after_failure = await breaker_registry.for_service(MATERIALS_SERVICE).snapshot()
    assert after_failure.observations == (False,)

    persisted = await _load_request(sqlalchemy_session_maker, request.id)
    assert persisted.next_retry_at is not None
    now[0] = persisted.next_retry_at.replace(tzinfo=UTC)
    retry_dispatcher = _dispatcher(
        sqlalchemy_session_maker,
        storage,
        now=now[0],
        circuit_breakers=breaker_registry,
    )
    await retry_dispatcher.dispatch_pending_once()

    after_retry = await breaker_registry.for_service(MATERIALS_SERVICE).snapshot()
    assert after_retry.state is CircuitState.CLOSED
    assert after_retry.observations == (False, True)
    assert len(storage.calls) == 2


@pytest.mark.asyncio
async def test_dispatcher_bounds_concurrent_operations_and_stops_cleanly(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    for _ in range(5):
        await _add_request(sqlalchemy_session_maker)

    storage = ScriptedMaterialsStorage()
    active = 0
    peak_active = 0
    release_calls = asyncio.Event()

    def track_call() -> None:
        nonlocal active, peak_active
        active += 1
        peak_active = max(peak_active, active)
        if active == 2:
            release_calls.set()

    async def block_call(
        source_url: str,
        course_id: UUID,
        assignment_id: UUID,
        idempotency_key: str,
    ) -> MaterialsImportReceipt:
        nonlocal active
        storage.calls.append((source_url, course_id, assignment_id, idempotency_key))
        track_call()
        await release_calls.wait()
        active -= 1
        return MaterialsImportReceipt(id="job", status="processing")

    # Replace the scripted method with a bounded concurrent operation.
    storage.import_materials = block_call  # type: ignore[method-assign]
    dispatcher = _dispatcher(
        sqlalchemy_session_maker,
        storage,
        now=datetime.now(UTC),
        max_concurrency=2,
    )

    await dispatcher.dispatch_pending_once()
    assert peak_active == 2
    assert len(storage.calls) == 2

    polling_dispatcher = IntegrationRequestDispatcher(
        cache=NoOpCache(),
        unit_of_work_factory=_uow_factory(sqlalchemy_session_maker),
        handlers={},
        circuit_breakers=CircuitBreakerRegistry(
            window_size=10,
            minimum_requests=10,
            error_threshold=0.5,
            open_seconds=15,
            half_open_max_probes=2,
        ),
        bulkheads=BulkheadRegistry(limits={MATERIALS_SERVICE: 10}, default_limit=10),
        poll_interval=0.01,
        batch_size=1,
        max_attempts=1,
        base_delay=1,
        max_delay=2,
        jitter_ratio=0,
        processing_lease_seconds=30,
        clock=lambda: datetime.now(UTC),
        random_uniform=lambda low, high: 0,
    )
    await polling_dispatcher.start()
    await asyncio.sleep(0.03)
    assert polling_dispatcher.is_running
    await polling_dispatcher.stop()
    assert not polling_dispatcher.is_running


@pytest.mark.asyncio
async def test_bulkhead_limits_external_calls_below_dispatch_batch_size(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    for _ in range(4):
        await _add_request(sqlalchemy_session_maker)

    storage = ScriptedMaterialsStorage()
    active = 0
    peak_active = 0
    first_entered = asyncio.Event()
    release_calls = asyncio.Event()

    async def limited_import(
        source_url: str,
        course_id: UUID,
        assignment_id: UUID,
        idempotency_key: str,
    ) -> MaterialsImportReceipt:
        nonlocal active, peak_active
        active += 1
        peak_active = max(peak_active, active)
        storage.calls.append((source_url, course_id, assignment_id, idempotency_key))
        first_entered.set()
        try:
            await release_calls.wait()
        finally:
            active -= 1
        return MaterialsImportReceipt(id="job", status="processing")

    storage.import_materials = limited_import  # type: ignore[method-assign]
    bulkheads = BulkheadRegistry(limits={MATERIALS_SERVICE: 1}, default_limit=1)
    dispatcher = _dispatcher(
        sqlalchemy_session_maker,
        storage,
        now=datetime.now(UTC),
        max_concurrency=4,
        bulkheads=bulkheads,
    )
    dispatch_task = asyncio.create_task(dispatcher.dispatch_pending_once())
    await first_entered.wait()
    await asyncio.sleep(0.02)
    assert len(storage.calls) == 1
    assert peak_active == 1
    release_calls.set()
    await dispatch_task
    assert len(storage.calls) == 4
    assert peak_active == 1


def test_retry_delay_uses_relative_jitter_and_is_capped() -> None:
    assert (
        calculate_retry_delay(
            1,
            base_delay=2,
            max_delay=10,
            jitter_ratio=0,
            random_uniform=lambda low, high: high,
        )
        == 2
    )
    assert (
        calculate_retry_delay(
            1,
            base_delay=2,
            max_delay=10,
            jitter_ratio=0.2,
            random_uniform=lambda low, high: high,
        )
        == 2.4
    )
    assert (
        calculate_retry_delay(
            1,
            base_delay=2,
            max_delay=10,
            jitter_ratio=0.2,
            random_uniform=lambda low, high: low,
        )
        == 1.6
    )
    assert (
        calculate_retry_delay(
            2,
            base_delay=2,
            max_delay=10,
            jitter_ratio=0.2,
            random_uniform=lambda low, high: high,
        )
        == 4.8
    )
    assert (
        calculate_retry_delay(
            1,
            base_delay=0.1,
            max_delay=10,
            jitter_ratio=1,
            random_uniform=lambda low, high: low,
        )
        == 0
    )
    assert (
        calculate_retry_delay(
            8,
            base_delay=2,
            max_delay=10,
            jitter_ratio=0.2,
            random_uniform=lambda low, high: high,
        )
        == 10
    )

    retry_after = datetime.now(UTC) + timedelta(seconds=60)
    scheduled = calculate_retry_at(
        datetime.now(UTC),
        1,
        base_delay=1,
        max_delay=10,
        jitter_ratio=0.2,
        retry_after_at=retry_after,
        random_uniform=lambda low, high: low,
    )
    assert scheduled >= retry_after


def test_retry_jitter_ratio_setting_is_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    defaults = Settings(
        app=AppSettings(_env_file=None),
        database_url="sqlite+aiosqlite://",
        redis_url="redis://localhost:6379/0",
        jwt_secret=SecretStr("course-service-integration-test-secret"),
        _env_file=None,
    )
    assert defaults.integration_requests.retry_jitter_ratio == 0.2

    monkeypatch.setenv("INTEGRATION_REQUESTS__RETRY_JITTER_RATIO", "0.35")
    environment_settings = Settings(
        app=AppSettings(_env_file=None),
        database_url="sqlite+aiosqlite://",
        redis_url="redis://localhost:6379/0",
        jwt_secret=SecretStr("course-service-integration-test-secret"),
        _env_file=None,
    )
    assert environment_settings.integration_requests.retry_jitter_ratio == 0.35

    for ratio in (0, 1):
        settings = Settings(
            app=AppSettings(_env_file=None),
            database_url="sqlite+aiosqlite://",
            redis_url="redis://localhost:6379/0",
            jwt_secret=SecretStr("course-service-integration-test-secret"),
            integration_requests=IntegrationRequestsSettings(retry_jitter_ratio=ratio),
            _env_file=None,
        )
        assert settings.integration_requests.retry_jitter_ratio == ratio

    for invalid_ratio in (-0.01, 1.01):
        with pytest.raises(ValidationError):
            Settings(
                app=AppSettings(_env_file=None),
                database_url="sqlite+aiosqlite://",
                redis_url="redis://localhost:6379/0",
                jwt_secret=SecretStr("course-service-integration-test-secret"),
                integration_requests=IntegrationRequestsSettings(
                    retry_jitter_ratio=invalid_ratio
                ),
                _env_file=None,
            )
