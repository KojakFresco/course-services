from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header

from course_service.application.models.commands import SubmissionCreateData
from course_service.application.services.submissions import SubmissionService
from course_service.web.dependencies import get_submission_service, require_roles
from course_service.web.schemas.errors import ErrorResponse
from course_service.web.schemas.submissions import (
    Artifact,
    Submission,
    SubmissionCreate,
)
from course_service.web.security import UserRole

submissions_router = APIRouter(prefix="/api/v1/submissions", tags=["Submissions"])


@submissions_router.post(
    "/",
    response_model=Submission,
    status_code=201,
    responses={
        "400": {"model": ErrorResponse},
        "401": {"model": ErrorResponse},
        "403": {"model": ErrorResponse},
        "409": {"model": ErrorResponse},
    },
    dependencies=[Depends(require_roles(UserRole.ADMIN, UserRole.STUDENT))],
)
async def create_submission(
    body: SubmissionCreate,
    idempotency_key: Annotated[UUID, Header(alias="Idempotency-Key")],
    service: Annotated[SubmissionService, Depends(get_submission_service)],
) -> Submission:
    submission = await service.create(
        SubmissionCreateData.model_validate(body.model_dump()), idempotency_key
    )
    return Submission.model_validate(submission)


@submissions_router.get(
    "/{id}",
    response_model=Submission,
    responses={"401": {"model": ErrorResponse}, "404": {"model": ErrorResponse}},
    dependencies=[
        Depends(require_roles(UserRole.ADMIN, UserRole.PROFESSOR, UserRole.STUDENT))
    ],
)
async def get_submission(
    id: UUID,
    service: Annotated[SubmissionService, Depends(get_submission_service)],
) -> Submission:
    return Submission.model_validate(await service.get(id))


@submissions_router.get(
    "/{id}/artifacts",
    response_model=list[Artifact],
    responses={"401": {"model": ErrorResponse}, "404": {"model": ErrorResponse}},
    dependencies=[
        Depends(require_roles(UserRole.ADMIN, UserRole.PROFESSOR, UserRole.STUDENT))
    ],
)
async def get_submission_artifacts(
    id: UUID,
    service: Annotated[SubmissionService, Depends(get_submission_service)],
) -> list[Artifact]:
    submission = await service.get(id)
    if submission.artifacts_url is None:
        return []
    return [Artifact(artifacts_url=submission.artifacts_url)]
