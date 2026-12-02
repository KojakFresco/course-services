from datetime import UTC, datetime
from uuid import UUID, uuid4

from course_service.application.errors import CourseNotFoundError
from course_service.application.models.commands import (
    CourseCreateData,
    CourseUpdateData,
)
from course_service.application.models.pagination import Page
from course_service.application.ports import UnitOfWorkPort
from course_service.application.services.idempotency import IdempotencyService
from course_service.domain.entities import Course


class CourseService:
    def __init__(
        self,
        unit_of_work: UnitOfWorkPort,
        idempotency: IdempotencyService,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._idempotency = idempotency

    async def create(self, body: CourseCreateData, key: UUID) -> Course:
        async with self._unit_of_work as uow:

            async def create_course() -> Course:
                now = datetime.now(UTC)
                return await uow.courses.create(
                    Course(
                        id=uuid4(),
                        created_at=now,
                        updated_at=now,
                        **body.model_dump(),
                    )
                )

            return await self._idempotency.execute(
                uow=uow,
                operation="create_course",
                key=str(key),
                find_result=uow.courses.get,
                create=create_course,
                get_id=lambda course: course.id,
            )

    async def get(self, course_id: UUID) -> Course:
        async with self._unit_of_work as uow:
            course = await uow.courses.get(course_id)
        if course is None:
            raise CourseNotFoundError
        return course

    async def list(self, *, offset: int = 0, limit: int = 10) -> Page[Course]:
        async with self._unit_of_work as uow:
            return await uow.courses.list(offset=offset, limit=limit)

    async def update(self, course_id: UUID, body: CourseUpdateData) -> Course:
        async with self._unit_of_work as uow:
            course = await uow.courses.get(course_id)
            if course is None:
                raise CourseNotFoundError
            updated = Course.model_validate(
                {
                    **course.model_dump(),
                    **body.model_dump(exclude_unset=True),
                    "updated_at": datetime.now(UTC),
                }
            )
            return await uow.courses.update(updated)

    async def delete(self, course_id: UUID) -> None:
        async with self._unit_of_work as uow:
            if not await uow.courses.delete(course_id):
                raise CourseNotFoundError
