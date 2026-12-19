import json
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
from course_service.application.ports import CachePort, UnitOfWorkPort
from course_service.application.services.idempotency import IdempotencyService
from course_service.domain.entities import Assignment, MaterialsProcessingStatus


class AssignmentService:
    def __init__(
        self,
        unit_of_work: UnitOfWorkPort,
        idempotency: IdempotencyService,
        cache: CachePort,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._idempotency = idempotency
        self._cache = cache

    async def create(
        self,
        body: AssignmentCreateData,
        key: UUID,
    ) -> Assignment:
        async with self._unit_of_work as uow:
            if await uow.courses.get(body.course_id) is None:
                raise CourseNotFoundError

            async def create_assignment() -> Assignment:
                now = datetime.now(UTC)
                assignment = Assignment(
                    id=uuid4(),
                    created_at=now,
                    updated_at=now,
                    material_processing_status=(
                        MaterialsProcessingStatus.PENDING
                        if body.materials_url is not None
                        else None
                    ),
                    **body.model_dump(),
                )
                created = await uow.assignments.create(assignment)

                if assignment.materials_url is not None:
                    await uow.integration_requests.add(
                        "materials_storage",
                        "import_materials",
                        {
                            "url": str(assignment.materials_url),
                            "course_id": str(assignment.course_id),
                            "assignment_id": str(assignment.id),
                        },
                    )

                return created

            result = await self._idempotency.execute(
                uow=uow,
                operation="create_assignment",
                key=str(key),
                find_result=uow.assignments.get,
                create=create_assignment,
                get_id=lambda assignment: assignment.id,
            )

        await self._cache.delete_pattern("assignments:list:*")
        return result

    async def get(self, assignment_id: UUID) -> Assignment:
        cache_key = f"assignments:item:{assignment_id}"

        cached = await self._cache.get(cache_key)
        if cached is not None:
            return Assignment.model_validate_json(cached)

        async with self._unit_of_work as uow:
            assignment = await uow.assignments.get(assignment_id)

        if assignment is None:
            raise AssignmentNotFoundError

        await self._cache.set(
            cache_key,
            assignment.model_dump_json(),
            ttl=600,
        )
        return assignment

    async def list(
        self,
        *,
        offset: int = 0,
        limit: int = 10,
    ) -> Page[Assignment]:
        cache_key = f"assignments:list:{offset}:{limit}"

        cached = await self._cache.get(cache_key)
        if cached is not None:
            data = json.loads(cached)
            return Page(
                items=[Assignment.model_validate(item) for item in data["items"]],
                total=data["total"],
                offset=data["offset"],
                limit=data["limit"],
            )

        async with self._unit_of_work as uow:
            page = await uow.assignments.list(
                offset=offset,
                limit=limit,
            )

        await self._cache.set(
            cache_key,
            json.dumps(
                {
                    "items": [item.model_dump(mode="json") for item in page.items],
                    "total": page.total,
                    "offset": page.offset,
                    "limit": page.limit,
                }
            ),
            ttl=300,
        )
        return page

    async def update(
        self,
        assignment_id: UUID,
        body: AssignmentUpdateData,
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
            result = await uow.assignments.update(updated)

        await self._cache.delete(f"assignments:item:{assignment_id}")
        await self._cache.delete_pattern("assignments:list:*")

        return result

    async def delete(self, assignment_id: UUID) -> None:
        async with self._unit_of_work as uow:
            if not await uow.assignments.delete(assignment_id):
                raise AssignmentNotFoundError

        await self._cache.delete(f"assignments:item:{assignment_id}")
        await self._cache.delete_pattern("assignments:list:*")
