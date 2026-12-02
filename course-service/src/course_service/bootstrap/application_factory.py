from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from course_service.application.services import CourseService
from course_service.application.services.assignments import AssignmentService
from course_service.application.services.idempotency import IdempotencyService
from course_service.application.services.reviews import ReviewService
from course_service.application.services.submissions import SubmissionService
from course_service.infrastructure.messaging.dispatcher import OutboxDispatcher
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


class ApplicationFactory:
    def __init__(self, *, database_url: str) -> None:
        self.database = Database(database_url)
        self._idempotency_locks = KeyedLockRegistry()
        self._publisher = MockKafkaPublisher()
        self.outbox_dispatcher = OutboxDispatcher(
            self.database.session_maker,
            self._publisher,
        )

    def build_request_services(self, session: AsyncSession) -> RequestServices:
        uow = UnitOfWork(session)
        idempotency = IdempotencyService(self._idempotency_locks)
        return RequestServices(
            course=CourseService(uow, idempotency),
            assignment=AssignmentService(uow, idempotency),
            submission=SubmissionService(uow, idempotency),
            review=ReviewService(uow, idempotency),
        )
