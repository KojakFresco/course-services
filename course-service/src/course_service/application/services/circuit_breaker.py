from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import UUID, uuid4


class CircuitState(StrEnum):
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF-OPEN"


@dataclass(frozen=True)
class CircuitBreakerSnapshot:
    state: CircuitState
    open_until: datetime | None
    observations: tuple[bool, ...]
    half_open_in_flight: int
    half_open_successes: int


@dataclass(frozen=True)
class CircuitBreakerDecision:
    permit: CircuitBreakerPermit | None
    retry_at: datetime | None = None

    @property
    def allowed(self) -> bool:
        return self.permit is not None


class CircuitBreakerPermit:
    def __init__(self, breaker: CircuitBreaker, permit_id: UUID) -> None:
        self._breaker = breaker
        self._permit_id = permit_id

    async def record_success(self) -> None:
        await self._breaker._finish(self._permit_id, result=True)

    async def record_dependency_failure(self) -> None:
        await self._breaker._finish(self._permit_id, result=False)

    async def release(self) -> None:
        await self._breaker._finish(self._permit_id, result=None)


class CircuitBreaker:
    """In-process breaker for one external service."""

    def __init__(
        self,
        *,
        window_size: int,
        minimum_requests: int,
        error_threshold: float,
        open_seconds: float,
        half_open_max_probes: int,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._window_size = window_size
        self._minimum_requests = minimum_requests
        self._error_threshold = error_threshold
        self._open_seconds = open_seconds
        self._half_open_max_probes = half_open_max_probes
        self._clock = clock
        self._lock = asyncio.Lock()
        self._state = CircuitState.CLOSED
        self._open_until: datetime | None = None
        self._observations: deque[bool] = deque(maxlen=window_size)
        self._permits: dict[UUID, CircuitState] = {}
        self._half_open_in_flight = 0
        self._half_open_successes = 0

    async def try_acquire(self) -> CircuitBreakerDecision:
        async with self._lock:
            now = self._clock()
            self._advance_state(now)
            if self._state is CircuitState.OPEN:
                return CircuitBreakerDecision(None, self._open_until)

            if self._state is CircuitState.HALF_OPEN:
                used_probes = self._half_open_in_flight + self._half_open_successes
                if used_probes >= self._half_open_max_probes:
                    return CircuitBreakerDecision(None)
                self._half_open_in_flight += 1

            permit_id = uuid4()
            self._permits[permit_id] = self._state
            return CircuitBreakerDecision(CircuitBreakerPermit(self, permit_id))

    async def snapshot(self) -> CircuitBreakerSnapshot:
        async with self._lock:
            self._advance_state(self._clock())
            return CircuitBreakerSnapshot(
                state=self._state,
                open_until=self._open_until,
                observations=tuple(self._observations),
                half_open_in_flight=self._half_open_in_flight,
                half_open_successes=self._half_open_successes,
            )

    async def _finish(self, permit_id: UUID, *, result: bool | None) -> None:
        async with self._lock:
            permit_state = self._permits.pop(permit_id, None)
            if permit_state is None:
                return

            if permit_state is CircuitState.HALF_OPEN:
                self._half_open_in_flight = max(0, self._half_open_in_flight - 1)
                if self._state is not CircuitState.HALF_OPEN:
                    return
                if result is False:
                    self._open(self._clock())
                    return
                if result is True:
                    self._half_open_successes += 1
                    if self._half_open_successes >= self._half_open_max_probes:
                        self._state = CircuitState.CLOSED
                        self._open_until = None
                        self._observations.clear()
                        self._half_open_successes = 0
                        self._half_open_in_flight = 0
                return

            if result is None or self._state is not CircuitState.CLOSED:
                return
            self._observations.append(result)
            if len(self._observations) >= self._minimum_requests:
                failures = sum(not observation for observation in self._observations)
                if failures / len(self._observations) >= self._error_threshold:
                    self._open(self._clock())

    def _open(self, now: datetime) -> None:
        self._state = CircuitState.OPEN
        self._open_until = now + timedelta(seconds=self._open_seconds)
        self._half_open_in_flight = 0
        self._half_open_successes = 0
        self._observations.clear()
        self._permits.clear()

    def _advance_state(self, now: datetime) -> None:
        if (
            self._state is CircuitState.OPEN
            and self._open_until is not None
            and now >= self._open_until
        ):
            self._state = CircuitState.HALF_OPEN
            self._half_open_in_flight = 0
            self._half_open_successes = 0


class CircuitBreakerRegistry:
    def __init__(
        self,
        *,
        window_size: int,
        minimum_requests: int,
        error_threshold: float,
        open_seconds: float,
        half_open_max_probes: int,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._window_size = window_size
        self._minimum_requests = minimum_requests
        self._error_threshold = error_threshold
        self._open_seconds = open_seconds
        self._half_open_max_probes = half_open_max_probes
        self._clock = clock
        self._breakers: dict[str, CircuitBreaker] = {}

    def for_service(self, service: str) -> CircuitBreaker:
        breaker = self._breakers.get(service)
        if breaker is None:
            breaker = CircuitBreaker(
                window_size=self._window_size,
                minimum_requests=self._minimum_requests,
                error_threshold=self._error_threshold,
                open_seconds=self._open_seconds,
                half_open_max_probes=self._half_open_max_probes,
                clock=self._clock,
            )
            self._breakers[service] = breaker
        return breaker
