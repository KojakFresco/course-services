import asyncio
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager


class ReadWriteLock:
    def __init__(self) -> None:
        self._readers = 0
        self._writer = False
        self._lock = asyncio.Lock()
        self._read_ready = asyncio.Condition(self._lock)

    @asynccontextmanager
    async def read_lock(self) -> AsyncIterator[None]:
        async with self._lock:
            while self._writer:
                await self._read_ready.wait()
            self._readers += 1
        try:
            yield
        finally:
            async with self._lock:
                self._readers -= 1
                if self._readers == 0:
                    self._read_ready.notify_all()

    @asynccontextmanager
    async def write_lock(self) -> AsyncIterator[None]:
        async with self._lock:
            while self._writer:
                await self._read_ready.wait()
            self._writer = True
        try:
            async with self._lock:
                while self._readers > 0:
                    await self._read_ready.wait()
            yield
        finally:
            async with self._lock:
                self._writer = False
                self._read_ready.notify_all()


class _KeyedLockEntry:
    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.users = 0


class KeyedLockRegistry:
    def __init__(self) -> None:
        self._locks: dict[tuple[str, str], _KeyedLockEntry] = {}
        self._lock = asyncio.Lock()

    def lock_for(self, operation: str, key: str) -> AbstractAsyncContextManager[None]:
        return self._lock_for(operation, key)

    @asynccontextmanager
    async def _lock_for(self, operation: str, key: str) -> AsyncIterator[None]:
        lock_key = (operation, key)

        async with self._lock:
            entry = self._locks.setdefault(lock_key, _KeyedLockEntry())
            entry.users += 1

        acquired = False
        try:
            await entry.lock.acquire()
            acquired = True
            yield
        finally:
            if acquired:
                entry.lock.release()

            async with self._lock:
                entry.users -= 1
                if entry.users == 0:
                    self._locks.pop(lock_key, None)
