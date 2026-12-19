import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration


def test_rate_limit_is_per_ip(app: FastAPI, app_client: TestClient) -> None:
    app.state.settings = app.state.settings.model_copy(
        update={"rate_limit_requests": 100, "rate_limit_window_seconds": 86400}
    )
    for _ in range(100):
        response = app_client.get("/service/")
        assert response.status_code == 200

    limited_response = app_client.get("/service/")
    assert limited_response.status_code == 429
    assert "Retry-After" in limited_response.headers

    other_ip_client = TestClient(
        app,
        client=("192.0.2.1", 50000),
    )
    other_ip_response = other_ip_client.get("/service/")
    assert other_ip_response.status_code == 200
