from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime
from types import TracebackType
from typing import Protocol, Self, runtime_checkable
from uuid import UUID

from course_service.application.models.integration_requests import (
    IntegrationRequestDTO,
    IntegrationRequestStatus,
)
from course_service.application.models.materials import MaterialsImportReceipt
from course_service.application.models.pagination import Page
from course_service.domain.entities import (
    ArtifactsProcessingStatus,
    Assignment,
    Course,
    MaterialsProcessingStatus,
    Review,
    ReviewType,
    Submission,
)


@runtime_checkable
class CourseRepositoryPort(Protocol):
    async def get(self, course_id: UUID) -> Course | None: ...

    async def list(self, *, offset: int = 0, limit: int = 10) -> Page[Course]: ...

    async def create(self, course: Course) -> Course: ...

    async def update(self, course: Course) -> Course: ...

    async def delete(self, course_id: UUID) -> bool: ...


@runtime_checkable
class AssignmentRepositoryPort(Protocol):
    async def get(self, assignment_id: UUID) -> Assignment | None: ...

    async def list(self, *, offset: int = 0, limit: int = 10) -> Page[Assignment]: ...

    async def create(self, assignment: Assignment) -> Assignment: ...

    async def update(self, assignment: Assignment) -> Assignment: ...

    async def delete(self, assignment_id: UUID) -> bool: ...

    async def record_materials_processing_result(
        self,
        assignment_id: UUID,
        *,
        status: MaterialsProcessingStatus,
        material_storage_url: str | None,
        error: str | None,
    ) -> bool: ...


@runtime_checkable
class SubmissionRepositoryPort(Protocol):
    async def get(self, submission_id: UUID) -> Submission | None: ...

    async def create(self, submission: Submission) -> Submission: ...

    async def list_for_assignment(self, assignment_id: UUID) -> list[Submission]: ...

    async def count_for_assignment_and_student(
        self, assignment_id: UUID, student_id: UUID
    ) -> int: ...

    async def record_artifacts_processing_result(
        self,
        submission_id: UUID,
        *,
        status: ArtifactsProcessingStatus,
        artifacts_url: str | None,
        error: str | None,
    ) -> bool: ...


@runtime_checkable
class ReviewRepositoryPort(Protocol):
    async def get(self, review_id: UUID) -> Review | None: ...

    async def get_for_submission(self, submission_id: UUID) -> Review | None: ...

    async def get_by_submission_and_type(
        self, submission_id: UUID, review_type: ReviewType
    ) -> Review | None: ...

    async def create(self, review: Review, submission_id: UUID) -> Review: ...

    async def update(self, review: Review) -> Review: ...


@runtime_checkable
class IdempotencyRepositoryPort(Protocol):
    async def get(self, operation: str, key: str) -> UUID | None: ...

    async def save(self, operation: str, key: str, entity_id: UUID) -> None: ...


class IdempotencyLockPort(Protocol):
    def lock_for(
        self, operation: str, key: str
    ) -> AbstractAsyncContextManager[None]: ...


class EventPublisherPort(Protocol):
    async def publish(self, topic: str, payload: dict[str, object]) -> None: ...


@runtime_checkable
class MaterialsStoragePort(Protocol):
    async def import_materials(
        self,
        source_url: str,
        course_id: UUID,
        assignment_id: UUID,
        idempotency_key: str,
    ) -> MaterialsImportReceipt: ...


@runtime_checkable
class IntegrationRequestRepositoryPort(Protocol):
    async def add(
        self,
        service: str,
        operation: str,
        payload: dict[str, object],
    ) -> IntegrationRequestDTO: ...

    async def get_pending(
        self, *, now: datetime | None = None, limit: int = 100
    ) -> list[IntegrationRequestDTO]: ...

    async def get_by_id(self, request_id: UUID) -> IntegrationRequestDTO | None: ...

    async def claim_for_processing(
        self,
        request_id: UUID,
        *,
        now: datetime,
        lease_until: datetime,
        expected_lease_until: datetime | None = None,
    ) -> IntegrationRequestDTO | None: ...

    async def mark_accepted(
        self, request_id: UUID, *, lease_until: datetime
    ) -> bool: ...

    async def mark_retry(
        self,
        request_id: UUID,
        *,
        lease_until: datetime,
        next_retry_at: datetime,
        last_error: str,
    ) -> bool: ...

    async def mark_failed(
        self, request_id: UUID, *, lease_until: datetime, last_error: str
    ) -> bool: ...

    async def mark_failed_before_attempt(
        self,
        request_id: UUID,
        *,
        last_error: str,
        now: datetime,
        expected_lease_until: datetime | None = None,
    ) -> bool: ...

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
    ) -> bool: ...


@runtime_checkable
class ProcessedWebhookRepositoryPort(Protocol):
    async def add_if_new(
        self, event_id: UUID, source: str, event_type: str
    ) -> bool: ...


@runtime_checkable
class IntegrationRequestHandlerPort(Protocol):
    def prepare(
        self, request: IntegrationRequestDTO
    ) -> Callable[[], Awaitable[None]]: ...


class OutboxPort(Protocol):
    async def add(self, topic: str, payload: dict[str, object]) -> None: ...

    async def pending(self) -> list[OutboxMessage]: ...

    async def mark_published(self, message_id: int) -> None: ...


@dataclass(frozen=True)
class OutboxMessage:
    id: int
    topic: str
    payload: dict[str, object]
    published: bool = False


class UnitOfWorkPort(Protocol):
    @property
    def courses(self) -> CourseRepositoryPort: ...

    @property
    def assignments(self) -> AssignmentRepositoryPort: ...

    @property
    def submissions(self) -> SubmissionRepositoryPort: ...

    @property
    def reviews(self) -> ReviewRepositoryPort: ...

    @property
    def idempotency(self) -> IdempotencyRepositoryPort: ...

    @property
    def outbox(self) -> OutboxPort: ...

    @property
    def integration_requests(self) -> IntegrationRequestRepositoryPort: ...

    @property
    def processed_webhooks(self) -> ProcessedWebhookRepositoryPort: ...

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None: ...


class CachePort(Protocol):
    async def get(self, key: str) -> str | None: ...

    async def set(
        self,
        key: str,
        value: str,
        ttl: int,
    ) -> None: ...

    async def delete(self, key: str) -> None: ...

    async def delete_pattern(self, pattern: str) -> None: ...


class RateLimiterPort(Protocol):
    async def increment(self, key: str, ttl: int) -> int: ...
