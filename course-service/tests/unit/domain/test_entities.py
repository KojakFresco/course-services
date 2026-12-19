from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError

from course_service.domain.entities import (
    Assignment,
    Course,
    CourseStatus,
    Review,
    ReviewStatus,
    ReviewType,
)

pytestmark = pytest.mark.unit


def test_domain_entities_validate_values_and_assignment_updates() -> None:
    now = datetime.now(UTC)
    course = Course(
        id=uuid4(),
        title="Course",
        description="Description",
        teacher_id=uuid4(),
        status=CourseStatus.ACTIVE,
        created_at=now,
        updated_at=now,
    )
    assignment = Assignment(
        id=uuid4(),
        course_id=course.id,
        title="Assignment",
        description="Description",
        attempts_limit=2,
        date_start=date(2026, 1, 1),
        date_end=date(2026, 12, 31),
        materials_url="https://example.test/materials.zip",
        created_at=now,
        updated_at=now,
    )
    review = Review(
        id=uuid4(),
        type=ReviewType.MANUAL,
        feedback="Good work",
        mark=9.5,
        status=ReviewStatus.PASSED,
        created_at=now,
        updated_at=now,
    )

    assert str(assignment.materials_url) == "https://example.test/materials.zip"
    assert review.mark == 9.5

    with pytest.raises(ValidationError):
        review.mark = Decimal(11)
    with pytest.raises(ValidationError):
        Assignment.model_validate(
            {
                **assignment.model_dump(),
                "materials_url": "not-a-url",
            }
        )


@pytest.mark.parametrize("mark", [Decimal("-0.1"), Decimal("10.1")])
def test_review_rejects_marks_outside_the_domain_range(mark: Decimal) -> None:
    now = datetime.now(UTC)
    with pytest.raises(ValidationError):
        Review(
            id=uuid4(),
            type=ReviewType.AUTO,
            feedback="Invalid mark",
            mark=mark,
            status=ReviewStatus.FAILED,
            created_at=now,
            updated_at=now,
        )
