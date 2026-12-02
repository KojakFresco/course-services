from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Numeric,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from course_service.domain import ReviewStatus, ReviewType
from course_service.infrastructure.persistence.sqlalchemy.models.base import Base

if TYPE_CHECKING:
    from course_service.infrastructure.persistence.sqlalchemy.models.submissions import (
        SubmissionModel,
    )


class ReviewModel(Base):
    __tablename__ = "reviews"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    type: Mapped[ReviewType] = mapped_column(
        Enum(
            ReviewType,
            name="review_type",
            native_enum=False,
            create_constraint=False,
            values_callable=lambda enum: [item.value for item in enum],
        ),
        nullable=False,
    )
    submission_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("submissions.id"), nullable=False
    )
    feedback: Mapped[str] = mapped_column(Text, nullable=False)
    mark: Mapped[Decimal] = mapped_column(Numeric(4, 2), nullable=False)
    status: Mapped[ReviewStatus] = mapped_column(
        Enum(
            ReviewStatus,
            name="review_status",
            native_enum=False,
            create_constraint=False,
        ),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    submission: Mapped[SubmissionModel] = relationship(back_populates="reviews")

    __table_args__ = (
        CheckConstraint("mark >= 0 AND mark <= 10"),
        UniqueConstraint("submission_id", "type"),
        CheckConstraint("status IN ('PASSED', 'FAILED')", name="review_status"),
        CheckConstraint("type IN ('auto', 'manual')", name="review_type"),
    )
