from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from course_service.application.models.integration_requests import (
    IntegrationRequestDTO,
    IntegrationRequestStatus,
)
from course_service.application.ports import IntegrationRequestRepositoryPort
from course_service.infrastructure.persistence.sqlalchemy.models.integration_requests import (
    IntegrationRequestModel,
)


class IntegrationRequestRepository(IntegrationRequestRepositoryPort):
    """SQLAlchemy persistence for integration requests; never commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(
        self,
        service: str,
        operation: str,
        payload: dict[str, object],
    ) -> IntegrationRequestDTO:
        now = datetime.now(UTC)
        request = IntegrationRequestModel(
            id=uuid4(),
            service=service,
            operation=operation,
            payload=payload,
            status=IntegrationRequestStatus.PENDING,
            attempts=0,
            next_retry_at=None,
            last_error=None,
            processing_lease_until=None,
            created_at=now,
            updated_at=now,
        )
        self._session.add(request)
        return self._to_dto(request)

    async def get_pending(
        self, *, now: datetime | None = None, limit: int = 100
    ) -> list[IntegrationRequestDTO]:
        current_time = now or datetime.now(UTC)
        query = (
            select(IntegrationRequestModel)
            .where(self._ready_condition(current_time))
            .order_by(
                IntegrationRequestModel.created_at,
                IntegrationRequestModel.id,
            )
            .limit(limit)
        )
        result = await self._session.execute(query)
        return [self._to_dto(request) for request in result.scalars().all()]

    async def get_by_id(self, request_id: UUID) -> IntegrationRequestDTO | None:
        request = await self._session.get(IntegrationRequestModel, request_id)
        return self._to_dto(request) if request is not None else None

    async def claim_for_processing(
        self,
        request_id: UUID,
        *,
        now: datetime,
        lease_until: datetime,
        expected_lease_until: datetime | None = None,
    ) -> IntegrationRequestDTO | None:
        if expected_lease_until is None:
            expected_lease: ColumnElement[bool] = (
                IntegrationRequestModel.processing_lease_until.is_(None)
            )
        else:
            expected_lease = (
                IntegrationRequestModel.processing_lease_until == expected_lease_until
            )

        reclaim_expired = and_(
            IntegrationRequestModel.status == IntegrationRequestStatus.PROCESSING,
            expected_lease,
            or_(
                IntegrationRequestModel.processing_lease_until.is_(None),
                IntegrationRequestModel.processing_lease_until <= now,
            ),
        )
        statement = (
            update(IntegrationRequestModel)
            .where(
                IntegrationRequestModel.id == request_id,
                or_(self._due_condition(now), reclaim_expired),
            )
            .values(
                status=IntegrationRequestStatus.PROCESSING,
                attempts=IntegrationRequestModel.attempts + 1,
                next_retry_at=None,
                processing_lease_until=lease_until,
                updated_at=now,
            )
            .returning(
                IntegrationRequestModel.id,
                IntegrationRequestModel.service,
                IntegrationRequestModel.operation,
                IntegrationRequestModel.payload,
                IntegrationRequestModel.status,
                IntegrationRequestModel.attempts,
                IntegrationRequestModel.next_retry_at,
                IntegrationRequestModel.last_error,
                IntegrationRequestModel.processing_lease_until,
            )
        )
        result = await self._session.execute(statement)
        row = result.mappings().one_or_none()
        if row is None:
            return None
        return IntegrationRequestDTO(
            id=row["id"],
            service=row["service"],
            operation=row["operation"],
            payload=row["payload"],
            status=row["status"],
            attempts=row["attempts"],
            next_retry_at=row["next_retry_at"],
            last_error=row["last_error"],
            processing_lease_until=row["processing_lease_until"],
        )

    async def mark_accepted(self, request_id: UUID, *, lease_until: datetime) -> bool:
        return await self._finish_processing(
            request_id,
            lease_until=lease_until,
            status=IntegrationRequestStatus.ACCEPTED,
            last_error=None,
            next_retry_at=None,
        )

    async def mark_retry(
        self,
        request_id: UUID,
        *,
        lease_until: datetime,
        next_retry_at: datetime,
        last_error: str,
    ) -> bool:
        return await self._finish_processing(
            request_id,
            lease_until=lease_until,
            status=IntegrationRequestStatus.RETRY,
            last_error=last_error,
            next_retry_at=next_retry_at,
        )

    async def mark_failed(
        self, request_id: UUID, *, lease_until: datetime, last_error: str
    ) -> bool:
        return await self._finish_processing(
            request_id,
            lease_until=lease_until,
            status=IntegrationRequestStatus.FAILED,
            last_error=last_error,
            next_retry_at=None,
        )

    async def mark_failed_before_attempt(
        self,
        request_id: UUID,
        *,
        last_error: str,
        now: datetime,
        expected_lease_until: datetime | None = None,
    ) -> bool:
        if expected_lease_until is None:
            expected_lease: ColumnElement[bool] = (
                IntegrationRequestModel.processing_lease_until.is_(None)
            )
        else:
            expected_lease = (
                IntegrationRequestModel.processing_lease_until == expected_lease_until
            )

        reclaim_expired = and_(
            IntegrationRequestModel.status == IntegrationRequestStatus.PROCESSING,
            expected_lease,
            or_(
                IntegrationRequestModel.processing_lease_until.is_(None),
                IntegrationRequestModel.processing_lease_until <= now,
            ),
        )
        statement = (
            update(IntegrationRequestModel)
            .where(
                IntegrationRequestModel.id == request_id,
                or_(self._due_condition(now), reclaim_expired),
            )
            .values(
                status=IntegrationRequestStatus.FAILED,
                last_error=last_error,
                next_retry_at=None,
                processing_lease_until=None,
                updated_at=now,
            )
            .returning(IntegrationRequestModel.id)
        )
        result = await self._session.execute(statement)
        return result.scalar_one_or_none() is not None

    async def defer_until(
        self,
        request_id: UUID,
        *,
        expected_attempts: int,
        expected_status: IntegrationRequestStatus,
        now: datetime,
        retry_at: datetime,
        last_error: str,
        expected_lease_until: datetime | None = None,
    ) -> bool:
        if expected_lease_until is None:
            expected_lease: ColumnElement[bool] = (
                IntegrationRequestModel.processing_lease_until.is_(None)
            )
        else:
            expected_lease = (
                IntegrationRequestModel.processing_lease_until == expected_lease_until
            )

        reclaim_expired = and_(
            IntegrationRequestModel.status == IntegrationRequestStatus.PROCESSING,
            expected_lease,
            or_(
                IntegrationRequestModel.processing_lease_until.is_(None),
                IntegrationRequestModel.processing_lease_until <= now,
            ),
        )
        statement = (
            update(IntegrationRequestModel)
            .where(
                IntegrationRequestModel.id == request_id,
                IntegrationRequestModel.attempts == expected_attempts,
                IntegrationRequestModel.status == expected_status,
                or_(self._due_condition(now), reclaim_expired),
            )
            .values(
                status=IntegrationRequestStatus.RETRY,
                next_retry_at=max(now, retry_at),
                last_error=last_error,
                processing_lease_until=None,
                updated_at=now,
            )
            .returning(IntegrationRequestModel.id)
        )
        result = await self._session.execute(statement)
        return result.scalar_one_or_none() is not None

    async def _finish_processing(
        self,
        request_id: UUID,
        *,
        lease_until: datetime,
        status: IntegrationRequestStatus,
        last_error: str | None,
        next_retry_at: datetime | None,
    ) -> bool:
        statement = (
            update(IntegrationRequestModel)
            .where(
                IntegrationRequestModel.id == request_id,
                IntegrationRequestModel.status == IntegrationRequestStatus.PROCESSING,
                IntegrationRequestModel.processing_lease_until == lease_until,
            )
            .values(
                status=status,
                last_error=last_error,
                next_retry_at=next_retry_at,
                processing_lease_until=None,
                updated_at=datetime.now(UTC),
            )
            .returning(IntegrationRequestModel.id)
        )
        result = await self._session.execute(statement)
        return result.scalar_one_or_none() is not None

    @staticmethod
    def _due_condition(now: datetime) -> ColumnElement[bool]:
        return and_(
            IntegrationRequestModel.status.in_(
                (IntegrationRequestStatus.PENDING, IntegrationRequestStatus.RETRY)
            ),
            or_(
                IntegrationRequestModel.next_retry_at.is_(None),
                IntegrationRequestModel.next_retry_at <= now,
            ),
        )

    @classmethod
    def _ready_condition(cls, now: datetime) -> ColumnElement[bool]:
        return or_(
            cls._due_condition(now),
            and_(
                IntegrationRequestModel.status == IntegrationRequestStatus.PROCESSING,
                or_(
                    IntegrationRequestModel.processing_lease_until.is_(None),
                    IntegrationRequestModel.processing_lease_until <= now,
                ),
            ),
        )

    @staticmethod
    def _to_dto(request: IntegrationRequestModel) -> IntegrationRequestDTO:
        return IntegrationRequestDTO(
            id=request.id,
            service=request.service,
            operation=request.operation,
            payload=request.payload,
            status=request.status,
            attempts=request.attempts,
            next_retry_at=request.next_retry_at,
            last_error=request.last_error,
            processing_lease_until=request.processing_lease_until,
        )
