import json
from datetime import UTC, datetime
from uuid import UUID, uuid4

from course_service.application.errors import CourseNotFoundError
from course_service.application.models.commands import (
    CourseCreateData,
    CourseUpdateData,
)
from course_service.application.models.pagination import Page
from course_service.application.ports import CachePort, UnitOfWorkPort
from course_service.application.services.idempotency import IdempotencyService
from course_service.domain.entities import Course


class CourseService:
    def __init__(
        self,
        unit_of_work: UnitOfWorkPort,
        idempotency: IdempotencyService,
        cache: CachePort,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._idempotency = idempotency
        self._cache = cache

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

            result = await self._idempotency.execute(
                uow=uow,
                operation="create_course",
                key=str(key),
                find_result=uow.courses.get,
                create=create_course,
                get_id=lambda course: course.id,
            )

        await self._cache.delete_pattern("courses:list:*")
        return result

    async def get(self, course_id: UUID) -> Course:
        cache_key = f"courses:item:{course_id}"

        cached = await self._cache.get(cache_key)
        if cached is not None:
            return Course.model_validate_json(cached)

        async with self._unit_of_work as uow:
            course = await uow.courses.get(course_id)

        if course is None:
            raise CourseNotFoundError

        await self._cache.set(
            cache_key,
            course.model_dump_json(),
            ttl=600,
        )
        return course

    async def list(self, *, offset: int = 0, limit: int = 10) -> Page[Course]:
        cache_key = f"courses:list:{offset}:{limit}"

        cached = await self._cache.get(cache_key)
        if cached is not None:
            data = json.loads(cached)
            return Page(
                items=[Course.model_validate(item) for item in data["items"]],
                total=data["total"],
                offset=data["offset"],
                limit=data["limit"],
            )

        async with self._unit_of_work as uow:
            page = await uow.courses.list(offset=offset, limit=limit)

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
            result = await uow.courses.update(updated)

        await self._cache.delete(f"courses:item:{course_id}")
        await self._cache.delete_pattern("courses:list:*")

        return result

    async def delete(self, course_id: UUID) -> None:
        async with self._unit_of_work as uow:
            if not await uow.courses.delete(course_id):
                raise CourseNotFoundError

        await self._cache.delete(f"courses:item:{course_id}")
        await self._cache.delete_pattern("courses:list:*")
