from uuid import UUID

from course_service.application.ports import (
    ReviewRepositoryPort,
)
from course_service.domain.entities import Review, ReviewType
from course_service.infrastructure.persistence.locks import ReadWriteLock
from course_service.infrastructure.persistence.memory.repositories.submissions import (
    SubmissionRepository,
)
from course_service.infrastructure.persistence.memory.store import InMemoryStore


class ReviewRepository(ReviewRepositoryPort):
    def __init__(
        self,
        store: InMemoryStore | None = None,
        submissions: SubmissionRepository | None = None,
    ) -> None:
        self._store = store or InMemoryStore()
        self._submissions = submissions or SubmissionRepository(self._store)
        self._lock = ReadWriteLock()

    async def get(self, review_id: UUID) -> Review | None:
        async with self._lock.read_lock():
            return self._store.reviews.get(review_id)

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
        submission = await self._submissions.get(submission_id)
        if submission is None:
            return None
        review_id = (
            submission.review_id
            if review_type is ReviewType.MANUAL
            else submission.auto_review_id
        )
        if review_id is None:
            return None
        review = await self.get(review_id)
        if review is None or review.type is not review_type:
            return None
        return review

    async def create(self, review: Review, submission_id: UUID) -> Review:
        async with self._lock.write_lock():
            self._store.reviews[review.id] = review
        linked_submission = await self._submissions.attach_review(submission_id, review)
        if linked_submission is None:
            raise RuntimeError("Submission disappeared while creating review")
        return review

    async def update(self, review: Review) -> Review:
        async with self._lock.write_lock():
            self._store.reviews[review.id] = review
            return review
