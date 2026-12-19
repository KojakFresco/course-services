import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import jwt
import pytest


@dataclass(frozen=True)
class HttpResponse:
    status_code: int
    headers: dict[str, str]
    body: dict[str, object]


@dataclass(frozen=True)
class ExternalServiceClient:
    base_url: str

    def request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, object] | None = None,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        request_headers = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
        request = Request(
            f"{self.base_url.rstrip('/')}/{path.lstrip('/')}",
            data=data,
            headers=request_headers,
            method=method,
        )
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as error:
            response = error
        with response:
            response_body = response.read()
            return HttpResponse(
                status_code=response.status,
                headers=dict(response.headers.items()),
                body=json.loads(response_body) if response_body else {},
            )


pytestmark = [
    pytest.mark.system,
    pytest.mark.skipif(
        os.getenv("RUN_SYSTEM_TESTS") != "1",
        reason="Set RUN_SYSTEM_TESTS=1 to test a running Course Service",
    ),
]


@pytest.fixture
def service_client() -> ExternalServiceClient:
    return ExternalServiceClient(
        os.getenv("COURSE_SERVICE_BASE_URL", "http://localhost:8000")
    )


@pytest.fixture
def auth_headers() -> Callable[[str], dict[str, str]]:
    secret = os.getenv("COURSE_SERVICE_TEST_JWT_SECRET")
    if not secret:
        pytest.fail(
            "COURSE_SERVICE_TEST_JWT_SECRET is required when RUN_SYSTEM_TESTS=1"
        )

    def create(role: str) -> dict[str, str]:
        token = jwt.encode(
            {
                "sub": f"system-test-{role}",
                "role": role,
                "exp": datetime.now(UTC) + timedelta(minutes=5),
            },
            secret,
            algorithm="HS256",
        )
        return {"Authorization": f"Bearer {token}"}

    return create
