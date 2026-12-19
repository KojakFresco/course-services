from datetime import UTC, datetime
from types import TracebackType
from typing import Self
from uuid import UUID, uuid4

import pytest

from course_service.application.models.commands import SubmissionCreateData
from course_service.application.models.integration_requests import (
    IntegrationRequestDTO,
    IntegrationRequestStatus,
)
from course_service.application.models.pagination import Page
from course_service.application.ports import (
    IntegrationRequestRepositoryPort,
    OutboxMessage,
)
from course_service.application.services.idempotency import IdempotencyService
from course_service.application.services.submissions import SubmissionService
from course_service.domain.entities import (
    ArtifactsProcessingStatus,
    Assignment,
    Course,
    MaterialsProcessingStatus,
    Review,
    ReviewType,
    Submission,
    SubmissionStatus,
)
from course_service.infrastructure.persistence.locks import KeyedLockRegistry

pytestmark = pytest.mark.unit

STUDENT_ID = UUID("77777777-7777-7777-7777-777777777777")


class FakeAssignments:
    def __init__(self, assignment: Assignment) -> None:
        self.assignment = assignment

    async def get(self, assignment_id: UUID) -> Assignment | None:
        return self.assignment if assignment_id == self.assignment.id else None

    async def record_materials_processing_result(
        self,
        assignment_id: UUID,
        *,
        status: MaterialsProcessingStatus,
        material_storage_url: str | None,
        error: str | None,
    ) -> bool:
        return assignment_id == self.assignment.id

    async def list(self, *, offset: int = 0, limit: int = 10) -> Page[Assignment]:
        return Page(items=[self.assignment], total=1, offset=offset, limit=limit)

    async def create(self, assignment: Assignment) -> Assignment:
        return assignment

    async def update(self, assignment: Assignment) -> Assignment:
        return assignment

    async def delete(self, assignment_id: UUID) -> bool:
        return assignment_id == self.assignment.id


class FakeSubmissions:
    def __init__(self) -> None:
        self.items: list[Submission] = []

    async def get(self, submission_id: UUID) -> Submission | None:
        return next((item for item in self.items if item.id == submission_id), None)

    async def create(self, submission: Submission) -> Submission:
        self.items.append(submission)
        return submission

    async def list_for_assignment(self, assignment_id: UUID) -> list[Submission]:
        return [item for item in self.items if item.assignment_id == assignment_id]

    async def count_for_assignment_and_student(
        self, assignment_id: UUID, student_id: UUID
    ) -> int:
        return sum(
            item.assignment_id == assignment_id and item.student_id == student_id
            for item in self.items
        )

    async def record_artifacts_processing_result(
        self,
        submission_id: UUID,
        *,
        status: ArtifactsProcessingStatus,
        artifacts_url: str | None,
        error: str | None,
    ) -> bool:
        return any(item.id == submission_id for item in self.items)


class FakeCourses:
    async def get(self, course_id: UUID) -> Course | None:
        return None

    async def list(self, *, offset: int = 0, limit: int = 10) -> Page[Course]:
        return Page(items=[], total=0, offset=offset, limit=limit)

    async def create(self, course: Course) -> Course:
        return course

    async def update(self, course: Course) -> Course:
        return course

    async def delete(self, course_id: UUID) -> bool:
        return False


class FakeReviews:
    async def get(self, review_id: UUID) -> Review | None:
        return None

    async def get_for_submission(self, submission_id: UUID) -> Review | None:
        return None

    async def get_by_submission_and_type(
        self, submission_id: UUID, review_type: ReviewType
    ) -> Review | None:
        return None

    async def create(self, review: Review, submission_id: UUID) -> Review:
        return review

    async def update(self, review: Review) -> Review:
        return review


class FakeIdempotencyRepository:
    def __init__(self) -> None:
        self.entries: dict[tuple[str, str], UUID] = {}

    async def get(self, operation: str, key: str) -> UUID | None:
        return self.entries.get((operation, key))

    async def save(self, operation: str, key: str, entity_id: UUID) -> None:
        self.entries[(operation, key)] = entity_id


class FakeOutbox:
    def __init__(self) -> None:
        self.messages: list[OutboxMessage] = []

    async def add(self, topic: str, payload: dict[str, object]) -> None:
        self.messages.append(
            OutboxMessage(
                id=len(self.messages) + 1,
                topic=topic,
                payload=payload,
            )
        )

    async def pending(self) -> list[OutboxMessage]:
        return self.messages

    async def mark_published(self, message_id: int) -> None:
        return None


class FakeIntegrationRequests:
    async def add(
        self, service: str, operation: str, payload: dict[str, object]
    ) -> IntegrationRequestDTO:
        raise NotImplementedError

    async def get_pending(
        self, *, now: datetime | None = None, limit: int = 100
    ) -> list[IntegrationRequestDTO]:
        raise NotImplementedError

    async def get_by_id(self, request_id: UUID) -> IntegrationRequestDTO | None:
        raise NotImplementedError

    async def claim_for_processing(
        self,
        request_id: UUID,
        *,
        now: datetime,
        lease_until: datetime,
        expected_lease_until: datetime | None = None,
    ) -> IntegrationRequestDTO | None:
        raise NotImplementedError

    async def mark_accepted(self, request_id: UUID, *, lease_until: datetime) -> bool:
        raise NotImplementedError

    async def mark_retry(
        self,
        request_id: UUID,
        *,
        lease_until: datetime,
        next_retry_at: datetime,
        last_error: str,
    ) -> bool:
        raise NotImplementedError

    async def mark_failed(
        self, request_id: UUID, *, lease_until: datetime, last_error: str
    ) -> bool:
        raise NotImplementedError

    async def mark_failed_before_attempt(
        self,
        request_id: UUID,
        *,
        last_error: str,
        now: datetime,
        expected_lease_until: datetime | None = None,
    ) -> bool:
        raise NotImplementedError

    async def defer_until(
        self,
        request_id: UUID,
        *,
        expected_attempts: int,
        expected_status: IntegrationRequestStatus,
        now: datetime,
        retry_at: datetime,
        last_error: str,
        expected_lease_until: datetime | None = None,
    ) -> bool:
        raise NotImplementedError


class FakeProcessedWebhooks:
    async def add_if_new(self, event_id: UUID, source: str, event_type: str) -> bool:
        raise NotImplementedError


class FakeUnitOfWork:
    def __init__(self, assignment: Assignment) -> None:
        self.courses = FakeCourses()
        self.assignments = FakeAssignments(assignment)
        self.submissions = FakeSubmissions()
        self.reviews = FakeReviews()
        self.idempotency = FakeIdempotencyRepository()
        self.outbox = FakeOutbox()
        self.integration_requests: IntegrationRequestRepositoryPort = (
            FakeIntegrationRequests()
        )
        self.processed_webhooks = FakeProcessedWebhooks()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        return None


@pytest.mark.asyncio
async def test_submission_service_uses_application_ports_and_domain_entities() -> None:
    assignment_id = uuid4()
    assignment = Assignment.model_validate(
        {
            "id": assignment_id,
            "course_id": uuid4(),
            "title": "Assignment",
            "description": "Assignment description",
            "attempts_limit": 3,
            "date_start": "2026-10-01",
            "date_end": "2026-10-20",
            "created_at": datetime.now(UTC),
            "updated_at": datetime.now(UTC),
        }
    )
    uow = FakeUnitOfWork(assignment)
    service = SubmissionService(uow, IdempotencyService(KeyedLockRegistry()))
    idempotency_key = uuid4()

    result = await service.create(
        SubmissionCreateData(
            assignment_id=assignment_id,
            student_id=STUDENT_ID,
            repository_url="https://github.com/student/solution",
        ),
        idempotency_key,
    )

    assert result in uow.submissions.items
    assert (
        uow.idempotency.entries[("create_submission", str(idempotency_key))]
        == result.id
    )
    assert [message.topic for message in uow.outbox.messages] == [
        "checks.command",
        "similarity.command",
    ]
    assert all(isinstance(item, Submission) for item in uow.submissions.items)
    assert all(
        item.status is SubmissionStatus.SUBMITTED for item in uow.submissions.items
    )
    assert all(
        item.artifacts_processing_status is ArtifactsProcessingStatus.PENDING
        for item in uow.submissions.items
    )
