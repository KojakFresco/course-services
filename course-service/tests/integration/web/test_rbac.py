from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from course_service.web.security import UserRole

pytestmark = pytest.mark.integration

COURSE = {
    "title": "RBAC integration test course",
    "description": "A course used to verify role-based access to Course Service APIs.",
    "teacher_id": "11111111-1111-1111-1111-111111111111",
    "status": "ACTIVE",
}
ASSIGNMENT = {
    "title": "RBAC integration test assignment",
    "description": "An assignment used to verify role-based access.",
    "attempts_limit": 3,
    "date_start": "2026-10-01",
    "date_end": "2026-10-20",
}
SUBMISSION = {
    "student_id": "77777777-7777-7777-7777-777777777777",
    "repository_url": "https://github.com/student/rbac-test",
}
REVIEW = {
    "type": "manual",
    "feedback": "Reviewed in the RBAC integration test.",
    "mark": 9.5,
    "status": "PASSED",
}


def _create_course(client: TestClient) -> str:
    response = client.post(
        "/api/v1/courses/",
        json=COURSE,
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 201
    course_id = response.json().get("id")
    assert isinstance(course_id, str)
    return course_id


def _create_assignment(client: TestClient, course_id: str) -> str:
    response = client.post(
        "/api/v1/assignments/",
        json={**ASSIGNMENT, "course_id": course_id},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 201
    assignment_id = response.json().get("id")
    assert isinstance(assignment_id, str)
    return assignment_id


def _create_submission(client: TestClient, assignment_id: str) -> str:
    response = client.post(
        "/api/v1/submissions/",
        json={**SUBMISSION, "assignment_id": assignment_id},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 201
    submission_id = response.json().get("id")
    assert isinstance(submission_id, str)
    return submission_id


def test_missing_and_invalid_tokens_are_rejected(app: FastAPI) -> None:
    with TestClient(app) as client:
        missing_token = client.get("/api/v1/courses/")
        invalid_token = client.get(
            "/api/v1/courses/",
            headers={"Authorization": "Bearer invalid-token"},
        )

    assert missing_token.status_code == 401
    assert invalid_token.status_code == 401


@pytest.mark.parametrize(
    "role",
    tuple(UserRole),
)
def test_api_access_matches_role_permissions(
    app: FastAPI,
    app_client: TestClient,
    create_access_token: Callable[[UserRole], str],
    role: UserRole,
) -> None:
    course_id = _create_course(app_client)
    assignment_id = _create_assignment(app_client, course_id)
    submission_id = _create_submission(app_client, assignment_id)
    review_response = app_client.post(
        f"/api/v1/submissions/{submission_id}/review/",
        json=REVIEW,
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert review_response.status_code == 201
    review_submission_id = _create_submission(app_client, assignment_id)

    disposable_course_id = _create_course(app_client)
    disposable_assignment_id = _create_assignment(app_client, course_id)

    course_id_value = UUID(course_id)
    assignment_id_value = UUID(assignment_id)
    submission_id_value = UUID(submission_id)
    review_submission_id_value = UUID(review_submission_id)
    disposable_course_id_value = UUID(disposable_course_id)
    disposable_assignment_id_value = UUID(disposable_assignment_id)

    all_roles = set(UserRole)
    admin_professor = {UserRole.ADMIN, UserRole.PROFESSOR}
    admin_student = {UserRole.ADMIN, UserRole.STUDENT}
    requests: tuple[tuple[str, str, set[UserRole], int, dict[str, Any]], ...] = (
        ("GET", "/api/v1/courses/", all_roles, 200, {}),
        ("GET", f"/api/v1/courses/{course_id_value}", all_roles, 200, {}),
        (
            "POST",
            "/api/v1/courses/",
            {UserRole.ADMIN},
            201,
            {"json": COURSE, "headers": {"Idempotency-Key": str(uuid4())}},
        ),
        (
            "POST",
            "/api/v1/assignments/",
            admin_professor,
            201,
            {
                "json": {**ASSIGNMENT, "course_id": course_id},
                "headers": {"Idempotency-Key": str(uuid4())},
            },
        ),
        (
            "POST",
            "/api/v1/submissions/",
            admin_student,
            201,
            {
                "json": {**SUBMISSION, "assignment_id": assignment_id},
                "headers": {"Idempotency-Key": str(uuid4())},
            },
        ),
        (
            "POST",
            f"/api/v1/submissions/{review_submission_id_value}/review/",
            admin_professor,
            201,
            {"json": REVIEW, "headers": {"Idempotency-Key": str(uuid4())}},
        ),
        (
            "PATCH",
            f"/api/v1/courses/{course_id_value}",
            admin_professor,
            200,
            {"json": {"status": "CLOSED"}},
        ),
        (
            "DELETE",
            f"/api/v1/courses/{disposable_course_id_value}",
            {UserRole.ADMIN},
            204,
            {},
        ),
        ("GET", "/api/v1/assignments/", all_roles, 200, {}),
        (
            "GET",
            f"/api/v1/assignments/{assignment_id_value}",
            all_roles,
            200,
            {},
        ),
        (
            "PATCH",
            f"/api/v1/assignments/{assignment_id_value}",
            admin_professor,
            200,
            {"json": {"title": "Updated RBAC assignment"}},
        ),
        (
            "DELETE",
            f"/api/v1/assignments/{disposable_assignment_id_value}",
            admin_professor,
            204,
            {},
        ),
        (
            "GET",
            f"/api/v1/submissions/{submission_id_value}",
            all_roles,
            200,
            {},
        ),
        (
            "GET",
            f"/api/v1/submissions/{submission_id_value}/artifacts",
            all_roles,
            200,
            {},
        ),
        (
            "GET",
            f"/api/v1/submissions/{submission_id_value}/review/",
            all_roles,
            200,
            {},
        ),
        (
            "PATCH",
            f"/api/v1/submissions/{submission_id_value}/review/",
            admin_professor,
            200,
            {"json": {"mark": 10}},
        ),
    )

    app_client.headers["Authorization"] = f"Bearer {create_access_token(role)}"
    for method, path, permitted_roles, success_status, kwargs in requests:
        request_kwargs = dict(kwargs)
        headers = dict(request_kwargs.get("headers", {}))
        headers["Authorization"] = app_client.headers["Authorization"]
        request_kwargs["headers"] = headers
        response = getattr(app_client, method.lower())(path, **request_kwargs)
        expected_status = success_status if role in permitted_roles else 403
        assert response.status_code == expected_status, (
            f"{role.value} {method} {path}: expected {expected_status}, "
            f"got {response.status_code}: {response.text}"
        )
