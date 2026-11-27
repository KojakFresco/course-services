from collections.abc import Awaitable, Callable
from typing import TypeVar
from uuid import UUID

from course_service.application.ports import (
    IdempotencyLockPort,
    IdempotencyRepositoryPort,
)

T = TypeVar("T")


class IdempotencyService:
    def __init__(
        self,
        repository: IdempotencyRepositoryPort,
        locks: IdempotencyLockPort,
    ) -> None:
        self._repository = repository
        self._locks = locks

    async def execute(
        self,
        *,
        operation: str,
        key: str,
        find_result: Callable[[UUID], Awaitable[T | None]],
        create: Callable[[], Awaitable[T]],
        get_id: Callable[[T], UUID],
    ) -> T:
        async with self._locks.lock_for(operation, key):
            entity_id = await self._repository.get(operation, key)
            if entity_id is not None:
                result = await find_result(entity_id)
                if result is None:
                    raise RuntimeError("Invalid idempotency reference")
                return result

            result = await create()
            await self._repository.save(operation, key, get_id(result))
            return result
