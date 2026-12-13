from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request

from course_service.application.errors import ApplicationNotConfiguredError
from course_service.application.services import CourseService
from course_service.application.services.assignments import AssignmentService
from course_service.application.services.reviews import ReviewService
from course_service.application.services.submissions import SubmissionService
from course_service.application.services.webhook_events import WebhookEventService
from course_service.bootstrap.application_factory import (
    ApplicationFactory,
    RequestServices,
)


def get_application(request: Request) -> ApplicationFactory:
    application = getattr(request.app.state, "application", None)

    if not isinstance(application, ApplicationFactory):
        raise ApplicationNotConfiguredError("ApplicationContainer is not configured")

    return application


async def get_request_services(
    application: Annotated[ApplicationFactory, Depends(get_application)],
) -> AsyncIterator[RequestServices]:
    async with application.database.session_maker() as session:
        yield application.build_request_services(session)


def get_course_service(
    services: Annotated[RequestServices, Depends(get_request_services)],
) -> CourseService:
    return services.course


def get_assignment_service(
    services: Annotated[RequestServices, Depends(get_request_services)],
) -> AssignmentService:
    return services.assignment


def get_submission_service(
    services: Annotated[RequestServices, Depends(get_request_services)],
) -> SubmissionService:
    return services.submission


def get_review_service(
    services: Annotated[RequestServices, Depends(get_request_services)],
) -> ReviewService:
    return services.review


def get_webhook_event_service(
    services: Annotated[RequestServices, Depends(get_request_services)],
) -> WebhookEventService:
    return services.webhook_events
