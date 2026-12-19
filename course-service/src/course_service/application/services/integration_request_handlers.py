from collections.abc import Awaitable, Callable
from uuid import UUID

from course_service.application.errors import PermanentIntegrationRequestError
from course_service.application.models.integration_requests import IntegrationRequestDTO
from course_service.application.ports import MaterialsStoragePort


class MaterialsStorageImportHandler:
    def __init__(
        self,
        materials_storage: MaterialsStoragePort,
        *,
        configured: bool,
    ) -> None:
        self._materials_storage = materials_storage
        self._configured = configured

    def prepare(self, request: IntegrationRequestDTO) -> Callable[[], Awaitable[None]]:
        if not self._configured:
            raise PermanentIntegrationRequestError(
                "Materials Storage integration is not configured"
            )

        source_url = request.payload.get("url")
        course_id = request.payload.get("course_id")
        assignment_id = request.payload.get("assignment_id")
        if not isinstance(source_url, str) or not source_url.strip():
            raise PermanentIntegrationRequestError(
                "Integration request payload has no valid material URL"
            )
        if not isinstance(course_id, str) or not isinstance(assignment_id, str):
            raise PermanentIntegrationRequestError(
                "Integration request payload has invalid course or assignment IDs"
            )

        try:
            parsed_course_id = UUID(course_id)
            parsed_assignment_id = UUID(assignment_id)
        except ValueError as exc:
            raise PermanentIntegrationRequestError(
                "Integration request payload has invalid course or assignment IDs"
            ) from exc

        async def execute() -> None:
            await self._materials_storage.import_materials(
                source_url,
                parsed_course_id,
                parsed_assignment_id,
                str(request.id),
            )

        return execute
