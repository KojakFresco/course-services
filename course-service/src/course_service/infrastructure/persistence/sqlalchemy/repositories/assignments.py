from datetime import UTC, datetime
from uuid import UUID

from pydantic import AnyUrl
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from course_service.application.errors import AssignmentNotFoundError
from course_service.application.models.pagination import Page
from course_service.application.ports import AssignmentRepositoryPort
from course_service.domain.entities import Assignment, MaterialsProcessingStatus
from course_service.infrastructure.persistence.sqlalchemy.models.assignments import (
    AssignmentModel,
)
from course_service.infrastructure.persistence.sqlalchemy.repositories._mapping import (
    _as_aware,
)


class AssignmentRepository(AssignmentRepositoryPort):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_domain(assignment_model: AssignmentModel) -> Assignment:
        return Assignment(
            id=assignment_model.id,
            course_id=assignment_model.course_id,
            title=assignment_model.title,
            description=assignment_model.description,
            attempts_limit=assignment_model.attempts_limit,
            date_start=assignment_model.date_start,
            date_end=assignment_model.date_end,
            materials_url=(
                AnyUrl(assignment_model.materials_url)
                if assignment_model.materials_url
                else None
            ),
            material_storage_url=(
                AnyUrl(assignment_model.material_storage_url)
                if assignment_model.material_storage_url
                else None
            ),
            material_processing_status=assignment_model.material_processing_status,
            material_processing_error=assignment_model.material_processing_error,
            created_at=_as_aware(assignment_model.created_at),
            updated_at=_as_aware(assignment_model.updated_at),
        )

    @staticmethod
    def _copy_to_model(
        assignment: Assignment, assignment_model: AssignmentModel
    ) -> None:
        assignment_model.id = assignment.id
        assignment_model.course_id = assignment.course_id
        assignment_model.title = assignment.title
        assignment_model.description = assignment.description
        assignment_model.attempts_limit = assignment.attempts_limit
        assignment_model.date_start = assignment.date_start
        assignment_model.date_end = assignment.date_end
        assignment_model.materials_url = (
            str(assignment.materials_url) if assignment.materials_url else None
        )
        assignment_model.material_storage_url = (
            str(assignment.material_storage_url)
            if assignment.material_storage_url
            else None
        )
        assignment_model.material_processing_status = (
            assignment.material_processing_status
        )
        assignment_model.material_processing_error = (
            assignment.material_processing_error
        )
        assignment_model.created_at = assignment.created_at
        assignment_model.updated_at = assignment.updated_at

    async def get(self, assignment_id: UUID) -> Assignment | None:
        assignment_model = await self._session.get(AssignmentModel, assignment_id)
        if assignment_model is None:
            return None
        return self._to_domain(assignment_model)

    async def list(self, *, offset: int = 0, limit: int = 10) -> Page[Assignment]:
        total_result = await self._session.execute(
            select(func.count()).select_from(AssignmentModel)
        )
        total = total_result.scalar_one()
        result = await self._session.execute(
            select(AssignmentModel)
            .order_by(AssignmentModel.created_at, AssignmentModel.id)
            .offset(offset)
            .limit(limit)
        )
        return Page(
            items=[self._to_domain(model) for model in result.scalars().all()],
            total=total,
            offset=offset,
            limit=limit,
        )

    async def create(self, assignment: Assignment) -> Assignment:
        assignment_model = AssignmentModel(
            id=assignment.id,
            course_id=assignment.course_id,
            title=assignment.title,
            description=assignment.description,
            attempts_limit=assignment.attempts_limit,
            date_start=assignment.date_start,
            date_end=assignment.date_end,
            materials_url=(
                str(assignment.materials_url) if assignment.materials_url else None
            ),
            material_storage_url=(
                str(assignment.material_storage_url)
                if assignment.material_storage_url
                else None
            ),
            material_processing_status=assignment.material_processing_status,
            material_processing_error=assignment.material_processing_error,
            created_at=assignment.created_at,
            updated_at=assignment.updated_at,
        )
        self._session.add(assignment_model)
        return assignment

    async def update(self, assignment: Assignment) -> Assignment:
        assignment_model = await self._session.get(AssignmentModel, assignment.id)
        if assignment_model is None:
            raise AssignmentNotFoundError
        self._copy_to_model(assignment, assignment_model)
        return assignment

    async def delete(self, assignment_id: UUID) -> bool:
        assignment_model = await self._session.get(AssignmentModel, assignment_id)
        if assignment_model is None:
            return False
        await self._session.delete(assignment_model)
        return True

    async def record_materials_processing_result(
        self,
        assignment_id: UUID,
        *,
        status: MaterialsProcessingStatus,
        material_storage_url: str | None,
        error: str | None,
    ) -> bool:
        values: dict[str, object] = {
            "material_processing_status": status,
            "material_processing_error": error,
            "updated_at": datetime.now(UTC),
        }
        if material_storage_url is not None:
            values["material_storage_url"] = material_storage_url
        result = await self._session.execute(
            update(AssignmentModel)
            .where(
                AssignmentModel.id == assignment_id,
                AssignmentModel.material_processing_status.in_(
                    (
                        MaterialsProcessingStatus.PENDING,
                        MaterialsProcessingStatus.PROCESSING,
                    )
                ),
            )
            .values(**values)
            .returning(AssignmentModel.id)
        )
        return result.scalar_one_or_none() is not None
