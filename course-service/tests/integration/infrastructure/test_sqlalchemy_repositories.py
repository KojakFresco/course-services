from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import AnyUrl
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from course_service.application.errors import (
    AssignmentNotFoundError,
    CourseNotFoundError,
)
from course_service.application.models.pagination import Page
from course_service.application.ports import (
    AssignmentRepositoryPort,
    CourseRepositoryPort,
    IdempotencyRepositoryPort,
    ReviewRepositoryPort,
    SubmissionRepositoryPort,
)
from course_service.domain.entities import (
    Assignment,
    Course,
    CourseStatus,
    Review,
    ReviewStatus,
    ReviewType,
    Submission,
    SubmissionStatus,
)
from course_service.infrastructure.persistence.sqlalchemy.models.base import Base
from course_service.infrastructure.persistence.sqlalchemy.repositories import (
    AssignmentRepository,
    CourseRepository,
    IdempotencyRepository,
    ReviewRepository,
    SubmissionRepository,
)

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_sqlalchemy_repositories_map_domain_and_persist_operations() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            courses = CourseRepository(session)
            assignments = AssignmentRepository(session)
            submissions = SubmissionRepository(session)
            reviews = ReviewRepository(session)
            idempotency = IdempotencyRepository(session)

            assert isinstance(courses, CourseRepositoryPort)
            assert isinstance(assignments, AssignmentRepositoryPort)
            assert isinstance(submissions, SubmissionRepositoryPort)
            assert isinstance(reviews, ReviewRepositoryPort)
            assert isinstance(idempotency, IdempotencyRepositoryPort)

            now = datetime.now(UTC).replace(microsecond=0)
            course = Course(
                id=uuid4(),
                title="Course",
                description="Description",
                teacher_id=uuid4(),
                status=CourseStatus.ACTIVE,
                created_at=now,
                updated_at=now,
            )
            second_course = course.model_copy(
                update={
                    "id": uuid4(),
                    "title": "Second course",
                    "created_at": now + timedelta(seconds=1),
                }
            )
            await courses.create(course)
            await courses.create(second_course)
            course_page = await courses.list(offset=1, limit=1)
            assert isinstance(course_page, Page)
            assert course_page.total == 2
            assert course_page.offset == 1
            assert course_page.limit == 1
            assert course_page.items == [second_course]
            assert await courses.get(course.id) == course
            updated_course = course.model_copy(update={"title": "Updated course"})
            assert await courses.update(updated_course) == updated_course
            assert await courses.get(course.id) == updated_course
            with pytest.raises(CourseNotFoundError):
                await courses.update(course.model_copy(update={"id": uuid4()}))

            assignment = Assignment(
                id=uuid4(),
                course_id=course.id,
                title="Assignment",
                description="Description",
                attempts_limit=2,
                date_start=date(2026, 1, 1),
                date_end=date(2026, 12, 31),
                materials_url=AnyUrl("https://example.com/materials"),
                created_at=now,
                updated_at=now,
            )
            second_assignment = assignment.model_copy(
                update={
                    "id": uuid4(),
                    "created_at": now + timedelta(seconds=1),
                }
            )
            await assignments.create(assignment)
            await assignments.create(second_assignment)
            assignment_page = await assignments.list(offset=1, limit=1)
            assert assignment_page.total == 2
            assert assignment_page.items == [second_assignment]
            assert await assignments.get(assignment.id) == assignment
            updated_assignment = assignment.model_copy(
                update={
                    "title": "Updated assignment",
                    "materials_url": AnyUrl("https://example.com/updated"),
                }
            )
            assert await assignments.update(updated_assignment) == updated_assignment
            assert await assignments.get(assignment.id) == updated_assignment
            with pytest.raises(AssignmentNotFoundError):
                await assignments.update(assignment.model_copy(update={"id": uuid4()}))

            submission = Submission(
                id=uuid4(),
                assignment_id=assignment.id,
                student_id=uuid4(),
                submitted_at=now,
                repository_url=AnyUrl("https://example.com/repository"),
                status=SubmissionStatus.SUBMITTED,
            )
            await submissions.create(submission)

            auto_review = Review(
                id=uuid4(),
                type=ReviewType.AUTO,
                feedback="Automated feedback",
                mark=8,
                status=ReviewStatus.PASSED,
                created_at=now,
                updated_at=now,
            )
            manual_review = Review(
                id=uuid4(),
                type=ReviewType.MANUAL,
                feedback="Manual feedback",
                mark=9,
                status=ReviewStatus.PASSED,
                created_at=now,
                updated_at=now,
            )
            await reviews.create(auto_review, submission.id)
            await reviews.create(manual_review, submission.id)
            assert await reviews.get(auto_review.id) == auto_review
            assert (
                await reviews.get_by_submission_and_type(submission.id, ReviewType.AUTO)
            ) == auto_review
            assert await reviews.get_for_submission(submission.id) == manual_review
            updated_review = manual_review.model_copy(
                update={"feedback": "Updated feedback"}
            )
            assert await reviews.update(updated_review) == updated_review
            assert await reviews.get(manual_review.id) == updated_review

            assert await submissions.get(submission.id) == submission.model_copy(
                update={
                    "review_id": manual_review.id,
                    "auto_review_id": auto_review.id,
                }
            )

            operation_key = ("create_course", "request-key")
            assert await idempotency.get(*operation_key) is None
            await idempotency.save(*operation_key, course.id)
            assert await idempotency.get(*operation_key) == course.id

            assert await reviews.get(uuid4()) is None
            assert await assignments.delete(second_assignment.id)
            await session.flush()
            assert not await assignments.delete(second_assignment.id)
            assert await courses.delete(second_course.id)
            await session.flush()
            assert not await courses.delete(second_course.id)
    finally:
        await engine.dispose()
