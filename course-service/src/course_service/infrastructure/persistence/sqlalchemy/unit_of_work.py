import logging
from types import TracebackType
from typing import Self

from sqlalchemy.ext.asyncio import AsyncSession, AsyncSessionTransaction

from course_service.application.ports import (
    AssignmentRepositoryPort,
    CourseRepositoryPort,
    IdempotencyRepositoryPort,
    IntegrationRequestRepositoryPort,
    OutboxPort,
    ProcessedWebhookRepositoryPort,
    ReviewRepositoryPort,
    SubmissionRepositoryPort,
    UnitOfWorkPort,
)
from course_service.infrastructure.persistence.sqlalchemy.repositories import (
    AssignmentRepository,
    CourseRepository,
    IdempotencyRepository,
    IntegrationRequestRepository,
    ProcessedWebhookRepository,
    ReviewRepository,
    SubmissionRepository,
)
from course_service.infrastructure.persistence.sqlalchemy.repositories.outbox import (
    OutboxRepository,
)

logger = logging.getLogger(__name__)


class UnitOfWork(UnitOfWorkPort):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._courses = CourseRepository(session)
        self._assignments = AssignmentRepository(session)
        self._submissions = SubmissionRepository(session)
        self._reviews = ReviewRepository(session)
        self._idempotency = IdempotencyRepository(session)
        self._outbox = OutboxRepository(session)
        self._integration_requests = IntegrationRequestRepository(session)
        self._processed_webhooks = ProcessedWebhookRepository(session)
        self._transaction: AsyncSessionTransaction | None = None
        self._started = False

    @property
    def courses(self) -> CourseRepositoryPort:
        return self._courses

    @property
    def assignments(self) -> AssignmentRepositoryPort:
        return self._assignments

    @property
    def submissions(self) -> SubmissionRepositoryPort:
        return self._submissions

    @property
    def reviews(self) -> ReviewRepositoryPort:
        return self._reviews

    @property
    def idempotency(self) -> IdempotencyRepositoryPort:
        return self._idempotency

    @property
    def outbox(self) -> OutboxPort:
        return self._outbox

    @property
    def integration_requests(self) -> IntegrationRequestRepositoryPort:
        return self._integration_requests

    @property
    def processed_webhooks(self) -> ProcessedWebhookRepositoryPort:
        return self._processed_webhooks

    async def __aenter__(self) -> Self:
        if self._started:
            raise RuntimeError("UnitOfWork is already started")
        self._started = True

        try:
            self._transaction = await self._session.begin()
        except BaseException:
            self._started = False
            self._transaction = None
            raise

        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        transaction = self._transaction
        if transaction is None:
            raise RuntimeError("UnitOfWork transaction was not started")

        try:
            if exc_type is not None:
                try:
                    await transaction.rollback()
                except BaseException as rollback_error:
                    logger.exception("Rollback failed while handling %r", exc_val)
                    if exc_val is not None:
                        exc_val.add_note(
                            f"UnitOfWork rollback also failed: {rollback_error!r}"
                        )
            else:
                try:
                    await transaction.commit()
                except BaseException as commit_error:
                    try:
                        if transaction.is_active:
                            await transaction.rollback()
                    except BaseException as rollback_error:
                        logger.exception("Rollback failed after commit failure")
                        commit_error.add_note(
                            f"UnitOfWork rollback also failed: {rollback_error!r}"
                        )
                    raise
        finally:
            self._transaction = None
            self._started = False
