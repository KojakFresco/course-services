import asyncio

import pytest

from course_service.infrastructure.persistence.locks import (
    KeyedLockRegistry,
    ReadWriteLock,
)

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_keyed_lock_registry_serializes_matching_keys_and_releases_entries() -> (
    None
):
    registry = KeyedLockRegistry()
    entered = 0
    peak = 0

    async def run() -> None:
        nonlocal entered, peak
        async with registry.lock_for("create", "same-key"):
            entered += 1
            peak = max(peak, entered)
            await asyncio.sleep(0)
            entered -= 1

    await asyncio.gather(*(run() for _ in range(10)))

    assert peak == 1
    assert registry._locks == {}


@pytest.mark.asyncio
async def test_cancelled_writer_does_not_leave_read_write_lock_blocked() -> None:
    lock = ReadWriteLock()
    async with lock.read_lock():
        writer = asyncio.create_task(_wait_for_write_lock(lock))
        async with asyncio.timeout(1):
            while not lock._writer:
                await asyncio.sleep(0)
        writer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await writer

    async with asyncio.timeout(1):
        async with lock.read_lock():
            pass


async def _wait_for_write_lock(lock: ReadWriteLock) -> None:
    async with lock.write_lock():
        pass
