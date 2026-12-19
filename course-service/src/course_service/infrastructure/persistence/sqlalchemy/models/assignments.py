from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from course_service.domain import MaterialsProcessingStatus
from course_service.infrastructure.persistence.sqlalchemy.models.base import Base

if TYPE_CHECKING:
    from course_service.infrastructure.persistence.sqlalchemy.models.courses import (
        CourseModel,
    )
    from course_service.infrastructure.persistence.sqlalchemy.models.submissions import (
        SubmissionModel,
    )


class AssignmentModel(Base):
    __tablename__ = "assignments"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    course_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("courses.id"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    attempts_limit: Mapped[int] = mapped_column(nullable=False)
    date_start: Mapped[date] = mapped_column(Date, nullable=False)
    date_end: Mapped[date] = mapped_column(Date, nullable=False)
    materials_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    material_storage_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    material_processing_status: Mapped[MaterialsProcessingStatus | None] = (
        mapped_column(
            Enum(
                MaterialsProcessingStatus,
                name="materials_processing_status",
                native_enum=False,
                create_constraint=False,
                length=16,
                values_callable=lambda enum_type: [item.value for item in enum_type],
            ),
            nullable=True,
        )
    )
    material_processing_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    course: Mapped[CourseModel] = relationship(back_populates="assignments")
    submissions: Mapped[list[SubmissionModel]] = relationship(
        back_populates="assignment"
    )

    __table_args__ = (
        CheckConstraint("attempts_limit > 0"),
        CheckConstraint("date_start <= date_end"),
    )
