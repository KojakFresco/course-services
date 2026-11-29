from datetime import date
from decimal import Decimal
from uuid import UUID

from pydantic import AnyUrl, BaseModel, ConfigDict, Field

from course_service.domain.entities import (
    CourseStatus,
    ReviewStatus,
    ReviewType,
)


class ApplicationInput(BaseModel):
    model_config = ConfigDict(validate_assignment=True)


class CourseCreateData(ApplicationInput):
    title: str
    description: str
    teacher_id: UUID
    status: CourseStatus


class CourseUpdateData(ApplicationInput):
    title: str | None = None
    description: str | None = None
    teacher_id: UUID | None = None
    status: CourseStatus | None = None


class AssignmentCreateData(ApplicationInput):
    title: str
    description: str
    course_id: UUID
    attempts_limit: int
    date_start: date
    date_end: date
    materials_url: AnyUrl | None = None


class AssignmentUpdateData(ApplicationInput):
    title: str | None = None
    description: str | None = None
    attempts_limit: int | None = None
    date_start: date | None = None
    date_end: date | None = None
    materials_url: AnyUrl | None = None


class SubmissionCreateData(ApplicationInput):
    assignment_id: UUID
    student_id: UUID
    repository_url: AnyUrl


class ReviewCreateData(ApplicationInput):
    type: ReviewType
    feedback: str
    mark: Decimal = Field(ge=0, le=10)
    status: ReviewStatus


class ReviewUpdateData(ApplicationInput):
    feedback: str | None = None
    mark: Decimal | None = Field(default=None, ge=0, le=10)
    status: ReviewStatus | None = None
