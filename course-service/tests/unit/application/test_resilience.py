import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr, ValidationError

from course_service.application.services.bulkhead import BulkheadRegistry
from course_service.application.services.circuit_breaker import (
    CircuitBreaker,
    CircuitBreakerRegistry,
    CircuitState,
)
from course_service.core.config import (
    AppSettings,
    IntegrationRequestsSettings,
    Settings,
)

pytestmark = pytest.mark.unit


def _breaker(
    now: list[datetime],
    *,
    window_size: int = 10,
    minimum_requests: int = 10,
    threshold: float = 0.5,
    open_seconds: float = 15,
    probes: int = 2,
) -> CircuitBreaker:
    return CircuitBreaker(
        window_size=window_size,
        minimum_requests=minimum_requests,
        error_threshold=threshold,
        open_seconds=open_seconds,
        half_open_max_probes=probes,
        clock=lambda: now[0],
    )


@pytest.mark.asyncio
async def test_circuit_breaker_opens_at_error_threshold_and_rejects_calls() -> None:
    now = [datetime(2026, 12, 13, tzinfo=UTC)]
    breaker = _breaker(now)
    assert (await breaker.snapshot()).state is CircuitState.CLOSED

    for failed in [True] * 5 + [False] * 5:
        decision = await breaker.try_acquire()
        assert decision.permit is not None
        if failed:
            await decision.permit.record_dependency_failure()
        else:
            await decision.permit.record_success()

    snapshot = await breaker.snapshot()
    assert snapshot.state is CircuitState.OPEN
    assert snapshot.open_until == now[0] + timedelta(seconds=15)
    rejected = await breaker.try_acquire()
    assert not rejected.allowed
    assert rejected.retry_at == snapshot.open_until


@pytest.mark.asyncio
async def test_half_open_limits_probes_and_closes_after_successful_probes() -> None:
    now = [datetime(2026, 12, 13, tzinfo=UTC)]
    breaker = _breaker(now, window_size=2, minimum_requests=2)
    for _ in range(2):
        permit = (await breaker.try_acquire()).permit
        assert permit is not None
        await permit.record_dependency_failure()

    now[0] += timedelta(seconds=15)
    assert (await breaker.snapshot()).state is CircuitState.HALF_OPEN
    first = await breaker.try_acquire()
    second = await breaker.try_acquire()
    denied = await breaker.try_acquire()
    assert first.permit is not None and second.permit is not None
    assert not denied.allowed
    await first.permit.record_success()
    assert (await breaker.snapshot()).state is CircuitState.HALF_OPEN
    await second.permit.record_success()
    snapshot = await breaker.snapshot()
    assert snapshot.state is CircuitState.CLOSED
    assert snapshot.observations == ()


@pytest.mark.asyncio
async def test_half_open_failure_reopens_and_invalidates_other_probe() -> None:
    now = [datetime(2026, 12, 13, tzinfo=UTC)]
    breaker = _breaker(now, window_size=1, minimum_requests=1)
    first = await breaker.try_acquire()
    assert first.permit is not None
    await first.permit.record_dependency_failure()
    now[0] += timedelta(seconds=15)

    probe_a = await breaker.try_acquire()
    probe_b = await breaker.try_acquire()
    assert probe_a.permit is not None and probe_b.permit is not None
    await probe_a.permit.record_dependency_failure()
    await probe_b.permit.record_success()  # stale after breaker reopened
    snapshot = await breaker.snapshot()
    assert snapshot.state is CircuitState.OPEN
    assert snapshot.open_until == now[0] + timedelta(seconds=15)
    assert snapshot.half_open_in_flight == 0


@pytest.mark.asyncio
async def test_successful_http_4xx_is_not_a_breaker_failure() -> None:
    now = [datetime(2026, 12, 13, tzinfo=UTC)]
    breaker = _breaker(now, window_size=10, minimum_requests=10)
    for _ in range(10):
        permit = (await breaker.try_acquire()).permit
        assert permit is not None
        # Dispatcher maps a permanent HTTP 4xx to a healthy dependency response.
        await permit.record_success()
    snapshot = await breaker.snapshot()
    assert snapshot.state is CircuitState.CLOSED
    assert snapshot.observations == (True,) * 10


@pytest.mark.asyncio
async def test_concurrent_breaker_results_are_serialized_and_window_is_bounded() -> (
    None
):
    now = [datetime(2026, 12, 13, tzinfo=UTC)]
    breaker = _breaker(now, window_size=10, minimum_requests=10)
    decisions = await asyncio.gather(*(breaker.try_acquire() for _ in range(20)))
    permits = [decision.permit for decision in decisions if decision.permit is not None]
    await asyncio.gather(
        *(
            permit.record_dependency_failure()
            if index % 2 == 0
            else permit.record_success()
            for index, permit in enumerate(permits)
        )
    )
    snapshot = await breaker.snapshot()
    assert snapshot.state is CircuitState.OPEN

    windowed_breaker = _breaker(now, window_size=10, minimum_requests=10)
    successes = await asyncio.gather(
        *(windowed_breaker.try_acquire() for _ in range(25))
    )
    await asyncio.gather(
        *(
            decision.permit.record_success()
            for decision in successes
            if decision.permit is not None
        )
    )
    bounded_snapshot = await windowed_breaker.snapshot()
    assert bounded_snapshot.state is CircuitState.CLOSED
    assert len(bounded_snapshot.observations) == 10


@pytest.mark.asyncio
async def test_circuit_breakers_are_isolated_by_service() -> None:
    now = datetime(2026, 12, 13, tzinfo=UTC)
    registry = CircuitBreakerRegistry(
        window_size=1,
        minimum_requests=1,
        error_threshold=0.5,
        open_seconds=15,
        half_open_max_probes=2,
        clock=lambda: now,
    )
    materials = registry.for_service("materials_storage")
    permit = (await materials.try_acquire()).permit
    assert permit is not None
    await permit.record_dependency_failure()

    assert (await materials.snapshot()).state is CircuitState.OPEN
    assert (
        await registry.for_service("another_service").snapshot()
    ).state is CircuitState.CLOSED


@pytest.mark.asyncio
async def test_bulkhead_limits_are_independent_and_release_on_error_and_cancel() -> (
    None
):
    bulkheads = BulkheadRegistry(
        limits={"materials_storage": 2, "other": 1}, default_limit=3
    )
    entered = 0
    peak = 0
    release = asyncio.Event()
    reached_limit = asyncio.Event()

    async def limited_call(service: str) -> None:
        nonlocal entered, peak
        async with bulkheads.acquire(service):
            entered += 1
            peak = max(peak, entered)
            if entered == 2:
                reached_limit.set()
            await release.wait()
            entered -= 1

    tasks = [asyncio.create_task(limited_call("materials_storage")) for _ in range(5)]
    await reached_limit.wait()
    async with bulkheads.acquire("other"):
        assert entered == 2
    assert peak == 2
    release.set()
    await asyncio.gather(*tasks)

    with pytest.raises(RuntimeError):
        async with bulkheads.acquire("materials_storage"):
            raise RuntimeError("operation failed")
    async with bulkheads.acquire("materials_storage"):
        pass

    entered_other = asyncio.Event()
    hold_other = asyncio.Event()

    async def cancellable_call() -> None:
        async with bulkheads.acquire("other"):
            entered_other.set()
            await hold_other.wait()

    cancel_task = asyncio.create_task(cancellable_call())
    await entered_other.wait()
    cancel_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancel_task
    async with bulkheads.acquire("other"):
        pass


def test_circuit_breaker_and_bulkhead_settings_have_expected_defaults() -> None:
    settings = Settings(
        app=AppSettings(_env_file=None),
        database_url="sqlite+aiosqlite://",
        redis_url="redis://localhost:6379/0",
        jwt_secret=SecretStr("course-service-unit-test-secret-value"),
        _env_file=None,
    )
    assert settings.integration_requests.circuit_breaker_window_size == 50
    assert settings.integration_requests.circuit_breaker_minimum_requests == 10
    assert settings.integration_requests.circuit_breaker_error_threshold == 0.5
    assert settings.integration_requests.circuit_breaker_open_seconds == 15
    assert settings.integration_requests.circuit_breaker_half_open_max_probes == 2
    assert settings.integration_requests.bulkhead_limits == {"materials_storage": 10}

    with pytest.raises(ValidationError):
        Settings(
            app=AppSettings(_env_file=None),
            database_url="sqlite+aiosqlite://",
            redis_url="redis://localhost:6379/0",
            jwt_secret=SecretStr("course-service-unit-test-secret-value"),
            integration_requests=IntegrationRequestsSettings(
                circuit_breaker_window_size=5
            ),
            _env_file=None,
        )
    with pytest.raises(ValidationError):
        Settings(
            app=AppSettings(_env_file=None),
            database_url="sqlite+aiosqlite://",
            redis_url="redis://localhost:6379/0",
            jwt_secret=SecretStr("course-service-unit-test-secret-value"),
            integration_requests=IntegrationRequestsSettings(
                bulkhead_limits={"materials_storage": 0}
            ),
            _env_file=None,
        )
