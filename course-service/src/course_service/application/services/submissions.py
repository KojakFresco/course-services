from datetime import UTC, datetime
from uuid import UUID, uuid4

from course_service.application.errors import (
    AssignmentNotFoundError,
    SubmissionAttemptsLimitExceededError,
    SubmissionNotFoundError,
)
from course_service.application.message_contracts import (
    CHECKS_COMMAND_TOPIC,
    SIMILARITY_COMMAND_TOPIC,
)
from course_service.application.models.commands import SubmissionCreateData
from course_service.application.ports import UnitOfWorkPort
from course_service.application.services.idempotency import IdempotencyService
from course_service.domain.entities import (
    ArtifactsProcessingStatus,
    Submission,
    SubmissionStatus,
)


class SubmissionService:
    def __init__(
        self,
        unit_of_work: UnitOfWorkPort,
        idempotency: IdempotencyService,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._idempotency = idempotency

    async def create(self, body: SubmissionCreateData, key: UUID) -> Submission:
        async with self._unit_of_work as uow:
            assignment = await uow.assignments.get(body.assignment_id)
            if assignment is None:
                raise AssignmentNotFoundError

            attempts_limit = assignment.attempts_limit

            async def create_submission() -> Submission:
                attempts = await uow.submissions.count_for_assignment_and_student(
                    body.assignment_id, body.student_id
                )
                if attempts >= attempts_limit:
                    raise SubmissionAttemptsLimitExceededError

                submission = await uow.submissions.create(
                    Submission(
                        id=uuid4(),
                        assignment_id=body.assignment_id,
                        student_id=body.student_id,
                        submitted_at=datetime.now(UTC),
                        repository_url=body.repository_url,
                        status=SubmissionStatus.SUBMITTED,
                        artifacts_processing_status=ArtifactsProcessingStatus.PENDING,
                    )
                )
                payload: dict[str, object] = {
                    "submission_id": str(submission.id),
                    "assignment_id": str(submission.assignment_id),
                    "repository_url": str(submission.repository_url),
                }
                await uow.outbox.add(CHECKS_COMMAND_TOPIC, payload)
                await uow.outbox.add(SIMILARITY_COMMAND_TOPIC, payload)

                return submission

            return await self._idempotency.execute(
                uow=uow,
                operation="create_submission",
                key=str(key),
                find_result=uow.submissions.get,
                create=create_submission,
                get_id=lambda submission: submission.id,
            )

    async def get(self, submission_id: UUID) -> Submission:
        async with self._unit_of_work as uow:
            submission = await uow.submissions.get(submission_id)
        if submission is None:
            raise SubmissionNotFoundError
        return submission
