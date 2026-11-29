from datetime import date
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from pydantic import AnyUrl, AwareDatetime, BaseModel, ConfigDict, Field


class DomainEntity(BaseModel):
    model_config = ConfigDict(validate_assignment=True, from_attributes=True)


class CourseStatus(StrEnum):
    ACTIVE = "ACTIVE"
    CLOSED = "CLOSED"
    DRAFT = "DRAFT"


class SubmissionStatus(StrEnum):
    SUBMITTED = "SUBMITTED"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class ReviewType(StrEnum):
    AUTO = "auto"
    MANUAL = "manual"


class ReviewStatus(StrEnum):
    PASSED = "PASSED"
    FAILED = "FAILED"


class Course(DomainEntity):
    id: UUID
    title: str
    description: str
    teacher_id: UUID
    status: CourseStatus
    created_at: AwareDatetime
    updated_at: AwareDatetime


class Assignment(DomainEntity):
    id: UUID
    course_id: UUID
    title: str
    description: str
    attempts_limit: int
    date_start: date
    date_end: date
    materials_url: AnyUrl | None = None
    created_at: AwareDatetime
    updated_at: AwareDatetime


class Submission(DomainEntity):
    id: UUID
    assignment_id: UUID
    student_id: UUID
    submitted_at: AwareDatetime
    repository_url: AnyUrl
    status: SubmissionStatus
    artifacts_url: AnyUrl | None = None
    review_id: UUID | None = None
    auto_review_id: UUID | None = None


class Review(DomainEntity):
    id: UUID
    type: ReviewType
    feedback: str
    mark: Decimal = Field(ge=0, le=10)
    status: ReviewStatus
    created_at: AwareDatetime
    updated_at: AwareDatetime
