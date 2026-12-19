from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query

from course_service.application.models.commands import (
    CourseCreateData,
    CourseUpdateData,
)
from course_service.application.services import CourseService
from course_service.web.dependencies import (
    get_course_service,
    require_roles,
)
from course_service.web.schemas.base_schemas import Pagination
from course_service.web.schemas.courses import (
    Course,
    CourseCreate,
    CoursesGetResponse,
    CourseUpdate,
)
from course_service.web.schemas.errors import ErrorResponse
from course_service.web.security import UserRole

courses_router = APIRouter(prefix="/api/v1/courses", tags=["Courses"])


@courses_router.get(
    "/",
    response_model=CoursesGetResponse,
    responses={"401": {"model": ErrorResponse}},
    dependencies=[
        Depends(require_roles(UserRole.ADMIN, UserRole.PROFESSOR, UserRole.STUDENT))
    ],
)
async def list_courses(
    service: Annotated[CourseService, Depends(get_course_service)],
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
) -> CoursesGetResponse:
    page = await service.list(offset=offset, limit=limit)
    return CoursesGetResponse(
        data=[Course.model_validate(item) for item in page.items],
        pagination=Pagination(offset=page.offset, limit=page.limit, total=page.total),
    )


@courses_router.post(
    "/",
    response_model=Course,
    status_code=201,
    responses={
        "400": {"model": ErrorResponse},
        "401": {"model": ErrorResponse},
        "403": {"model": ErrorResponse},
    },
    dependencies=[Depends(require_roles(UserRole.ADMIN))],
)
async def create_course(
    body: CourseCreate,
    idempotency_key: Annotated[UUID, Header(alias="Idempotency-Key")],
    service: Annotated[CourseService, Depends(get_course_service)],
) -> Course:
    result = await service.create(
        CourseCreateData.model_validate(body.model_dump()), idempotency_key
    )
    return Course.model_validate(result)


@courses_router.get(
    "/{id}",
    response_model=Course,
    responses={"401": {"model": ErrorResponse}, "404": {"model": ErrorResponse}},
    dependencies=[
        Depends(require_roles(UserRole.ADMIN, UserRole.PROFESSOR, UserRole.STUDENT))
    ],
)
async def get_course(
    id: UUID,
    service: Annotated[CourseService, Depends(get_course_service)],
) -> Course:
    return Course.model_validate(await service.get(id))


@courses_router.patch(
    "/{id}",
    response_model=Course,
    responses={
        "400": {"model": ErrorResponse},
        "401": {"model": ErrorResponse},
        "403": {"model": ErrorResponse},
        "404": {"model": ErrorResponse},
    },
    dependencies=[Depends(require_roles(UserRole.ADMIN, UserRole.PROFESSOR))],
)
async def update_course(
    id: UUID,
    body: CourseUpdate,
    service: Annotated[CourseService, Depends(get_course_service)],
) -> Course:
    update_data = CourseUpdateData.model_validate(body.model_dump(exclude_unset=True))
    return Course.model_validate(await service.update(id, update_data))


@courses_router.delete(
    "/{id}",
    status_code=204,
    responses={
        "401": {"model": ErrorResponse},
        "403": {"model": ErrorResponse},
        "404": {"model": ErrorResponse},
    },
    dependencies=[Depends(require_roles(UserRole.ADMIN))],
)
async def delete_course(
    id: UUID,
    service: Annotated[CourseService, Depends(get_course_service)],
) -> None:
    await service.delete(id)
