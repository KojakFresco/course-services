from datetime import UTC, datetime
from uuid import UUID, uuid4

from course_service.application.errors import (
    AssignmentNotFoundError,
    CourseNotFoundError,
)
from course_service.application.models.commands import (
    AssignmentCreateData,
    AssignmentUpdateData,
)
from course_service.application.models.pagination import Page
from course_service.application.ports import UnitOfWorkPort
from course_service.application.services.idempotency import IdempotencyService
from course_service.domain.entities import Assignment


class AssignmentService:
    def __init__(
        self,
        unit_of_work: UnitOfWorkPort,
        idempotency: IdempotencyService,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._idempotency = idempotency

    async def create(self, body: AssignmentCreateData, key: UUID) -> Assignment:
        async with self._unit_of_work as uow:
            if await uow.courses.get(body.course_id) is None:
                raise CourseNotFoundError

            async def create_assignment() -> Assignment:
                now = datetime.now(UTC)
                return await uow.assignments.create(
                    Assignment(
                        id=uuid4(),
                        created_at=now,
                        updated_at=now,
                        **body.model_dump(),
                    )
                )

            return await self._idempotency.execute(
                uow=uow,
                operation="create_assignment",
                key=str(key),
                find_result=uow.assignments.get,
                create=create_assignment,
                get_id=lambda assignment: assignment.id,
            )

    async def get(self, assignment_id: UUID) -> Assignment:
        async with self._unit_of_work as uow:
            assignment = await uow.assignments.get(assignment_id)
        if assignment is None:
            raise AssignmentNotFoundError
        return assignment

    async def list(self, *, offset: int = 0, limit: int = 10) -> Page[Assignment]:
        async with self._unit_of_work as uow:
            return await uow.assignments.list(offset=offset, limit=limit)

    async def update(
        self, assignment_id: UUID, body: AssignmentUpdateData
    ) -> Assignment:
        async with self._unit_of_work as uow:
            assignment = await uow.assignments.get(assignment_id)
            if assignment is None:
                raise AssignmentNotFoundError
            updated = Assignment.model_validate(
                {
                    **assignment.model_dump(),
                    **body.model_dump(exclude_unset=True),
                    "updated_at": datetime.now(UTC),
                }
            )
            return await uow.assignments.update(updated)

    async def delete(self, assignment_id: UUID) -> None:
        async with self._unit_of_work as uow:
            if not await uow.assignments.delete(assignment_id):
                raise AssignmentNotFoundError
