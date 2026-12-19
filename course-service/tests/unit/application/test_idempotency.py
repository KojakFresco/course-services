from typing import cast
from uuid import UUID, uuid4

import pytest

from course_service.application.ports import UnitOfWorkPort
from course_service.application.services.idempotency import IdempotencyService
from course_service.infrastructure.persistence.locks import KeyedLockRegistry

pytestmark = pytest.mark.unit


class FakeIdempotencyRepository:
    def __init__(self) -> None:
        self.entries: dict[tuple[str, str], UUID] = {}

    async def get(self, operation: str, key: str) -> UUID | None:
        return self.entries.get((operation, key))

    async def save(self, operation: str, key: str, entity_id: UUID) -> None:
        self.entries[(operation, key)] = entity_id


class FakeUnitOfWork:
    def __init__(self) -> None:
        self.idempotency = FakeIdempotencyRepository()


@pytest.mark.asyncio
async def test_idempotency_service_returns_the_existing_result_without_creating_again() -> (
    None
):
    uow = FakeUnitOfWork()
    service = IdempotencyService(KeyedLockRegistry())
    entity_id = uuid4()
    result = {"id": entity_id}
    creates = 0

    async def find_result(found_id: UUID) -> dict[str, UUID] | None:
        return result if found_id == entity_id else None

    async def create() -> dict[str, UUID]:
        nonlocal creates
        creates += 1
        return result

    def get_id(item: dict[str, UUID]) -> UUID:
        return item["id"]

    first = await service.execute(
        uow=cast(UnitOfWorkPort, uow),
        operation="create",
        key="request-key",
        find_result=find_result,
        create=create,
        get_id=get_id,
    )
    second = await service.execute(
        uow=cast(UnitOfWorkPort, uow),
        operation="create",
        key="request-key",
        find_result=find_result,
        create=create,
        get_id=get_id,
    )

    assert first == second == result
    assert creates == 1


@pytest.mark.asyncio
async def test_idempotency_service_rejects_a_missing_referenced_result() -> None:
    uow = FakeUnitOfWork()
    uow.idempotency.entries[("create", "request-key")] = uuid4()
    service = IdempotencyService(KeyedLockRegistry())

    async def find_result(_entity_id: UUID) -> None:
        return None

    async def create() -> dict[str, UUID]:
        return {"id": uuid4()}

    with pytest.raises(RuntimeError, match="Invalid idempotency reference"):
        await service.execute(
            uow=cast(UnitOfWorkPort, uow),
            operation="create",
            key="request-key",
            find_result=find_result,
            create=create,
            get_id=lambda item: item["id"],
        )
