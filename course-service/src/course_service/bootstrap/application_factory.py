from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from course_service.application.ports import UnitOfWorkPort
from course_service.application.services import CourseService
from course_service.application.services.assignments import AssignmentService
from course_service.application.services.bulkhead import BulkheadRegistry
from course_service.application.services.circuit_breaker import CircuitBreakerRegistry
from course_service.application.services.idempotency import IdempotencyService
from course_service.application.services.integration_request_dispatcher import (
    IntegrationRequestDispatcher,
)
from course_service.application.services.integration_request_handlers import (
    MaterialsStorageImportHandler,
)
from course_service.application.services.outbox_dispatcher import OutboxDispatcher
from course_service.application.services.reviews import ReviewService
from course_service.application.services.submissions import SubmissionService
from course_service.application.services.webhook_events import WebhookEventService
from course_service.core.config import Settings
from course_service.infrastructure.cache.redis_cache import (
    RedisCacheAdapter,
)
from course_service.infrastructure.http.materials_storage import (
    MaterialsStorageHttpClient,
)
from course_service.infrastructure.http.redis_rate_limiter import RedisRateLimiter
from course_service.infrastructure.messaging.mock_kafka import MockKafkaPublisher
from course_service.infrastructure.persistence.locks import KeyedLockRegistry
from course_service.infrastructure.persistence.sqlalchemy.database import Database
from course_service.infrastructure.persistence.sqlalchemy.unit_of_work import (
    UnitOfWork,
)


@dataclass
class RequestServices:
    course: CourseService
    assignment: AssignmentService
    submission: SubmissionService
    review: ReviewService
    webhook_events: WebhookEventService


class ApplicationFactory:
    def __init__(self, *, settings: Settings) -> None:
        self.settings = settings
        self.database = Database(settings.database_url)

        self.redis = Redis.from_url(
            settings.redis_url,
            decode_responses=True,
        )
        self.cache = RedisCacheAdapter(self.redis)

        self.rate_limiter = RedisRateLimiter(self.redis)

        self.materials_storage = MaterialsStorageHttpClient(
            base_url=settings.materials_storage.base_url,
            bearer_token=settings.materials_storage.bearer_token,
            connect_timeout=settings.materials_storage.connect_timeout,
            sock_read_timeout=settings.materials_storage.sock_read_timeout,
            total_timeout=settings.materials_storage.total_timeout,
            connection_limit=settings.materials_storage.connection_limit,
            connection_limit_per_host=(
                settings.materials_storage.connection_limit_per_host
            ),
        )
        materials_storage_handler = MaterialsStorageImportHandler(
            self.materials_storage,
            configured=bool(settings.materials_storage.bearer_token.get_secret_value()),
        )

        self.integration_circuit_breakers = CircuitBreakerRegistry(
            window_size=settings.integration_requests.circuit_breaker_window_size,
            minimum_requests=(
                settings.integration_requests.circuit_breaker_minimum_requests
            ),
            error_threshold=(
                settings.integration_requests.circuit_breaker_error_threshold
            ),
            open_seconds=settings.integration_requests.circuit_breaker_open_seconds,
            half_open_max_probes=(
                settings.integration_requests.circuit_breaker_half_open_max_probes
            ),
        )
        self.integration_bulkheads = BulkheadRegistry(
            limits=settings.integration_requests.bulkhead_limits,
            default_limit=settings.integration_requests.bulkhead_default_limit,
        )
        self.integration_request_dispatcher = IntegrationRequestDispatcher(
            cache=self.cache,
            unit_of_work_factory=self.unit_of_work,
            handlers={
                ("materials_storage", "import_materials"): materials_storage_handler
            },
            circuit_breakers=self.integration_circuit_breakers,
            bulkheads=self.integration_bulkheads,
            poll_interval=settings.integration_requests.poll_interval_seconds,
            batch_size=settings.integration_requests.max_concurrency,
            max_attempts=settings.integration_requests.max_attempts,
            base_delay=settings.integration_requests.retry_base_delay_seconds,
            max_delay=settings.integration_requests.retry_max_delay_seconds,
            jitter_ratio=settings.integration_requests.retry_jitter_ratio,
            processing_lease_seconds=(
                settings.integration_requests.processing_lease_seconds
            ),
        )

        self._idempotency_locks = KeyedLockRegistry()
        self._publisher = MockKafkaPublisher()
        self.outbox_dispatcher = OutboxDispatcher(
            self.unit_of_work,
            self._publisher,
        )

    async def start(self) -> None:
        await self.materials_storage.start()
        await self.integration_request_dispatcher.start()

    async def close(self) -> None:
        try:
            await self.integration_request_dispatcher.stop()
        finally:
            await self.materials_storage.close()
            await self.redis.aclose()

    @asynccontextmanager
    async def unit_of_work(self) -> AsyncIterator[UnitOfWorkPort]:
        async with (
            self.database.session_maker() as session,
            UnitOfWork(session) as unit_of_work,
        ):
            yield unit_of_work

    def build_request_services(self, session: AsyncSession) -> RequestServices:
        uow = UnitOfWork(session)
        idempotency = IdempotencyService(self._idempotency_locks)
        return RequestServices(
            course=CourseService(uow, idempotency, self.cache),
            assignment=AssignmentService(uow, idempotency, self.cache),
            submission=SubmissionService(uow, idempotency),
            review=ReviewService(uow, idempotency),
            webhook_events=WebhookEventService(uow),
        )
