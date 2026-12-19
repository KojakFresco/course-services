from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import JSON, DateTime, Enum, Index, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from course_service.application.models.integration_requests import (
    IntegrationRequestStatus,
)
from course_service.infrastructure.persistence.sqlalchemy.models.base import Base


class IntegrationRequestModel(Base):
    __tablename__ = "integration_requests"
    __table_args__ = (
        Index(
            "ix_integration_requests_status_next_retry_at_created_at",
            "status",
            "next_retry_at",
            "created_at",
        ),
        Index(
            "ix_integration_requests_status_processing_lease_until",
            "status",
            "processing_lease_until",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    service: Mapped[str] = mapped_column(String(255), nullable=False)
    operation: Mapped[str] = mapped_column(String(255), nullable=False)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
    status: Mapped[IntegrationRequestStatus] = mapped_column(
        Enum(
            IntegrationRequestStatus,
            name="integration_request_status",
            native_enum=False,
        ),
        nullable=False,
        default=IntegrationRequestStatus.PENDING,
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    processing_lease_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
