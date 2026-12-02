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
from course_service.application.ports import UnitOfWorkPort
from course_service.application.services.idempotency import IdempotencyService
from course_service.domain.entities import Review, ReviewType


class ReviewService:
    def __init__(
        self,
        unit_of_work: UnitOfWorkPort,
        idempotency: IdempotencyService,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._idempotency = idempotency

    async def create(
        self, submission_id: UUID, body: ReviewCreateData, key: UUID
    ) -> Review:
        async with self._unit_of_work as uow:
            submission = await uow.submissions.get(submission_id)
            if submission is None:
                raise SubmissionNotFoundError

            async def create_review() -> Review:
                existing = await uow.reviews.get_by_submission_and_type(
                    submission_id, body.type
                )
                if existing is not None:
                    raise ReviewAlreadyExistsError
                now = datetime.now(UTC)
                return await uow.reviews.create(
                    Review(
                        id=uuid4(),
                        created_at=now,
                        updated_at=now,
                        **body.model_dump(),
                    ),
                    submission_id,
                )

            return await self._idempotency.execute(
                uow=uow,
                operation="create_review",
                key=str(key),
                find_result=uow.reviews.get,
                create=create_review,
                get_id=lambda review: review.id,
            )

    async def get_for_submission(self, submission_id: UUID) -> Review:
        async with self._unit_of_work as uow:
            if await uow.submissions.get(submission_id) is None:
                raise SubmissionNotFoundError
            review = await uow.reviews.get_for_submission(submission_id)
        if review is None:
            raise ReviewNotFoundError
        return review

    async def update(self, submission_id: UUID, body: ReviewUpdateData) -> Review:
        async with self._unit_of_work as uow:
            submission = await uow.submissions.get(submission_id)
            if submission is None:
                raise SubmissionNotFoundError
            review = await uow.reviews.get_by_submission_and_type(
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
            return await uow.reviews.update(updated)
