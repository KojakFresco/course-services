from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from pydantic import TypeAdapter, ValidationError

from course_service.application.models.webhook_events import (
    ArtifactsWebhookEvent,
    MaterialsWebhookEvent,
)
from course_service.application.services.webhook_events import WebhookEventService
from course_service.bootstrap.application_factory import ApplicationFactory
from course_service.web.dependencies import get_application, get_webhook_event_service
from course_service.web.webhook_security import (
    WebhookAuthenticationError,
    verify_webhook_headers,
)

webhooks_router = APIRouter(prefix="/api/v1/webhooks", tags=["Webhooks"])

materials_event_adapter: TypeAdapter[MaterialsWebhookEvent] = TypeAdapter(
    MaterialsWebhookEvent
)
artifacts_event_adapter: TypeAdapter[ArtifactsWebhookEvent] = TypeAdapter(
    ArtifactsWebhookEvent
)


@webhooks_router.post("/materials", status_code=200)
async def receive_materials_webhook(
    request: Request,
    application: Annotated[ApplicationFactory, Depends(get_application)],
    service: Annotated[WebhookEventService, Depends(get_webhook_event_service)],
) -> dict[str, str]:
    raw_body = await request.body()
    try:
        header_event_id = verify_webhook_headers(
            headers=request.headers,
            raw_body=raw_body,
            secret=application.settings.materials_storage_webhook_secret,
            timestamp_tolerance_seconds=(
                application.settings.webhook_timestamp_tolerance_seconds
            ),
        )
    except WebhookAuthenticationError:
        raise HTTPException(401, detail="Invalid webhook authentication") from None

    try:
        event = materials_event_adapter.validate_json(raw_body)
    except ValidationError as error:
        raise RequestValidationError([]) from error
    if header_event_id != event.event_id:
        raise HTTPException(401, detail="Invalid webhook authentication")

    processed = await service.process_materials(event)
    return {"status": "processed" if processed else "duplicate"}


@webhooks_router.post("/artifacts", status_code=200)
async def receive_artifacts_webhook(
    request: Request,
    application: Annotated[ApplicationFactory, Depends(get_application)],
    service: Annotated[WebhookEventService, Depends(get_webhook_event_service)],
) -> dict[str, str]:
    raw_body = await request.body()
    try:
        header_event_id = verify_webhook_headers(
            headers=request.headers,
            raw_body=raw_body,
            secret=application.settings.artifacts_storage_webhook_secret,
            timestamp_tolerance_seconds=(
                application.settings.webhook_timestamp_tolerance_seconds
            ),
        )
    except WebhookAuthenticationError:
        raise HTTPException(401, detail="Invalid webhook authentication") from None

    try:
        event = artifacts_event_adapter.validate_json(raw_body)
    except ValidationError as error:
        raise RequestValidationError([]) from error
    if header_event_id != event.event_id:
        raise HTTPException(401, detail="Invalid webhook authentication")

    processed = await service.process_artifacts(event)
    return {"status": "processed" if processed else "duplicate"}
