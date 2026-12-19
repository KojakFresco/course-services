from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header

from course_service.application.models.commands import (
    ReviewCreateData,
    ReviewUpdateData,
)
from course_service.application.services.reviews import ReviewService
from course_service.web.dependencies import (
    get_review_service,
    require_roles,
)
from course_service.web.schemas.errors import ErrorResponse
from course_service.web.schemas.reviews import Review, ReviewCreate, ReviewUpdate
from course_service.web.security import UserRole

reviews_router = APIRouter(prefix="/api/v1/submissions/{id}/review", tags=["Reviews"])


@reviews_router.get(
    "/",
    response_model=Review,
    responses={"401": {"model": ErrorResponse}, "404": {"model": ErrorResponse}},
    dependencies=[
        Depends(require_roles(UserRole.ADMIN, UserRole.PROFESSOR, UserRole.STUDENT))
    ],
)
async def get_submission_review(
    id: UUID,
    service: Annotated[ReviewService, Depends(get_review_service)],
) -> Review:
    return Review.model_validate(await service.get_for_submission(id))


@reviews_router.post(
    "/",
    response_model=Review,
    status_code=201,
    responses={
        "400": {"model": ErrorResponse},
        "401": {"model": ErrorResponse},
        "403": {"model": ErrorResponse},
        "404": {"model": ErrorResponse},
    },
    dependencies=[Depends(require_roles(UserRole.ADMIN, UserRole.PROFESSOR))],
)
async def create_submission_review(
    id: UUID,
    body: ReviewCreate,
    idempotency_key: Annotated[UUID, Header(alias="Idempotency-Key")],
    service: Annotated[ReviewService, Depends(get_review_service)],
) -> Review:
    result = await service.create(
        id,
        ReviewCreateData.model_validate(body.model_dump()),
        idempotency_key,
    )
    return Review.model_validate(result)


@reviews_router.patch(
    "/",
    response_model=Review,
    responses={
        "400": {"model": ErrorResponse},
        "401": {"model": ErrorResponse},
        "403": {"model": ErrorResponse},
        "404": {"model": ErrorResponse},
    },
    dependencies=[Depends(require_roles(UserRole.ADMIN, UserRole.PROFESSOR))],
)
async def update_submission_review(
    id: UUID,
    body: ReviewUpdate,
    service: Annotated[ReviewService, Depends(get_review_service)],
) -> Review:
    update_data = ReviewUpdateData.model_validate(body.model_dump(exclude_unset=True))
    return Review.model_validate(await service.update(id, update_data))
