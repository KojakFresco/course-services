from uuid import UUID

from course_service.application.errors import ReviewAlreadyExistsError
from course_service.application.ports import SubmissionRepositoryPort
from course_service.domain.entities import Review, ReviewType, Submission
from course_service.infrastructure.persistence.repositories.locks import ReadWriteLock
from course_service.infrastructure.persistence.store import InMemoryStore


class SubmissionRepository(SubmissionRepositoryPort):
    def __init__(self, store: InMemoryStore | None = None) -> None:
        self._store = store or InMemoryStore()
        self._lock = ReadWriteLock()

    async def get(self, submission_id: UUID) -> Submission | None:
        async with self._lock.read_lock():
            return self._store.submissions.get(submission_id)

    async def create(self, submission: Submission) -> Submission:
        async with self._lock.write_lock():
            self._store.submissions[submission.id] = submission
            return submission

    async def list_for_assignment(self, assignment_id: UUID) -> list[Submission]:
        async with self._lock.read_lock():
            return [
                submission
                for submission in self._store.submissions.values()
                if submission.assignment_id == assignment_id
            ]

    async def count_for_assignment_and_student(
        self, assignment_id: UUID, student_id: UUID
    ) -> int:
        async with self._lock.read_lock():
            return sum(
                submission.assignment_id == assignment_id
                and submission.student_id == student_id
                for submission in self._store.submissions.values()
            )

    async def update(self, submission: Submission) -> Submission:
        async with self._lock.write_lock():
            self._store.submissions[submission.id] = submission
            return submission

    async def attach_review(
        self,
        submission_id: UUID,
        review: Review,
    ) -> Submission | None:
        async with self._lock.write_lock():
            submission = self._store.submissions.get(submission_id)
            if submission is None:
                return None

            if review.type is ReviewType.MANUAL:
                if submission.review_id is not None:
                    raise ReviewAlreadyExistsError
                submission.review_id = review.id
            elif review.type is ReviewType.AUTO:
                if submission.auto_review_id is not None:
                    raise ReviewAlreadyExistsError
                submission.auto_review_id = review.id
            else:
                raise ValueError(f"Unsupported review type: {review.type}")

            self._store.submissions[submission_id] = submission
            return submission
