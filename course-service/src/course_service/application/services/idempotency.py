from collections.abc import Awaitable, Callable
from typing import TypeVar
from uuid import UUID

from course_service.application.ports import (
    IdempotencyLockPort,
    UnitOfWorkPort,
)

T = TypeVar("T")


class IdempotencyService:
    def __init__(
        self,
        locks: IdempotencyLockPort,
    ) -> None:
        self._locks = locks

    async def execute(
        self,
        *,
        uow: UnitOfWorkPort,
        operation: str,
        key: str,
        find_result: Callable[[UUID], Awaitable[T | None]],
        create: Callable[[], Awaitable[T]],
        get_id: Callable[[T], UUID],
    ) -> T:
        async with self._locks.lock_for(operation, key):
            entity_id = await uow.idempotency.get(operation, key)
            if entity_id is not None:
                result = await find_result(entity_id)
                if result is None:
                    raise RuntimeError("Invalid idempotency reference")
                return result

            result = await create()
            await uow.idempotency.save(operation, key, get_id(result))
            return result
