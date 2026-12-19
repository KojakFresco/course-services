import os
from collections.abc import Callable
from uuid import uuid4

import pytest

from tests.system.conftest import ExternalServiceClient

pytestmark = [
    pytest.mark.system,
    pytest.mark.skipif(
        os.getenv("RUN_SYSTEM_TESTS") != "1",
        reason="Set RUN_SYSTEM_TESTS=1 to test a running Course Service",
    ),
]


def test_service_is_healthy(service_client: ExternalServiceClient) -> None:
    response = service_client.request("GET", "/service")

    assert response.status_code == 200
    assert response.body == {"healthy": True}


def test_openapi_is_available(service_client: ExternalServiceClient) -> None:
    response = service_client.request("GET", "/openapi.json")

    assert response.status_code == 200
    assert response.body["openapi"] == "3.1.0"
    paths = response.body.get("paths")
    assert isinstance(paths, dict)
    assert "/api/v1/courses/" in paths


def test_course_assignment_submission_workflow(
    service_client: ExternalServiceClient,
    auth_headers: Callable[[str], dict[str, str]],
) -> None:
    course_response = service_client.request(
        "POST",
        "/api/v1/courses/",
        body={
            "title": f"System test course {uuid4()}",
            "description": "Created by the deployed-service test.",
            "teacher_id": str(uuid4()),
            "status": "ACTIVE",
        },
        headers={
            **auth_headers("admin"),
            "Idempotency-Key": str(uuid4()),
        },
    )
    assert course_response.status_code == 201
    course_id = course_response.body["id"]
    assert isinstance(course_id, str)

    assignment_response = service_client.request(
        "POST",
        "/api/v1/assignments/",
        body={
            "title": "System test assignment",
            "description": "Created by the deployed-service test.",
            "course_id": course_id,
            "attempts_limit": 3,
            "date_start": "2026-01-01",
            "date_end": "2027-01-01",
        },
        headers={
            **auth_headers("admin"),
            "Idempotency-Key": str(uuid4()),
        },
    )
    assert assignment_response.status_code == 201
    assignment_id = assignment_response.body["id"]
    assert isinstance(assignment_id, str)

    submission_response = service_client.request(
        "POST",
        "/api/v1/submissions/",
        body={
            "assignment_id": assignment_id,
            "student_id": str(uuid4()),
            "repository_url": "https://github.com/example/system-test",
        },
        headers={
            **auth_headers("student"),
            "Idempotency-Key": str(uuid4()),
        },
    )

    assert submission_response.status_code == 201
    assert submission_response.body["assignment_id"] == assignment_id
    assert submission_response.body["status"] == "SUBMITTED"
