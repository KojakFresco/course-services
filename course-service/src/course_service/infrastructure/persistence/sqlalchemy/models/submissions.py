from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, Enum, ForeignKey, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from course_service.domain import ArtifactsProcessingStatus, SubmissionStatus
from course_service.infrastructure.persistence.sqlalchemy.models.base import Base

if TYPE_CHECKING:
    from course_service.infrastructure.persistence.sqlalchemy.models.assignments import (
        AssignmentModel,
    )
    from course_service.infrastructure.persistence.sqlalchemy.models.reviews import (
        ReviewModel,
    )


class SubmissionModel(Base):
    __tablename__ = "submissions"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    assignment_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("assignments.id"), nullable=False
    )
    student_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    repository_url: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[SubmissionStatus] = mapped_column(
        Enum(
            SubmissionStatus,
            name="submission_status",
            native_enum=False,
            create_constraint=False,
        ),
        nullable=False,
    )
    artifacts_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    artifacts_processing_status: Mapped[ArtifactsProcessingStatus | None] = (
        mapped_column(
            Enum(
                ArtifactsProcessingStatus,
                name="artifacts_processing_status",
                native_enum=False,
                create_constraint=False,
                length=16,
                values_callable=lambda enum_type: [item.value for item in enum_type],
            ),
            nullable=True,
        )
    )
    artifacts_processing_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    reviews: Mapped[list[ReviewModel]] = relationship(back_populates="submission")
    assignment: Mapped[AssignmentModel] = relationship(back_populates="submissions")

    __table_args__ = (
        CheckConstraint(
            "status IN ('SUBMITTED', 'PROCESSING', 'COMPLETED', 'FAILED')",
            name="submission_status",
        ),
    )
