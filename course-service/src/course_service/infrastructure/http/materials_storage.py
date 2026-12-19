import json
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from uuid import UUID

import aiohttp
from pydantic import SecretStr

from course_service.application.errors import (
    PermanentIntegrationRequestError,
    RetryableIntegrationRequestError,
)
from course_service.application.models.materials import MaterialsImportReceipt
from course_service.application.ports import MaterialsStoragePort


class MaterialsStorageTimeoutError(RetryableIntegrationRequestError):
    """Materials Storage did not respond before the configured timeout."""


class MaterialsStorageTransportError(RetryableIntegrationRequestError):
    """A network error prevented communication with Materials Storage."""


class MaterialsStorageStatusError(PermanentIntegrationRequestError):
    def __init__(self, status_code: int) -> None:
        super().__init__(
            f"Materials Storage returned unexpected HTTP status {status_code}",
            status_code=status_code,
        )


class MaterialsStorageInvalidResponseError(RetryableIntegrationRequestError):
    """Materials Storage returned a body that did not match its contract."""


class MaterialsStorageConfigurationError(PermanentIntegrationRequestError):
    """Required Materials Storage configuration is missing."""


class MaterialsStorageHttpClient(MaterialsStoragePort):
    """Persistently connected ACL adapter; concurrent calls share one session."""

    def __init__(
        self,
        *,
        base_url: str,
        bearer_token: SecretStr,
        connect_timeout: float = 2.0,
        sock_read_timeout: float = 5.0,
        total_timeout: float = 8.0,
        connection_limit: int = 100,
        connection_limit_per_host: int = 20,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._bearer_token = bearer_token
        self._timeout = aiohttp.ClientTimeout(
            connect=connect_timeout,
            sock_read=sock_read_timeout,
            total=total_timeout,
        )
        self._connection_limit = connection_limit
        self._connection_limit_per_host = connection_limit_per_host
        self._session: aiohttp.ClientSession | None = None

    @property
    def session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            raise RuntimeError("Materials Storage client is not started")
        return self._session

    async def start(self) -> None:
        if self._session is not None and not self._session.closed:
            return

        connector = aiohttp.TCPConnector(
            limit=self._connection_limit,
            limit_per_host=self._connection_limit_per_host,
        )
        self._session = aiohttp.ClientSession(
            connector=connector,
            timeout=self._timeout,
        )

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()

    async def import_materials(
        self,
        source_url: str,
        course_id: UUID,
        assignment_id: UUID,
        idempotency_key: str,
    ) -> MaterialsImportReceipt:
        token = self._bearer_token.get_secret_value()
        if not token:
            raise MaterialsStorageConfigurationError(
                "Materials Storage bearer token is not configured"
            )

        headers = {
            "Authorization": f"Bearer {token}",
            "Idempotency-Key": idempotency_key,
        }
        payload = {
            "url": source_url,
            "course_id": str(course_id),
            "assignment_id": str(assignment_id),
        }

        try:
            async with self.session.post(
                f"{self._base_url}/api/v1/materials/import",
                json=payload,
                headers=headers,
            ) as response:
                if response.status != 202:
                    retry_after_at = self._retry_after_at(
                        response.headers.get("Retry-After")
                    )
                    if response.status in (408, 429) or 500 <= response.status <= 599:
                        raise RetryableIntegrationRequestError(
                            f"Materials Storage returned retryable HTTP status {response.status}",
                            retry_after_at=retry_after_at,
                            status_code=response.status,
                        )
                    raise MaterialsStorageStatusError(response.status)

                try:
                    body = await response.json()
                except (
                    aiohttp.ContentTypeError,
                    json.JSONDecodeError,
                    UnicodeDecodeError,
                ) as exc:
                    raise MaterialsStorageInvalidResponseError(
                        "Materials Storage returned an invalid JSON response"
                    ) from exc

                if (
                    not isinstance(body, dict)
                    or not isinstance(body.get("id"), str)
                    or not body["id"].strip()
                    or body.get("status") != "processing"
                ):
                    raise MaterialsStorageInvalidResponseError(
                        "Materials Storage returned an invalid import receipt"
                    )

                return MaterialsImportReceipt(id=body["id"], status="processing")
        except TimeoutError as exc:
            raise MaterialsStorageTimeoutError(
                "Materials Storage request timed out"
            ) from exc
        except aiohttp.ClientError as exc:
            raise MaterialsStorageTransportError(
                "Materials Storage request failed due to a network error"
            ) from exc

    @staticmethod
    def _retry_after_at(value: str | None) -> datetime | None:
        if value is None:
            return None
        try:
            seconds = float(value)
        except ValueError:
            try:
                retry_after = parsedate_to_datetime(value)
            except (TypeError, ValueError, OverflowError):
                return None
            if retry_after.tzinfo is None:
                retry_after = retry_after.replace(tzinfo=UTC)
            return retry_after.astimezone(UTC)

        return datetime.now(UTC) + timedelta(seconds=max(0.0, seconds))
