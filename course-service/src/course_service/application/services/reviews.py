from datetime import UTC, datetime
from uuid import UUID, uuid4

from course_service.application.errors import (
    AutomaticReviewReadOnlyError,
    ReviewAlreadyExistsError,
    ReviewNotFoundError,
    SubmissionNotFoundError,
)
from course_service.application.models.commands import (
    ReviewCreateData,
    ReviewUpdateData,
)
from course_service.application.ports import (
    IdempotencyPort,
    ReviewRepositoryPort,
    SubmissionRepositoryPort,
    UnitOfWorkPort,
)
from course_service.domain.entities import Review, ReviewType


class ReviewService:
    def __init__(
        self,
        repository: ReviewRepositoryPort,
        submissions: SubmissionRepositoryPort,
        idempotency: IdempotencyPort,
        unit_of_work: UnitOfWorkPort,
    ) -> None:
        self._repository = repository
        self._submissions = submissions
        self._idempotency = idempotency
        self._unit_of_work = unit_of_work

    async def create(
        self, submission_id: UUID, body: ReviewCreateData, key: UUID
    ) -> Review:
        submission = await self._submissions.get(submission_id)
        if submission is None:
            raise SubmissionNotFoundError

        async def create_review() -> Review:
            async with self._unit_of_work:
                existing = await self._repository.get_by_submission_and_type(
                    submission_id, body.type
                )
                if existing is not None:
                    raise ReviewAlreadyExistsError
                now = datetime.now(UTC)
                review = await self._repository.create(
                    Review(
                        id=uuid4(),
                        created_at=now,
                        updated_at=now,
                        **body.model_dump(),
                    )
                )
                linked_submission = await self._submissions.attach_review(
                    submission_id,
                    review,
                )
                if linked_submission is None:
                    raise RuntimeError("Submission disappeared while creating review")
            return review

        return await self._idempotency.execute(
            operation="create_review",
            key=str(key),
            find_result=self._repository.get,
            create=create_review,
            get_id=lambda review: review.id,
        )

    async def get_for_submission(self, submission_id: UUID) -> Review:
        if await self._submissions.get(submission_id) is None:
            raise SubmissionNotFoundError
        review = await self._repository.get_for_submission(submission_id)
        if review is None:
            raise ReviewNotFoundError
        return review

    async def update(self, submission_id: UUID, body: ReviewUpdateData) -> Review:
        submission = await self._submissions.get(submission_id)
        if submission is None:
            raise SubmissionNotFoundError
        review = await self._repository.get_by_submission_and_type(
            submission_id, ReviewType.MANUAL
        )
        if review is None:
            if submission.auto_review_id is not None:
                raise AutomaticReviewReadOnlyError
            raise ReviewNotFoundError
        updated = Review.model_validate(
            {
                **review.model_dump(),
                **body.model_dump(exclude_unset=True),
                "updated_at": datetime.now(UTC),
            }
        )
        return await self._repository.update(updated)
