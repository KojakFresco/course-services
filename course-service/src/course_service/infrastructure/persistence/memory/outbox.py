import asyncio
from contextvars import ContextVar

from course_service.application.ports import (
    OutboxMessage,
    OutboxPort,
)


class InMemoryOutbox(OutboxPort):
    def __init__(self) -> None:
        self._messages: list[OutboxMessage] = []
        self._lock = asyncio.Lock()
        self._next_id = 1
        self._transaction_messages: ContextVar[list[OutboxMessage] | None] = ContextVar(
            "outbox_transaction_messages", default=None
        )

    async def begin(self) -> None:
        if self._transaction_messages.get() is not None:
            raise RuntimeError("Outbox transaction already active")
        self._transaction_messages.set([])

    async def commit(self) -> None:
        transaction_messages = self._transaction_messages.get()
        if transaction_messages is None:
            raise RuntimeError("Outbox transaction is not active")
        async with self._lock:
            self._messages.extend(transaction_messages)
        self._transaction_messages.set(None)

    async def rollback(self) -> None:
        if self._transaction_messages.get() is None:
            raise RuntimeError("Outbox transaction is not active")
        self._transaction_messages.set(None)

    async def add(self, topic: str, payload: dict[str, object]) -> None:
        async with self._lock:
            message = OutboxMessage(self._next_id, topic, payload)
            transaction_messages = self._transaction_messages.get()
            if transaction_messages is not None:
                transaction_messages.append(message)
            else:
                self._messages.append(message)
            self._next_id += 1

    async def pending(self) -> list[OutboxMessage]:
        async with self._lock:
            return [message for message in self._messages if not message.published]

    async def mark_published(self, message_id: int) -> None:
        async with self._lock:
            self._messages = [
                OutboxMessage(message.id, message.topic, message.payload, True)
                if message.id == message_id
                else message
                for message in self._messages
            ]
