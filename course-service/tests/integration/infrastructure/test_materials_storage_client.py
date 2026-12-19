import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID

import aiohttp
import pytest
from aiohttp import web
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from course_service.application.errors import (
    PermanentIntegrationRequestError,
    RetryableIntegrationRequestError,
)
from course_service.application.models.materials import MaterialsImportReceipt
from course_service.application.ports import MaterialsStoragePort
from course_service.core.config import AppSettings, MaterialsStorageSettings, Settings
from course_service.infrastructure.http.materials_storage import (
    MaterialsStorageConfigurationError,
    MaterialsStorageHttpClient,
    MaterialsStorageInvalidResponseError,
    MaterialsStorageStatusError,
    MaterialsStorageTimeoutError,
    MaterialsStorageTransportError,
)
from course_service.web.app import create_app

pytestmark = pytest.mark.integration

_IMPORT_PATH = "/api/v1/materials/import"
_TOKEN = "test-token-must-not-leak"


@asynccontextmanager
async def _serve(
    handler: Callable[[web.Request], Awaitable[web.StreamResponse]],
) -> AsyncIterator[str]:
    application = web.Application()
    application.router.add_post(_IMPORT_PATH, handler)
    runner = web.AppRunner(application)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    server = cast(asyncio.Server, site._server)
    sockets = server.sockets
    assert sockets is not None
    port = sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


def _client(
    base_url: str,
    *,
    connect_timeout: float = 2,
    sock_read_timeout: float = 5,
    total_timeout: float = 8,
    connection_limit: int = 100,
    connection_limit_per_host: int = 20,
) -> MaterialsStorageHttpClient:
    return MaterialsStorageHttpClient(
        base_url=base_url,
        bearer_token=SecretStr(_TOKEN),
        connect_timeout=connect_timeout,
        sock_read_timeout=sock_read_timeout,
        total_timeout=total_timeout,
        connection_limit=connection_limit,
        connection_limit_per_host=connection_limit_per_host,
    )


async def _import(client: MaterialsStorageHttpClient) -> MaterialsImportReceipt:
    return await client.import_materials(
        "https://example.com/course-materials.zip",
        UUID("0190c019-8e10-7d60-a10c-2b8d4eb673a1"),
        UUID("0190c019-8e10-7d60-a10c-2b8d4eb673a2"),
        "request-key-123",
    )


@pytest.mark.asyncio
async def test_import_sends_contract_headers_and_string_uuids() -> None:
    received: dict[str, object] = {}

    async def handler(request: web.Request) -> web.Response:
        received["path"] = request.path
        received["headers"] = dict(request.headers)
        received["json"] = await request.json()
        return web.json_response(
            {"id": "materials-job-123", "status": "processing"}, status=202
        )

    async with _serve(handler) as base_url:
        client = _client(base_url)
        await client.start()
        try:
            assert isinstance(client, MaterialsStoragePort)
            receipt = await _import(client)
        finally:
            await client.close()

    assert receipt.id == "materials-job-123"
    assert receipt.status == "processing"
    assert received["path"] == _IMPORT_PATH
    headers = received["headers"]
    assert isinstance(headers, dict)
    assert headers["Authorization"] == f"Bearer {_TOKEN}"
    assert headers["Idempotency-Key"] == "request-key-123"
    assert received["json"] == {
        "url": "https://example.com/course-materials.zip",
        "course_id": "0190c019-8e10-7d60-a10c-2b8d4eb673a1",
        "assignment_id": "0190c019-8e10-7d60-a10c-2b8d4eb673a2",
    }


@pytest.mark.asyncio
async def test_unexpected_http_status_is_rejected_without_leaking_token() -> None:
    async def handler(request: web.Request) -> web.Response:
        return web.json_response({"message": "not accepted"}, status=200)

    async with _serve(handler) as base_url:
        client = _client(base_url)
        await client.start()
        try:
            with pytest.raises(MaterialsStorageStatusError) as error:
                await _import(client)
        finally:
            await client.close()

    assert error.value.status_code == 200
    assert _TOKEN not in str(error.value)
    assert isinstance(error.value, PermanentIntegrationRequestError)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_code", "error_type"),
    [
        (408, RetryableIntegrationRequestError),
        (429, RetryableIntegrationRequestError),
        (500, RetryableIntegrationRequestError),
        (503, RetryableIntegrationRequestError),
        (400, PermanentIntegrationRequestError),
        (404, PermanentIntegrationRequestError),
    ],
)
async def test_http_statuses_map_to_application_retry_categories(
    status_code: int,
    error_type: type[Exception],
) -> None:
    async def handler(request: web.Request) -> web.Response:
        return web.json_response({"message": "error"}, status=status_code)

    async with _serve(handler) as base_url:
        client = _client(base_url)
        await client.start()
        try:
            with pytest.raises(error_type) as error:
                await _import(client)
        finally:
            await client.close()

    assert getattr(error.value, "status_code", None) == status_code


@pytest.mark.asyncio
async def test_http_429_is_retryable_and_respects_retry_after() -> None:
    async def handler(request: web.Request) -> web.Response:
        return web.json_response(
            {"error": "rate limited"},
            status=429,
            headers={"Retry-After": "30"},
        )

    async with _serve(handler) as base_url:
        client = _client(base_url)
        await client.start()
        started = datetime.now(UTC)
        try:
            with pytest.raises(RetryableIntegrationRequestError) as error:
                await _import(client)
        finally:
            await client.close()

    assert error.value.status_code == 429
    assert error.value.retry_after_at is not None
    assert error.value.retry_after_at >= started + timedelta(seconds=29)


@pytest.mark.asyncio
async def test_invalid_json_and_invalid_receipt_are_rejected() -> None:
    async def invalid_json(request: web.Request) -> web.Response:
        return web.Response(
            text="not-json", content_type="application/json", status=202
        )

    async with _serve(invalid_json) as base_url:
        client = _client(base_url)
        await client.start()
        try:
            with pytest.raises(MaterialsStorageInvalidResponseError):
                await _import(client)
        finally:
            await client.close()

    async def invalid_shape(request: web.Request) -> web.Response:
        return web.json_response({"id": "", "status": "completed"}, status=202)

    async with _serve(invalid_shape) as base_url:
        client = _client(base_url)
        await client.start()
        try:
            with pytest.raises(MaterialsStorageInvalidResponseError):
                await _import(client)
        finally:
            await client.close()


@pytest.mark.asyncio
async def test_read_timeout_is_mapped_to_infrastructure_timeout() -> None:
    async def handler(request: web.Request) -> web.Response:
        await asyncio.sleep(0.1)
        return web.json_response({"id": "job", "status": "processing"}, status=202)

    async with _serve(handler) as base_url:
        client = _client(base_url, sock_read_timeout=0.02, total_timeout=0.5)
        await client.start()
        try:
            with pytest.raises(MaterialsStorageTimeoutError):
                await _import(client)
        finally:
            await client.close()


@pytest.mark.asyncio
async def test_connection_pool_timeout_is_mapped_to_infrastructure_timeout() -> None:
    request_started = asyncio.Event()
    release_request = asyncio.Event()

    async def handler(request: web.Request) -> web.Response:
        request_started.set()
        await release_request.wait()
        return web.json_response({"id": "job", "status": "processing"}, status=202)

    async with _serve(handler) as base_url:
        client = _client(
            base_url,
            connect_timeout=1,
            total_timeout=2,
            connection_limit=1,
            connection_limit_per_host=1,
        )
        await client.start()
        first_request = asyncio.create_task(_import(client))
        try:
            await asyncio.wait_for(request_started.wait(), timeout=1)
            with pytest.raises(MaterialsStorageTimeoutError):
                await _import(client)
        finally:
            release_request.set()
            await first_request
            await client.close()


@pytest.mark.asyncio
async def test_connection_error_is_mapped_without_leaking_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail_request(
        session: aiohttp.ClientSession, *args: Any, **kwargs: Any
    ) -> Any:
        raise aiohttp.ClientConnectionError("network unavailable")

    monkeypatch.setattr(aiohttp.ClientSession, "_request", fail_request)
    client = _client("http://materials-storage.invalid")
    await client.start()
    try:
        with pytest.raises(MaterialsStorageTransportError) as error:
            await _import(client)
    finally:
        await client.close()
    assert _TOKEN not in str(error.value)


@pytest.mark.asyncio
async def test_dropped_connection_is_mapped_to_transport_error() -> None:
    async def disconnected(request: web.Request) -> web.StreamResponse:
        response = web.StreamResponse(
            status=202,
            headers={"Content-Type": "application/json", "Content-Length": "100"},
        )
        await response.prepare(request)
        await response.write(b'{"id":')
        assert request.transport is not None
        request.transport.close()
        return response

    async with _serve(disconnected) as base_url:
        client = _client(base_url)
        await client.start()
        try:
            with pytest.raises(MaterialsStorageTransportError):
                await _import(client)
        finally:
            await client.close()


@pytest.mark.asyncio
async def test_client_session_reuse_settings_and_close() -> None:
    async def handler(request: web.Request) -> web.Response:
        return web.json_response({"id": "job", "status": "processing"}, status=202)

    async with _serve(handler) as base_url:
        client = _client(
            base_url,
            connect_timeout=2,
            sock_read_timeout=5,
            total_timeout=8,
            connection_limit=13,
            connection_limit_per_host=7,
        )
        await client.start()
        session = client.session
        assert session.timeout.connect == 2
        assert session.timeout.sock_read == 5
        assert session.timeout.total == 8
        assert session.connector is not None
        assert session.connector.limit == 13
        assert session.connector.limit_per_host == 7
        await _import(client)
        await _import(client)
        assert client.session is session
        await client.close()
        assert session.closed


@pytest.mark.asyncio
async def test_import_requires_configured_bearer_token() -> None:
    client = MaterialsStorageHttpClient(
        base_url="http://materials-storage:8000",
        bearer_token=SecretStr(""),
    )
    with pytest.raises(MaterialsStorageConfigurationError) as error:
        await _import(client)
    assert _TOKEN not in str(error.value)


def test_application_lifecycle_starts_and_closes_materials_session(
    settings: Settings,
) -> None:
    application: FastAPI = create_app(settings, ())
    materials_client = application.state.application.materials_storage
    dispatcher = application.state.application.integration_request_dispatcher

    with TestClient(application):
        assert materials_client.session.closed is False
        assert dispatcher.is_running

    assert materials_client._session is not None
    assert materials_client._session.closed is True
    assert not dispatcher.is_running


@pytest.mark.asyncio
async def test_settings_expose_materials_storage_environment_defaults() -> None:
    settings = Settings(
        app=AppSettings(_env_file=None),
        database_url="sqlite+aiosqlite:///:memory:",
        redis_url="redis://localhost:6379/0",
        jwt_secret=SecretStr("course-service-integration-test-secret"),
        materials_storage=MaterialsStorageSettings(
            base_url="http://localhost:8000",
            bearer_token=SecretStr("configured"),
        ),
        _env_file=None,
    )
    assert settings.materials_storage.connect_timeout == 2
    assert settings.materials_storage.sock_read_timeout == 5
    assert settings.materials_storage.total_timeout == 8
    assert settings.materials_storage.connection_limit > 0
    assert settings.materials_storage.connection_limit_per_host > 0
    assert "configured" not in repr(settings)


def test_materials_storage_settings_read_from_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MATERIALS_STORAGE__BASE_URL", "https://materials.example")
    monkeypatch.setenv("MATERIALS_STORAGE__BEARER_TOKEN", "environment-token")
    settings = Settings(
        app=AppSettings(_env_file=None),
        database_url="sqlite+aiosqlite:///:memory:",
        redis_url="redis://localhost:6379/0",
        jwt_secret=SecretStr("course-service-integration-test-secret"),
        _env_file=None,
    )
    assert settings.materials_storage.base_url == "https://materials.example"
    assert (
        settings.materials_storage.bearer_token.get_secret_value()
        == "environment-token"
    )
