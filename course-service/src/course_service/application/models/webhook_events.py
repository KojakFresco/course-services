from typing import Annotated, Literal
from uuid import UUID

from pydantic import AnyUrl, AwareDatetime, BaseModel, ConfigDict, Field


class WebhookEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    occurred_at: AwareDatetime


class MaterialsProcessingCompletedEvent(WebhookEvent):
    event_type: Literal["materials.processing.completed"]
    assignment_id: UUID
    material_id: UUID
    material_storage_url: AnyUrl


class MaterialsProcessingFailedEvent(WebhookEvent):
    event_type: Literal["materials.processing.failed"]
    assignment_id: UUID
    error_code: str
    message: str


class ArtifactsReadyEvent(WebhookEvent):
    event_type: Literal["artifacts.ready"]
    submission_id: UUID
    artifacts_url: AnyUrl


class ArtifactsProcessingFailedEvent(WebhookEvent):
    event_type: Literal["artifacts.processing.failed"]
    submission_id: UUID
    error_code: str
    message: str


type MaterialsWebhookEvent = Annotated[
    MaterialsProcessingCompletedEvent | MaterialsProcessingFailedEvent,
    Field(discriminator="event_type"),
]
type ArtifactsWebhookEvent = Annotated[
    ArtifactsReadyEvent | ArtifactsProcessingFailedEvent,
    Field(discriminator="event_type"),
]
