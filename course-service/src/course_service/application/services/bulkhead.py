import asyncio
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager


class BulkheadRegistry:
    """Per-service asyncio semaphores shared by dispatcher tasks."""

    def __init__(self, *, limits: Mapping[str, int], default_limit: int) -> None:
        self._limits = dict(limits)
        self._default_limit = default_limit
        self._semaphores = {
            service: asyncio.Semaphore(limit) for service, limit in self._limits.items()
        }

    def limit_for(self, service: str) -> int:
        return self._limits.get(service, self._default_limit)

    @asynccontextmanager
    async def acquire(self, service: str) -> AsyncIterator[None]:
        semaphore = self._semaphores.get(service)
        if semaphore is None:
            semaphore = asyncio.Semaphore(self._default_limit)
            self._semaphores[service] = semaphore
        await semaphore.acquire()
        try:
            yield
        finally:
            semaphore.release()
