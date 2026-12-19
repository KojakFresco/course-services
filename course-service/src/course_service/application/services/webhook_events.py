from course_service.application.errors import (
    AssignmentNotFoundError,
    SubmissionNotFoundError,
    WebhookResultNotApplicableError,
)
from course_service.application.models.webhook_events import (
    ArtifactsProcessingFailedEvent,
    ArtifactsReadyEvent,
    MaterialsProcessingCompletedEvent,
    MaterialsProcessingFailedEvent,
)
from course_service.application.ports import UnitOfWorkPort
from course_service.domain import ArtifactsProcessingStatus, MaterialsProcessingStatus


class WebhookEventService:
    def __init__(self, unit_of_work: UnitOfWorkPort) -> None:
        self._unit_of_work = unit_of_work

    async def process_materials(
        self,
        event: MaterialsProcessingCompletedEvent | MaterialsProcessingFailedEvent,
    ) -> bool:
        async with self._unit_of_work as uow:
            if not await uow.processed_webhooks.add_if_new(
                event.event_id, "materials_storage", event.event_type
            ):
                return False

            if isinstance(event, MaterialsProcessingCompletedEvent):
                updated = await uow.assignments.record_materials_processing_result(
                    event.assignment_id,
                    status=MaterialsProcessingStatus.COMPLETED,
                    material_storage_url=str(event.material_storage_url),
                    error=None,
                )
            else:
                updated = await uow.assignments.record_materials_processing_result(
                    event.assignment_id,
                    status=MaterialsProcessingStatus.FAILED,
                    material_storage_url=None,
                    error=f"{event.error_code}: {event.message}",
                )

            if not updated:
                if await uow.assignments.get(event.assignment_id) is None:
                    raise AssignmentNotFoundError
                raise WebhookResultNotApplicableError
        return True

    async def process_artifacts(
        self,
        event: ArtifactsReadyEvent | ArtifactsProcessingFailedEvent,
    ) -> bool:
        async with self._unit_of_work as uow:
            if not await uow.processed_webhooks.add_if_new(
                event.event_id, "artifacts_storage", event.event_type
            ):
                return False

            if isinstance(event, ArtifactsReadyEvent):
                updated = await uow.submissions.record_artifacts_processing_result(
                    event.submission_id,
                    status=ArtifactsProcessingStatus.COMPLETED,
                    artifacts_url=str(event.artifacts_url),
                    error=None,
                )
            else:
                updated = await uow.submissions.record_artifacts_processing_result(
                    event.submission_id,
                    status=ArtifactsProcessingStatus.FAILED,
                    artifacts_url=None,
                    error=f"{event.error_code}: {event.message}",
                )

            if not updated:
                if await uow.submissions.get(event.submission_id) is None:
                    raise SubmissionNotFoundError
                raise WebhookResultNotApplicableError
        return True
