import asyncio
from typing import Self

from course_service.application.ports import (
    AssignmentRepositoryPort,
    CourseRepositoryPort,
    IdempotencyRepositoryPort,
    OutboxPort,
    ReviewRepositoryPort,
    SubmissionRepositoryPort,
)
from course_service.infrastructure.persistence.memory.repositories import (
    AssignmentRepository,
    CourseRepository,
    IdempotencyRepository,
    ReviewRepository,
    SubmissionRepository,
)
from course_service.infrastructure.persistence.memory.store import (
    InMemoryStore,
    StoreSnapshot,
)


class InMemoryUnitOfWork:
    def __init__(self, store: InMemoryStore, outbox: OutboxPort) -> None:
        self._store = store
        self._outbox = outbox
        self._lock = asyncio.Lock()
        self._store_snapshot: StoreSnapshot | None = None
        self._courses = CourseRepository(store)
        self._assignments = AssignmentRepository(store)
        self._submissions = SubmissionRepository(store)
        self._reviews = ReviewRepository(store, self._submissions)
        self._idempotency = IdempotencyRepository(store)

    @property
    def courses(self) -> CourseRepositoryPort:
        return self._courses

    @property
    def assignments(self) -> AssignmentRepositoryPort:
        return self._assignments

    @property
    def submissions(self) -> SubmissionRepositoryPort:
        return self._submissions

    @property
    def reviews(self) -> ReviewRepositoryPort:
        return self._reviews

    @property
    def idempotency(self) -> IdempotencyRepositoryPort:
        return self._idempotency

    async def __aenter__(self) -> Self:
        await self._lock.acquire()
        try:
            self._store_snapshot = self._store.snapshot()
        except BaseException:
            self._store_snapshot = None
            self._lock.release()
            raise
        return self

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        try:
            if exc_type is not None:
                if self._store_snapshot is not None:
                    self._store.restore(self._store_snapshot)
        finally:
            self._store_snapshot = None
            self._lock.release()
