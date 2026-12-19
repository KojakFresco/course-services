from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from course_service.application.errors import CourseNotFoundError
from course_service.application.models.pagination import Page
from course_service.application.ports import CourseRepositoryPort
from course_service.domain.entities import Course
from course_service.infrastructure.persistence.sqlalchemy.models.courses import (
    CourseModel,
)
from course_service.infrastructure.persistence.sqlalchemy.repositories._mapping import (
    _as_aware,
)


class CourseRepository(CourseRepositoryPort):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_domain(course_model: CourseModel) -> Course:
        return Course(
            id=course_model.id,
            title=course_model.title,
            description=course_model.description,
            teacher_id=course_model.teacher_id,
            status=course_model.status,
            created_at=_as_aware(course_model.created_at),
            updated_at=_as_aware(course_model.updated_at),
        )

    @staticmethod
    def _copy_to_model(course: Course, course_model: CourseModel) -> None:
        course_model.id = course.id
        course_model.title = course.title
        course_model.description = course.description
        course_model.teacher_id = course.teacher_id
        course_model.status = course.status
        course_model.created_at = course.created_at
        course_model.updated_at = course.updated_at

    async def get(self, course_id: UUID) -> Course | None:
        course_model = await self._session.get(CourseModel, course_id)
        if course_model is None:
            return None
        return self._to_domain(course_model)

    async def list(self, *, offset: int = 0, limit: int = 10) -> Page[Course]:
        total_result = await self._session.execute(
            select(func.count()).select_from(CourseModel)
        )
        total = total_result.scalar_one()
        result = await self._session.execute(
            select(CourseModel)
            .order_by(CourseModel.created_at, CourseModel.id)
            .offset(offset)
            .limit(limit)
        )
        return Page(
            items=[self._to_domain(model) for model in result.scalars().all()],
            total=total,
            offset=offset,
            limit=limit,
        )

    async def create(self, course: Course) -> Course:
        course_model = CourseModel(
            id=course.id,
            title=course.title,
            description=course.description,
            teacher_id=course.teacher_id,
            status=course.status,
            created_at=course.created_at,
            updated_at=course.updated_at,
        )
        self._session.add(course_model)
        return course

    async def update(self, course: Course) -> Course:
        course_model = await self._session.get(CourseModel, course.id)
        if course_model is None:
            raise CourseNotFoundError
        self._copy_to_model(course, course_model)
        return course

    async def delete(self, course_id: UUID) -> bool:
        course_model = await self._session.get(CourseModel, course_id)
        if course_model is None:
            return False
        await self._session.delete(course_model)
        return True
