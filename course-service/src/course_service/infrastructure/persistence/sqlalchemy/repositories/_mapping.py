from datetime import UTC, datetime


def _as_aware(value: datetime) -> datetime:
    if value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value
