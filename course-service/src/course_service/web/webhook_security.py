import hashlib
import hmac
import re
import time
from collections.abc import Mapping
from uuid import UUID

from pydantic import SecretStr


class WebhookAuthenticationError(Exception):
    pass


def verify_webhook_headers(
    *,
    headers: Mapping[str, str],
    raw_body: bytes,
    secret: SecretStr,
    timestamp_tolerance_seconds: int,
    now: float | None = None,
) -> UUID:
    timestamp = headers.get("X-Webhook-Timestamp")
    event_id = headers.get("X-Webhook-Event-Id")
    signature = headers.get("X-Webhook-Signature")
    if not timestamp or not event_id or not signature:
        raise WebhookAuthenticationError

    try:
        timestamp_seconds = int(timestamp)
        header_event_id = UUID(event_id)
        timestamp_bytes = timestamp.encode("ascii")
    except (ValueError, UnicodeEncodeError):
        raise WebhookAuthenticationError from None

    current_time = time.time() if now is None else now
    if abs(current_time - timestamp_seconds) > timestamp_tolerance_seconds:
        raise WebhookAuthenticationError

    if re.fullmatch(r"sha256=[0-9a-f]{64}", signature) is None:
        raise WebhookAuthenticationError

    secret_value = secret.get_secret_value()
    if not secret_value:
        raise WebhookAuthenticationError
    digest = hmac.new(
        secret_value.encode("utf-8"),
        timestamp_bytes + b"." + raw_body,
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(f"sha256={digest}", signature):
        raise WebhookAuthenticationError
    return header_event_id
