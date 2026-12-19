from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query

from course_service.application.models.commands import (
    AssignmentCreateData,
    AssignmentUpdateData,
)
from course_service.application.services.assignments import AssignmentService
from course_service.web.dependencies import (
    get_assignment_service,
    require_roles,
)
from course_service.web.schemas.assignments import (
    Assignment,
    AssignmentCreate,
    AssignmentsGetResponse,
    AssignmentUpdate,
)
from course_service.web.schemas.base_schemas import Pagination
from course_service.web.schemas.errors import ErrorResponse
from course_service.web.security import UserRole

assignments_router = APIRouter(prefix="/api/v1/assignments", tags=["Assignments"])


@assignments_router.get(
    "/",
    response_model=AssignmentsGetResponse,
    responses={"401": {"model": ErrorResponse}},
    dependencies=[
        Depends(require_roles(UserRole.ADMIN, UserRole.PROFESSOR, UserRole.STUDENT))
    ],
)
async def list_assignments(
    service: Annotated[AssignmentService, Depends(get_assignment_service)],
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
) -> AssignmentsGetResponse:
    page = await service.list(offset=offset, limit=limit)
    return AssignmentsGetResponse(
        data=[Assignment.model_validate(item) for item in page.items],
        pagination=Pagination(offset=page.offset, limit=page.limit, total=page.total),
    )


@assignments_router.post(
    "/",
    response_model=Assignment,
    status_code=201,
    responses={
        "400": {"model": ErrorResponse},
        "401": {"model": ErrorResponse},
        "403": {"model": ErrorResponse},
    },
    dependencies=[Depends(require_roles(UserRole.ADMIN, UserRole.PROFESSOR))],
)
async def create_assignment(
    body: AssignmentCreate,
    idempotency_key: Annotated[UUID, Header(alias="Idempotency-Key")],
    service: Annotated[AssignmentService, Depends(get_assignment_service)],
) -> Assignment:
    result = await service.create(
        AssignmentCreateData.model_validate(body.model_dump()), idempotency_key
    )
    return Assignment.model_validate(result)


@assignments_router.get(
    "/{id}",
    response_model=Assignment,
    responses={"401": {"model": ErrorResponse}, "404": {"model": ErrorResponse}},
    dependencies=[
        Depends(require_roles(UserRole.ADMIN, UserRole.PROFESSOR, UserRole.STUDENT))
    ],
)
async def get_assignment(
    id: UUID,
    service: Annotated[AssignmentService, Depends(get_assignment_service)],
) -> Assignment:
    return Assignment.model_validate(await service.get(id))


@assignments_router.patch(
    "/{id}",
    response_model=Assignment,
    responses={
        "400": {"model": ErrorResponse},
        "401": {"model": ErrorResponse},
        "403": {"model": ErrorResponse},
        "404": {"model": ErrorResponse},
    },
    dependencies=[Depends(require_roles(UserRole.ADMIN, UserRole.PROFESSOR))],
)
async def update_assignment(
    id: UUID,
    body: AssignmentUpdate,
    service: Annotated[AssignmentService, Depends(get_assignment_service)],
) -> Assignment:
    update_data = AssignmentUpdateData.model_validate(
        body.model_dump(exclude_unset=True)
    )
    return Assignment.model_validate(await service.update(id, update_data))


@assignments_router.delete(
    "/{id}",
    status_code=204,
    responses={
        "401": {"model": ErrorResponse},
        "403": {"model": ErrorResponse},
        "404": {"model": ErrorResponse},
    },
    dependencies=[Depends(require_roles(UserRole.ADMIN, UserRole.PROFESSOR))],
)
async def delete_assignment(
    id: UUID,
    service: Annotated[AssignmentService, Depends(get_assignment_service)],
) -> None:
    await service.delete(id)
