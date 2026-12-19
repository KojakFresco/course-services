from uuid import UUID

from sqlalchemy import String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from course_service.infrastructure.persistence.sqlalchemy.models.base import Base


class IdempotencyModel(Base):
    __tablename__ = "idempotency_keys"

    operation: Mapped[str] = mapped_column(String, primary_key=True)
    key: Mapped[str] = mapped_column(String, primary_key=True)
    entity_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
