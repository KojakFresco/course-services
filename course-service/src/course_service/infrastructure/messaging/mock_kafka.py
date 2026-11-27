from dataclasses import dataclass

from course_service.application.message_contracts import (
    CHECKS_COMMAND_TOPIC,
    SIMILARITY_COMMAND_TOPIC,
)

CHECKS_EVENTS_TOPIC = "checks.events"
SIMILARITY_EVENTS_TOPIC = "similarity.events"

__all__ = [
    "CHECKS_COMMAND_TOPIC",
    "CHECKS_EVENTS_TOPIC",
    "SIMILARITY_COMMAND_TOPIC",
    "SIMILARITY_EVENTS_TOPIC",
    "MockKafkaPublisher",
    "PublishedMessage",
]


@dataclass(frozen=True)
class PublishedMessage:
    topic: str
    payload: dict[str, object]


class MockKafkaPublisher:
    """In-memory Kafka adapter used by tests and the lab architecture."""

    def __init__(self) -> None:
        self.messages: list[PublishedMessage] = []

    async def publish(self, topic: str, payload: dict[str, object]) -> None:
        self.messages.append(PublishedMessage(topic=topic, payload=payload))
