from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID


class IntegrationRequestStatus(StrEnum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    ACCEPTED = "ACCEPTED"
    RETRY = "RETRY"
    FAILED = "FAILED"


@dataclass(frozen=True)
class IntegrationRequestDTO:
    id: UUID
    service: str
    operation: str
    payload: dict[str, object]
    status: IntegrationRequestStatus
    attempts: int
    next_retry_at: datetime | None
    last_error: str | None
    processing_lease_until: datetime | None
