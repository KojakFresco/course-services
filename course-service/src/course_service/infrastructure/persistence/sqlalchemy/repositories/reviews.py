from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from course_service.application.errors import ReviewNotFoundError
from course_service.application.ports import ReviewRepositoryPort
from course_service.domain.entities import Review, ReviewType
from course_service.infrastructure.persistence.sqlalchemy.models.reviews import (
    ReviewModel,
)
from course_service.infrastructure.persistence.sqlalchemy.repositories._mapping import (
    _as_aware,
)


class ReviewRepository(ReviewRepositoryPort):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_domain(review_model: ReviewModel) -> Review:
        return Review(
            id=review_model.id,
            type=review_model.type,
            feedback=review_model.feedback,
            mark=review_model.mark,
            status=review_model.status,
            created_at=_as_aware(review_model.created_at),
            updated_at=_as_aware(review_model.updated_at),
        )

    @staticmethod
    def _copy_to_model(review: Review, review_model: ReviewModel) -> None:
        review_model.id = review.id
        review_model.type = review.type
        review_model.feedback = review.feedback
        review_model.mark = review.mark
        review_model.status = review.status
        review_model.created_at = review.created_at
        review_model.updated_at = review.updated_at

    async def get(self, review_id: UUID) -> Review | None:
        review_model = await self._session.get(ReviewModel, review_id)
        if review_model is None:
            return None
        return self._to_domain(review_model)

    async def get_for_submission(self, submission_id: UUID) -> Review | None:
        manual_review = await self.get_by_submission_and_type(
            submission_id, ReviewType.MANUAL
        )
        if manual_review is not None:
            return manual_review
        return await self.get_by_submission_and_type(submission_id, ReviewType.AUTO)

    async def get_by_submission_and_type(
        self, submission_id: UUID, review_type: ReviewType
    ) -> Review | None:
        result = await self._session.execute(
            select(ReviewModel).where(
                ReviewModel.submission_id == submission_id,
                ReviewModel.type == review_type,
            )
        )
        review_model = result.scalar_one_or_none()
        if review_model is None:
            return None
        return self._to_domain(review_model)

    async def create(self, review: Review, submission_id: UUID) -> Review:
        review_model = ReviewModel(
            id=review.id,
            type=review.type,
            submission_id=submission_id,
            feedback=review.feedback,
            mark=review.mark,
            status=review.status,
            created_at=review.created_at,
            updated_at=review.updated_at,
        )
        self._session.add(review_model)
        return review

    async def update(self, review: Review) -> Review:
        review_model = await self._session.get(ReviewModel, review.id)
        if review_model is None:
            raise ReviewNotFoundError
        self._copy_to_model(review, review_model)
        return review
