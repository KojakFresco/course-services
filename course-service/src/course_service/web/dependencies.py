from typing import Annotated

from fastapi import Depends, Request

from course_service.application.container import ApplicationContainer
from course_service.application.errors import ApplicationNotConfiguredError
from course_service.application.services import CourseService
from course_service.application.services.assignments import AssignmentService
from course_service.application.services.reviews import ReviewService
from course_service.application.services.submissions import SubmissionService


def get_application(request: Request) -> ApplicationContainer:
    application = getattr(request.app.state, "application", None)

    if not isinstance(application, ApplicationContainer):
        raise ApplicationNotConfiguredError("ApplicationContainer is not configured")

    return application


def get_course_service(
    application: Annotated[ApplicationContainer, Depends(get_application)],
) -> CourseService:
    return application.course_service


def get_assignment_service(
    application: Annotated[ApplicationContainer, Depends(get_application)],
) -> AssignmentService:
    return application.assignment_service


def get_submission_service(
    application: Annotated[ApplicationContainer, Depends(get_application)],
) -> SubmissionService:
    return application.submission_service


def get_review_service(
    application: Annotated[ApplicationContainer, Depends(get_application)],
) -> ReviewService:
    return application.review_service
