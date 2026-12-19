from uuid import UUID

from pydantic import AnyUrl
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from course_service.domain import ArtifactsProcessingStatus, ReviewType, Submission
from course_service.infrastructure.persistence.sqlalchemy.models.submissions import (
    SubmissionModel,
)
from course_service.infrastructure.persistence.sqlalchemy.repositories._mapping import (
    _as_aware,
)


class SubmissionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_domain(submission_model: SubmissionModel) -> Submission:
        return Submission(
            id=submission_model.id,
            assignment_id=submission_model.assignment_id,
            student_id=submission_model.student_id,
            submitted_at=_as_aware(submission_model.submitted_at),
            repository_url=AnyUrl(submission_model.repository_url),
            status=submission_model.status,
            artifacts_url=AnyUrl(submission_model.artifacts_url)
            if submission_model.artifacts_url
            else None,
            artifacts_processing_status=submission_model.artifacts_processing_status,
            artifacts_processing_error=submission_model.artifacts_processing_error,
            review_id=next(
                (
                    review.id
                    for review in submission_model.reviews
                    if review.type == ReviewType.MANUAL
                ),
                None,
            ),
            auto_review_id=next(
                (
                    review.id
                    for review in submission_model.reviews
                    if review.type == ReviewType.AUTO
                ),
                None,
            ),
        )

    async def get(self, submission_id: UUID) -> Submission | None:
        submission_model = await self._session.get(
            SubmissionModel,
            submission_id,
            options=[selectinload(SubmissionModel.reviews)],
        )
        if submission_model is None:
            return None

        return self._to_domain(submission_model)

    async def create(self, submission: Submission) -> Submission:
        submission_model = SubmissionModel(
            id=submission.id,
            assignment_id=submission.assignment_id,
            student_id=submission.student_id,
            submitted_at=submission.submitted_at,
            repository_url=str(submission.repository_url),
            status=submission.status,
            artifacts_url=str(submission.artifacts_url)
            if submission.artifacts_url
            else None,
            artifacts_processing_status=submission.artifacts_processing_status,
            artifacts_processing_error=submission.artifacts_processing_error,
        )
        self._session.add(submission_model)
        return submission

    async def list_for_assignment(self, assignment_id: UUID) -> list[Submission]:
        query = (
            select(SubmissionModel)
            .where(SubmissionModel.assignment_id == assignment_id)
            .options(selectinload(SubmissionModel.reviews))
        )
        result = await self._session.execute(query)
        submission_models = result.scalars().all()
        return [
            self._to_domain(submission_model) for submission_model in submission_models
        ]

    async def count_for_assignment_and_student(
        self, assignment_id: UUID, student_id: UUID
    ) -> int:
        query = select(func.count()).where(
            SubmissionModel.assignment_id == assignment_id,
            SubmissionModel.student_id == student_id,
        )
        result = await self._session.execute(query)
        return result.scalar_one()

    async def record_artifacts_processing_result(
        self,
        submission_id: UUID,
        *,
        status: ArtifactsProcessingStatus,
        artifacts_url: str | None,
        error: str | None,
    ) -> bool:
        values: dict[str, object] = {
            "artifacts_processing_status": status,
            "artifacts_processing_error": error,
        }
        if artifacts_url is not None:
            values["artifacts_url"] = artifacts_url
        result = await self._session.execute(
            update(SubmissionModel)
            .where(
                SubmissionModel.id == submission_id,
                SubmissionModel.artifacts_processing_status.in_(
                    (
                        ArtifactsProcessingStatus.PENDING,
                        ArtifactsProcessingStatus.PROCESSING,
                    )
                ),
            )
            .values(**values)
            .returning(SubmissionModel.id)
        )
        return result.scalar_one_or_none() is not None
