from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from course_service.domain import CourseStatus
from course_service.infrastructure.persistence.sqlalchemy.models.base import Base

if TYPE_CHECKING:
    from course_service.infrastructure.persistence.sqlalchemy.models.assignments import (
        AssignmentModel,
    )


class CourseModel(Base):
    __tablename__ = "courses"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    teacher_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    status: Mapped[CourseStatus] = mapped_column(
        Enum(
            CourseStatus,
            name="course_status",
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

    assignments: Mapped[list[AssignmentModel]] = relationship(back_populates="course")

    __table_args__ = (
        CheckConstraint(
            "status IN ('ACTIVE', 'CLOSED', 'DRAFT')",
            name="course_status",
        ),
    )
