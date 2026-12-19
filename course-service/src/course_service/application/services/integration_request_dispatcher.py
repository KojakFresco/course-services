import asyncio
import logging
import math
import random
from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, timedelta
from uuid import UUID

from course_service.application.errors import (
    PermanentIntegrationRequestError,
    RetryableIntegrationRequestError,
)
from course_service.application.models.integration_requests import IntegrationRequestDTO
from course_service.application.ports import (
    CachePort,
    IntegrationRequestHandlerPort,
    UnitOfWorkPort,
)
from course_service.application.services.bulkhead import BulkheadRegistry
from course_service.application.services.circuit_breaker import CircuitBreakerRegistry
from course_service.domain import MaterialsProcessingStatus

logger = logging.getLogger(__name__)


def calculate_retry_delay(
    attempts: int,
    *,
    base_delay: float,
    max_delay: float,
    jitter_ratio: float,
    random_uniform: Callable[[float, float], float] = random.uniform,
) -> float:
    if attempts < 1:
        raise ValueError("attempts must be at least one")
    try:
        exponential_delay = math.ldexp(base_delay, attempts - 1)
    except OverflowError:
        exponential_delay = math.inf

    jitter_factor = 1 + random_uniform(-jitter_ratio, jitter_ratio)
    if math.isinf(exponential_delay):
        return 0.0 if jitter_factor == 0 else max_delay
    return min(max_delay, max(0.0, exponential_delay * jitter_factor))


def calculate_retry_at(
    now: datetime,
    attempts: int,
    *,
    base_delay: float,
    max_delay: float,
    jitter_ratio: float,
    retry_after_at: datetime | None = None,
    random_uniform: Callable[[float, float], float] = random.uniform,
) -> datetime:
    retry_at = now + timedelta(
        seconds=calculate_retry_delay(
            attempts,
            base_delay=base_delay,
            max_delay=max_delay,
            jitter_ratio=jitter_ratio,
            random_uniform=random_uniform,
        )
    )
    if retry_after_at is not None:
        if retry_after_at.tzinfo is None:
            retry_after_at = retry_after_at.replace(tzinfo=UTC)
        retry_at = max(retry_at, retry_after_at.astimezone(UTC))
    return retry_at


class IntegrationRequestDispatcher:
    def __init__(
        self,
        *,
        cache: CachePort,
        unit_of_work_factory: Callable[[], AbstractAsyncContextManager[UnitOfWorkPort]],
        handlers: Mapping[tuple[str, str], IntegrationRequestHandlerPort],
        circuit_breakers: CircuitBreakerRegistry,
        bulkheads: BulkheadRegistry,
        poll_interval: float,
        batch_size: int,
        max_attempts: int,
        base_delay: float,
        max_delay: float,
        jitter_ratio: float,
        processing_lease_seconds: float,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        random_uniform: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self._cache = cache
        self._unit_of_work_factory = unit_of_work_factory
        self._handlers = dict(handlers)
        self._circuit_breakers = circuit_breakers
        self._bulkheads = bulkheads
        self._poll_interval = poll_interval
        self._batch_size = batch_size
        self._max_attempts = max_attempts
        self._base_delay = base_delay
        self._max_delay = max_delay
        self._jitter_ratio = jitter_ratio
        self._processing_lease_seconds = processing_lease_seconds
        self._clock = clock
        self._random_uniform = random_uniform
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(
            self.run(), name="integration-request-dispatcher"
        )

    async def stop(self) -> None:
        task = self._task
        if task is None:
            return
        self._stop_event.set()
        await task
        self._task = None

    async def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                found = await self.dispatch_pending_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Integration Request polling failed")
                found = 0

            if not found and not self._stop_event.is_set():
                try:
                    await asyncio.wait_for(
                        self._stop_event.wait(), timeout=self._poll_interval
                    )
                except TimeoutError:
                    pass

    async def dispatch_pending_once(self) -> int:
        async with self._unit_of_work_factory() as uow:
            requests = await uow.integration_requests.get_pending(
                now=self._clock(), limit=self._batch_size
            )

        if not requests:
            return 0

        await asyncio.gather(*(self._dispatch_one(request) for request in requests))
        return len(requests)

    async def _dispatch_one(self, request: IntegrationRequestDTO) -> None:
        handler = self._handlers.get((request.service, request.operation))
        if handler is None:
            await self._fail_before_attempt(
                request,
                "No handler is registered for this integration request",
            )
            return

        try:
            operation = handler.prepare(request)
        except PermanentIntegrationRequestError as error:
            await self._fail_before_attempt(request, str(error))
            return
        except Exception as error:  # noqa: BLE001
            logger.error(
                "Integration request %s failed local validation: %s",
                request.id,
                type(error).__name__,
            )
            await self._fail_before_attempt(
                request, "Integration request failed local validation"
            )
            return

        if request.attempts >= self._max_attempts:
            await self._fail_before_attempt(
                request, "Integration request exhausted its attempt limit"
            )
            return

        breaker = self._circuit_breakers.for_service(request.service)
        deferred_until: datetime | None = None
        claimed_request: IntegrationRequestDTO | None = None
        claimed_lease: datetime | None = None
        outcome: str | None = None
        last_error: str | None = None
        retry_after_at: datetime | None = None

        async with self._bulkheads.acquire(request.service):
            decision = await breaker.try_acquire()
            if not decision.allowed:
                now = self._clock()
                deferred_until = decision.retry_at or (
                    now + timedelta(seconds=self._poll_interval)
                )
            else:
                permit = decision.permit
                assert permit is not None
                try:
                    now = self._clock()
                    lease_until = now + timedelta(
                        seconds=self._processing_lease_seconds
                    )
                    async with self._unit_of_work_factory() as uow:
                        claimed_request = (
                            await uow.integration_requests.claim_for_processing(
                                request.id,
                                now=now,
                                lease_until=lease_until,
                                expected_lease_until=request.processing_lease_until,
                            )
                        )

                    if claimed_request is None:
                        await permit.release()
                        return

                    claimed_lease = claimed_request.processing_lease_until
                    if claimed_lease is None:
                        logger.error(
                            "Claimed integration request %s has no lease", request.id
                        )
                        await permit.release()
                        return

                    try:
                        await operation()
                    except asyncio.CancelledError:
                        await permit.record_dependency_failure()
                        raise
                    except RetryableIntegrationRequestError as error:
                        await permit.record_dependency_failure()
                        outcome = "retryable"
                        last_error = str(error)
                        retry_after_at = error.retry_after_at
                    except PermanentIntegrationRequestError as error:
                        if error.status_code is None:
                            await permit.release()
                        else:
                            await permit.record_success()
                        outcome = "permanent"
                        last_error = str(error)
                    except Exception as error:  # noqa: BLE001
                        await permit.release()
                        logger.error(
                            "Integration request %s handler failed: %s",
                            request.id,
                            type(error).__name__,
                        )
                        outcome = "retryable"
                        last_error = f"Unexpected handler error: {type(error).__name__}"
                    else:
                        await permit.record_success()
                        outcome = "accepted"
                except BaseException:
                    await permit.release()
                    raise

        if deferred_until is not None:
            async with self._unit_of_work_factory() as uow:
                await uow.integration_requests.defer_until(
                    request.id,
                    expected_attempts=request.attempts,
                    expected_status=request.status,
                    now=self._clock(),
                    retry_at=deferred_until,
                    last_error="Circuit breaker is open or has no probe slot",
                    expected_lease_until=request.processing_lease_until,
                )
            return

        if claimed_request is None or claimed_lease is None:
            return
        if outcome == "accepted":
            async with self._unit_of_work_factory() as uow:
                accepted = await uow.integration_requests.mark_accepted(
                    request.id, lease_until=claimed_lease
                )
                if accepted:
                    await self._set_materials_status(
                        uow,
                        claimed_request,
                        MaterialsProcessingStatus.PROCESSING,
                        error=None,
                    )
        elif outcome == "permanent":
            await self._mark_failed(claimed_request, claimed_lease, last_error or "")
        elif outcome == "retryable":
            await self._retry_or_fail(
                claimed_request,
                claimed_lease,
                last_error or "Integration request failed",
                retry_after_at,
            )

    async def _retry_or_fail(
        self,
        request: IntegrationRequestDTO,
        lease_until: datetime,
        last_error: str,
        retry_after_at: datetime | None,
    ) -> None:
        if request.attempts >= self._max_attempts:
            await self._mark_failed(request, lease_until, last_error)
            return

        now = self._clock()
        next_retry_at = calculate_retry_at(
            now,
            request.attempts,
            base_delay=self._base_delay,
            max_delay=self._max_delay,
            jitter_ratio=self._jitter_ratio,
            retry_after_at=retry_after_at,
            random_uniform=self._random_uniform,
        )
        async with self._unit_of_work_factory() as uow:
            await uow.integration_requests.mark_retry(
                request.id,
                lease_until=lease_until,
                next_retry_at=next_retry_at,
                last_error=last_error,
            )

    async def _mark_failed(
        self,
        request: IntegrationRequestDTO,
        lease_until: datetime,
        last_error: str,
    ) -> None:
        async with self._unit_of_work_factory() as uow:
            failed = await uow.integration_requests.mark_failed(
                request.id,
                lease_until=lease_until,
                last_error=last_error,
            )
            if failed:
                await self._set_materials_status(
                    uow,
                    request,
                    MaterialsProcessingStatus.FAILED,
                    error=last_error,
                )

    async def _fail_before_attempt(
        self,
        request: IntegrationRequestDTO,
        last_error: str,
    ) -> None:
        async with self._unit_of_work_factory() as uow:
            failed = await uow.integration_requests.mark_failed_before_attempt(
                request.id,
                last_error=last_error,
                now=self._clock(),
                expected_lease_until=request.processing_lease_until,
            )
            if failed:
                await self._set_materials_status(
                    uow,
                    request,
                    MaterialsProcessingStatus.FAILED,
                    error=last_error,
                )

    async def _set_materials_status(
        self,
        uow: UnitOfWorkPort,
        request: IntegrationRequestDTO,
        status: MaterialsProcessingStatus,
        *,
        error: str | None,
    ) -> None:
        if (
            request.service != "materials_storage"
            or request.operation != "import_materials"
        ):
            return

        raw_assignment_id = request.payload.get("assignment_id")
        if not isinstance(raw_assignment_id, str):
            return

        try:
            assignment_id = UUID(raw_assignment_id)
        except ValueError:
            return

        await uow.assignments.record_materials_processing_result(
            assignment_id,
            status=status,
            material_storage_url=None,
            error=error,
        )

        await self._cache.delete(f"assignments:item:{assignment_id}")
        await self._cache.delete_pattern("assignments:list:*")
