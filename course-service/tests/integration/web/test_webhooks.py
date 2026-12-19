import asyncio
import hashlib
import hmac
import json
import time
from collections.abc import Mapping
from datetime import UTC, date, datetime
from typing import cast
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from course_service.application.errors import WebhookResultNotApplicableError
from course_service.application.models.webhook_events import (
    ArtifactsReadyEvent,
    MaterialsProcessingCompletedEvent,
    MaterialsProcessingFailedEvent,
)
from course_service.application.services.webhook_events import WebhookEventService
from course_service.domain import (
    ArtifactsProcessingStatus,
    CourseStatus,
    MaterialsProcessingStatus,
    SubmissionStatus,
)
from course_service.infrastructure.persistence.sqlalchemy.models.assignments import (
    AssignmentModel,
)
from course_service.infrastructure.persistence.sqlalchemy.models.courses import (
    CourseModel,
)
from course_service.infrastructure.persistence.sqlalchemy.models.processed_webhooks import (
    ProcessedWebhookModel,
)
from course_service.infrastructure.persistence.sqlalchemy.models.submissions import (
    SubmissionModel,
)
from course_service.infrastructure.persistence.sqlalchemy.repositories.assignments import (
    AssignmentRepository,
)
from course_service.infrastructure.persistence.sqlalchemy.unit_of_work import UnitOfWork

MATERIALS_SECRET = "materials webhook signing secret"
ARTIFACTS_SECRET = "artifacts webhook signing secret"
COURSE = {
    "title": "Webhook integration test course",
    "description": "Course used by webhook integration tests for event processing.",
    "teacher_id": "11111111-1111-1111-1111-111111111111",
    "status": "ACTIVE",
}
ASSIGNMENT = {
    "title": "Webhook integration assignment",
    "description": "Assignment used by webhook integration tests for event processing.",
    "attempts_limit": 3,
    "date_start": "2026-10-01",
    "date_end": "2026-10-20",
}


def _configure_secrets(app: FastAPI) -> None:
    application = app.state.application
    application.settings = application.settings.model_copy(
        update={
            "materials_storage": application.settings.materials_storage.model_copy(
                update={"webhook_secret": SecretStr(MATERIALS_SECRET)}
            ),
            "artifacts_storage_webhook_secret": SecretStr(ARTIFACTS_SECRET),
        }
    )


def _create_assignment(client: TestClient, *, materials_url: str | None = None) -> str:
    course = client.post(
        "/api/v1/courses/",
        json=COURSE,
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert course.status_code == 201
    assignment = client.post(
        "/api/v1/assignments/",
        json={
            **ASSIGNMENT,
            "course_id": course.json()["id"],
            "materials_url": materials_url,
        },
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert assignment.status_code == 201
    return str(assignment.json()["id"])


def _create_submission(client: TestClient, assignment_id: str) -> str:
    response = client.post(
        "/api/v1/submissions/",
        json={
            "assignment_id": assignment_id,
            "student_id": "77777777-7777-7777-7777-777777777777",
            "repository_url": "https://github.com/student/webhook-test",
        },
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 201
    return str(response.json()["id"])


def _signed_headers(
    payload: Mapping[str, object],
    *,
    secret: str,
    timestamp: str | None = None,
    header_event_id: str | None = None,
) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    signed_timestamp = timestamp or str(int(time.time()))
    signature = hmac.new(
        secret.encode("utf-8"),
        signed_timestamp.encode("ascii") + b"." + body,
        hashlib.sha256,
    ).hexdigest()
    return body, {
        "X-Webhook-Timestamp": signed_timestamp,
        "X-Webhook-Event-Id": header_event_id or str(payload["event_id"]),
        "X-Webhook-Signature": f"sha256={signature}",
        "Content-Type": "application/json",
    }


def _materials_completed(
    assignment_id: str, *, event_id: str | None = None
) -> dict[str, object]:
    return {
        "event_id": event_id or str(uuid4()),
        "event_type": "materials.processing.completed",
        "occurred_at": "2026-12-14T12:00:00Z",
        "assignment_id": assignment_id,
        "material_id": str(uuid4()),
        "material_storage_url": "https://materials.example/storage/one.zip",
    }


def test_materials_completed_and_duplicate_delivery_are_idempotent(
    app_client: TestClient,
) -> None:
    _configure_secrets(cast(FastAPI, app_client.app))
    assignment_id = _create_assignment(
        app_client, materials_url="https://materials.example/input.zip"
    )
    payload = _materials_completed(assignment_id)
    body, headers = _signed_headers(payload, secret=MATERIALS_SECRET)

    first = app_client.post("/api/v1/webhooks/materials", content=body, headers=headers)
    duplicate_payload = {
        **payload,
        "material_storage_url": "https://materials.example/changed.zip",
    }
    duplicate_body, duplicate_headers = _signed_headers(
        duplicate_payload, secret=MATERIALS_SECRET
    )
    duplicate = app_client.post(
        "/api/v1/webhooks/materials", content=duplicate_body, headers=duplicate_headers
    )

    assert first.status_code == duplicate.status_code == 200
    assert first.json() == {"status": "processed"}
    assert duplicate.json() == {"status": "duplicate"}
    updated = app_client.get(f"/api/v1/assignments/{assignment_id}").json()
    assert updated["material_storage_url"] == payload["material_storage_url"]
    assert updated["material_processing_status"] == "completed"
    assert updated["material_processing_error"] is None


def test_materials_failed_records_processing_error(app_client: TestClient) -> None:
    _configure_secrets(cast(FastAPI, app_client.app))
    assignment_id = _create_assignment(
        app_client, materials_url="https://materials.example/input.zip"
    )
    payload = {
        "event_id": str(uuid4()),
        "event_type": "materials.processing.failed",
        "occurred_at": "2026-12-14T12:00:00Z",
        "assignment_id": assignment_id,
        "error_code": "UNSUPPORTED_FORMAT",
        "message": "The uploaded document could not be processed",
    }
    body, headers = _signed_headers(payload, secret=MATERIALS_SECRET)

    response = app_client.post(
        "/api/v1/webhooks/materials", content=body, headers=headers
    )

    assert response.status_code == 200
    updated = app_client.get(f"/api/v1/assignments/{assignment_id}").json()
    assert updated["material_processing_status"] == "failed"
    assert updated["material_processing_error"] == (
        "UNSUPPORTED_FORMAT: The uploaded document could not be processed"
    )


def test_older_materials_event_cannot_overwrite_a_terminal_result(
    app_client: TestClient,
) -> None:
    _configure_secrets(cast(FastAPI, app_client.app))
    assignment_id = _create_assignment(
        app_client, materials_url="https://materials.example/input.zip"
    )
    completed_payload = _materials_completed(assignment_id)
    completed_payload["occurred_at"] = "2026-12-14T12:00:00Z"
    completed_body, completed_headers = _signed_headers(
        completed_payload, secret=MATERIALS_SECRET
    )
    completed = app_client.post(
        "/api/v1/webhooks/materials",
        content=completed_body,
        headers=completed_headers,
    )
    older_failure = {
        "event_id": str(uuid4()),
        "event_type": "materials.processing.failed",
        "occurred_at": "2026-12-14T11:59:00Z",
        "assignment_id": assignment_id,
        "error_code": "LATE_FAILURE",
        "message": "An older terminal event",
    }
    failed_body, failed_headers = _signed_headers(
        older_failure, secret=MATERIALS_SECRET
    )
    failed = app_client.post(
        "/api/v1/webhooks/materials", content=failed_body, headers=failed_headers
    )

    assert completed.status_code == 200
    assert failed.status_code == 409
    assert (
        app_client.post(
            "/api/v1/webhooks/materials", content=failed_body, headers=failed_headers
        ).status_code
        == 409
    )
    updated = app_client.get(f"/api/v1/assignments/{assignment_id}").json()
    assert updated["material_processing_status"] == "completed"
    assert updated["material_processing_error"] is None


def test_artifacts_webhook_uses_its_own_secret(app_client: TestClient) -> None:
    _configure_secrets(cast(FastAPI, app_client.app))
    assignment_id = _create_assignment(app_client)
    submission_id = _create_submission(app_client, assignment_id)
    payload = {
        "event_id": str(uuid4()),
        "event_type": "artifacts.ready",
        "occurred_at": "2026-12-14T12:00:00Z",
        "submission_id": submission_id,
        "artifacts_url": "https://artifacts.example/ready.zip",
    }
    body, headers = _signed_headers(payload, secret=MATERIALS_SECRET)

    response = app_client.post(
        "/api/v1/webhooks/artifacts", content=body, headers=headers
    )

    assert response.status_code == 401
    assert MATERIALS_SECRET not in response.text


@pytest.mark.asyncio
async def test_concurrent_duplicate_event_is_applied_once(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    course_id = uuid4()
    assignment_id = uuid4()
    event_id = uuid4()
    now = datetime.now(UTC)
    async with sqlalchemy_session_maker() as session:
        session.add(
            CourseModel(
                id=course_id,
                title="Concurrency test",
                description="",
                teacher_id=uuid4(),
                status=CourseStatus.ACTIVE,
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            AssignmentModel(
                id=assignment_id,
                course_id=course_id,
                title="Assignment",
                description="",
                attempts_limit=1,
                date_start=date(2026, 1, 1),
                date_end=date(2026, 12, 31),
                material_processing_status=MaterialsProcessingStatus.PENDING,
                created_at=now,
                updated_at=now,
            )
        )
        await session.commit()

    event = MaterialsProcessingCompletedEvent(
        event_id=event_id,
        event_type="materials.processing.completed",
        occurred_at=now,
        assignment_id=assignment_id,
        material_id=uuid4(),
        material_storage_url="https://materials.example/processed.zip",
    )

    async def process_once() -> bool:
        async with sqlalchemy_session_maker() as session:
            return await WebhookEventService(UnitOfWork(session)).process_materials(
                event
            )

    results = await asyncio.gather(process_once(), process_once())
    assert sorted(results) == [False, True]

    async with sqlalchemy_session_maker() as session:
        processed = await session.scalar(
            select(ProcessedWebhookModel).where(
                ProcessedWebhookModel.event_id == event_id
            )
        )
        assignment = await session.get(AssignmentModel, assignment_id)
    assert processed is not None
    assert assignment is not None
    assert assignment.material_processing_status is not None
    assert assignment.material_processing_status.value == "completed"
    assert assignment.material_storage_url == str(event.material_storage_url)


@pytest.mark.asyncio
async def test_concurrent_final_events_cannot_overwrite_each_other(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    course_id = uuid4()
    assignment_id = uuid4()
    now = datetime.now(UTC)
    async with sqlalchemy_session_maker() as session:
        session.add(
            CourseModel(
                id=course_id,
                title="Concurrent final events",
                description="A course for testing concurrent final webhook results.",
                teacher_id=uuid4(),
                status=CourseStatus.ACTIVE,
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            AssignmentModel(
                id=assignment_id,
                course_id=course_id,
                title="Concurrent final assignment",
                description="An assignment with one material processing operation.",
                attempts_limit=1,
                date_start=date(2026, 1, 1),
                date_end=date(2026, 12, 31),
                material_processing_status=MaterialsProcessingStatus.PENDING,
                created_at=now,
                updated_at=now,
            )
        )
        await session.commit()

    events = (
        MaterialsProcessingCompletedEvent(
            event_id=uuid4(),
            event_type="materials.processing.completed",
            occurred_at=now,
            assignment_id=assignment_id,
            material_id=uuid4(),
            material_storage_url="https://materials.example/concurrent.zip",
        ),
        MaterialsProcessingFailedEvent(
            event_id=uuid4(),
            event_type="materials.processing.failed",
            occurred_at=now,
            assignment_id=assignment_id,
            error_code="RACE",
            message="Concurrent final result",
        ),
    )

    async def process_once(
        event: MaterialsProcessingCompletedEvent | MaterialsProcessingFailedEvent,
    ) -> bool:
        async with sqlalchemy_session_maker() as session:
            return await WebhookEventService(UnitOfWork(session)).process_materials(
                event
            )

    results = await asyncio.gather(
        *(process_once(event) for event in events), return_exceptions=True
    )
    assert sum(result is True for result in results) == 1
    assert (
        sum(isinstance(result, WebhookResultNotApplicableError) for result in results)
        == 1
    )
    async with sqlalchemy_session_maker() as session:
        assignment = await session.get(AssignmentModel, assignment_id)
        processed = (
            await session.scalars(
                select(ProcessedWebhookModel).where(
                    ProcessedWebhookModel.event_id.in_(
                        [event.event_id for event in events]
                    )
                )
            )
        ).all()
    assert assignment is not None
    assert assignment.material_processing_status in {
        MaterialsProcessingStatus.COMPLETED,
        MaterialsProcessingStatus.FAILED,
    }
    assert len(processed) == 1


@pytest.mark.asyncio
async def test_null_material_status_rejects_event_and_rolls_back_inbox(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    course_id = uuid4()
    assignment_id = uuid4()
    now = datetime.now(UTC)
    async with sqlalchemy_session_maker() as session:
        session.add(
            CourseModel(
                id=course_id,
                title="No material operation",
                description="A course with no scheduled material operation.",
                teacher_id=uuid4(),
                status=CourseStatus.ACTIVE,
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            AssignmentModel(
                id=assignment_id,
                course_id=course_id,
                title="No material operation assignment",
                description="No material import was scheduled for this assignment.",
                attempts_limit=1,
                date_start=date(2026, 1, 1),
                date_end=date(2026, 12, 31),
                material_processing_status=None,
                created_at=now,
                updated_at=now,
            )
        )
        await session.commit()

    event = MaterialsProcessingCompletedEvent(
        event_id=uuid4(),
        event_type="materials.processing.completed",
        occurred_at=now,
        assignment_id=assignment_id,
        material_id=uuid4(),
        material_storage_url="https://materials.example/not-requested.zip",
    )
    async with sqlalchemy_session_maker() as session:
        with pytest.raises(WebhookResultNotApplicableError):
            await WebhookEventService(UnitOfWork(session)).process_materials(event)

    async with sqlalchemy_session_maker() as session:
        assignment = await session.get(AssignmentModel, assignment_id)
        processed = await session.get(ProcessedWebhookModel, event.event_id)
    assert assignment is not None
    assert assignment.material_processing_status is None
    assert assignment.material_storage_url is None
    assert processed is None


@pytest.mark.asyncio
async def test_null_artifacts_status_rejects_event_and_rolls_back_inbox(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    course_id = uuid4()
    assignment_id = uuid4()
    submission_id = uuid4()
    now = datetime.now(UTC)
    async with sqlalchemy_session_maker() as session:
        session.add(
            CourseModel(
                id=course_id,
                title="No artifact operation",
                description="A course for an operation that is not applicable.",
                teacher_id=uuid4(),
                status=CourseStatus.ACTIVE,
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            AssignmentModel(
                id=assignment_id,
                course_id=course_id,
                title="Assignment",
                description="Assignment without artifact work.",
                attempts_limit=1,
                date_start=date(2026, 1, 1),
                date_end=date(2026, 12, 31),
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            SubmissionModel(
                id=submission_id,
                assignment_id=assignment_id,
                student_id=uuid4(),
                submitted_at=now,
                repository_url="https://example.test/repository",
                status=SubmissionStatus.SUBMITTED,
                artifacts_processing_status=None,
            )
        )
        await session.commit()

    event = ArtifactsReadyEvent(
        event_id=uuid4(),
        event_type="artifacts.ready",
        occurred_at=now,
        submission_id=submission_id,
        artifacts_url="https://artifacts.example/not-requested.zip",
    )
    async with sqlalchemy_session_maker() as session:
        with pytest.raises(WebhookResultNotApplicableError):
            await WebhookEventService(UnitOfWork(session)).process_artifacts(event)

    async with sqlalchemy_session_maker() as session:
        submission = await session.get(SubmissionModel, submission_id)
        processed = await session.get(ProcessedWebhookModel, event.event_id)
    assert submission is not None
    assert submission.artifacts_processing_status is None
    assert submission.artifacts_url is None
    assert processed is None


@pytest.mark.asyncio
async def test_webhook_final_result_applies_from_processing_state(
    sqlalchemy_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    course_id = uuid4()
    assignment_id = uuid4()
    submission_id = uuid4()
    now = datetime.now(UTC)
    async with sqlalchemy_session_maker() as session:
        session.add(
            CourseModel(
                id=course_id,
                title="Processing state course",
                description="A course for webhook state transition tests.",
                teacher_id=uuid4(),
                status=CourseStatus.ACTIVE,
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            AssignmentModel(
                id=assignment_id,
                course_id=course_id,
                title="Processing materials assignment",
                description="Material processing has been accepted by storage.",
                attempts_limit=1,
                date_start=date(2026, 1, 1),
                date_end=date(2026, 12, 31),
                material_processing_status=MaterialsProcessingStatus.PROCESSING,
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            SubmissionModel(
                id=submission_id,
                assignment_id=assignment_id,
                student_id=uuid4(),
                submitted_at=now,
                repository_url="https://example.test/repository",
                status=SubmissionStatus.PROCESSING,
                artifacts_processing_status=ArtifactsProcessingStatus.PROCESSING,
            )
        )
        await session.commit()

    materials_event = MaterialsProcessingCompletedEvent(
        event_id=uuid4(),
        event_type="materials.processing.completed",
        occurred_at=now,
        assignment_id=assignment_id,
        material_id=uuid4(),
        material_storage_url="https://materials.example/completed.zip",
    )
    artifacts_event = ArtifactsReadyEvent(
        event_id=uuid4(),
        event_type="artifacts.ready",
        occurred_at=now,
        submission_id=submission_id,
        artifacts_url="https://artifacts.example/completed.zip",
    )
    async with sqlalchemy_session_maker() as session:
        service = WebhookEventService(UnitOfWork(session))
        assert await service.process_materials(materials_event)
        assert await service.process_artifacts(artifacts_event)

    async with sqlalchemy_session_maker() as session:
        assignment = await session.get(AssignmentModel, assignment_id)
        submission = await session.get(SubmissionModel, submission_id)
    assert assignment is not None
    assert assignment.material_processing_status is MaterialsProcessingStatus.COMPLETED
    assert submission is not None
    assert submission.artifacts_processing_status is ArtifactsProcessingStatus.COMPLETED


def test_artifacts_ready_and_failed_events_update_artifact_state(
    app_client: TestClient,
) -> None:
    _configure_secrets(cast(FastAPI, app_client.app))
    assignment_id = _create_assignment(app_client)
    submission_id = _create_submission(app_client, assignment_id)
    initial_submission = app_client.get(f"/api/v1/submissions/{submission_id}").json()
    assert initial_submission["artifacts_processing_status"] == "pending"

    ready_payload = {
        "event_id": str(uuid4()),
        "event_type": "artifacts.ready",
        "occurred_at": "2026-12-14T12:00:00Z",
        "submission_id": submission_id,
        "artifacts_url": "https://artifacts.example/ready.zip",
    }
    ready_body, ready_headers = _signed_headers(ready_payload, secret=ARTIFACTS_SECRET)
    ready = app_client.post(
        "/api/v1/webhooks/artifacts", content=ready_body, headers=ready_headers
    )
    assert ready.status_code == 200
    ready_duplicate = app_client.post(
        "/api/v1/webhooks/artifacts", content=ready_body, headers=ready_headers
    )
    assert ready_duplicate.status_code == 200
    assert ready_duplicate.json() == {"status": "duplicate"}

    failed_submission_id = _create_submission(app_client, assignment_id)
    failed_payload = {
        "event_id": str(uuid4()),
        "event_type": "artifacts.processing.failed",
        "occurred_at": "2026-12-14T12:01:00Z",
        "submission_id": failed_submission_id,
        "error_code": "ARCHIVE_FAILED",
        "message": "Could not build artifacts archive",
    }
    failed_body, failed_headers = _signed_headers(
        failed_payload, secret=ARTIFACTS_SECRET
    )
    failed = app_client.post(
        "/api/v1/webhooks/artifacts", content=failed_body, headers=failed_headers
    )

    assert failed.status_code == 200
    ready_submission = app_client.get(f"/api/v1/submissions/{submission_id}").json()
    failed_submission = app_client.get(
        f"/api/v1/submissions/{failed_submission_id}"
    ).json()
    assert ready_submission["artifacts_url"] == ready_payload["artifacts_url"]
    assert ready_submission["artifacts_processing_status"] == "completed"
    assert failed_submission["artifacts_processing_status"] == "failed"
    assert failed_submission["artifacts_processing_error"] == (
        "ARCHIVE_FAILED: Could not build artifacts archive"
    )


def test_older_artifacts_event_cannot_overwrite_a_terminal_result(
    app_client: TestClient,
) -> None:
    _configure_secrets(cast(FastAPI, app_client.app))
    assignment_id = _create_assignment(app_client)
    submission_id = _create_submission(app_client, assignment_id)
    ready_payload = {
        "event_id": str(uuid4()),
        "event_type": "artifacts.ready",
        "occurred_at": "2026-12-14T12:00:00Z",
        "submission_id": submission_id,
        "artifacts_url": "https://artifacts.example/ready.zip",
    }
    ready_body, ready_headers = _signed_headers(ready_payload, secret=ARTIFACTS_SECRET)
    ready = app_client.post(
        "/api/v1/webhooks/artifacts", content=ready_body, headers=ready_headers
    )
    older_failure = {
        "event_id": str(uuid4()),
        "event_type": "artifacts.processing.failed",
        "occurred_at": "2026-12-14T11:59:00Z",
        "submission_id": submission_id,
        "error_code": "LATE_FAILURE",
        "message": "An older terminal event",
    }
    failed_body, failed_headers = _signed_headers(
        older_failure, secret=ARTIFACTS_SECRET
    )
    failed = app_client.post(
        "/api/v1/webhooks/artifacts", content=failed_body, headers=failed_headers
    )

    assert ready.status_code == 200
    assert failed.status_code == 409
    assert (
        app_client.post(
            "/api/v1/webhooks/artifacts", content=failed_body, headers=failed_headers
        ).status_code
        == 409
    )
    updated = app_client.get(f"/api/v1/submissions/{submission_id}").json()
    assert updated["artifacts_processing_status"] == "completed"
    assert updated["artifacts_processing_error"] is None


@pytest.mark.parametrize(
    ("body_mode", "header_mode", "expected_status"),
    [
        ("valid", "bad_signature", 401),
        ("valid", "missing_signature", 401),
        ("valid", "missing_timestamp", 401),
        ("valid", "missing_event_id", 401),
        ("valid", "expired", 401),
        ("valid", "event_mismatch", 401),
        ("invalid_json", "valid_signature", 422),
        ("unknown_event", "valid_signature", 422),
    ],
)
def test_webhook_authentication_and_schema_errors_are_safe(
    app_client: TestClient,
    caplog: pytest.LogCaptureFixture,
    body_mode: str,
    header_mode: str,
    expected_status: int,
) -> None:
    _configure_secrets(cast(FastAPI, app_client.app))
    assignment_id = _create_assignment(app_client)
    payload = _materials_completed(assignment_id)
    body, headers = _signed_headers(payload, secret=MATERIALS_SECRET)

    if body_mode == "invalid_json":
        body = b"{"  # re-sign malformed bytes to reach JSON validation
        _, headers = _signed_headers(payload, secret=MATERIALS_SECRET)
        headers["X-Webhook-Signature"] = (
            "sha256="
            + hmac.new(
                MATERIALS_SECRET.encode(),
                headers["X-Webhook-Timestamp"].encode() + b"." + body,
                hashlib.sha256,
            ).hexdigest()
        )
    elif body_mode == "unknown_event":
        payload["event_type"] = "materials.processing.unknown"
        body, headers = _signed_headers(payload, secret=MATERIALS_SECRET)

    if header_mode == "bad_signature":
        headers["X-Webhook-Signature"] = "sha256=" + "0" * 64
    elif header_mode == "missing_signature":
        headers.pop("X-Webhook-Signature")
    elif header_mode == "missing_timestamp":
        headers.pop("X-Webhook-Timestamp")
    elif header_mode == "missing_event_id":
        headers.pop("X-Webhook-Event-Id")
    elif header_mode == "expired":
        body, headers = _signed_headers(
            payload,
            secret=MATERIALS_SECRET,
            timestamp=str(int(time.time()) - 301),
        )
    elif header_mode == "event_mismatch":
        body, headers = _signed_headers(
            payload,
            secret=MATERIALS_SECRET,
            header_event_id=str(uuid4()),
        )
    elif header_mode == "valid_signature" and body_mode == "invalid_json":
        headers["Content-Type"] = "application/json"

    response = app_client.post(
        "/api/v1/webhooks/materials", content=body, headers=headers
    )

    assert response.status_code == expected_status
    assert MATERIALS_SECRET not in response.text
    signature = headers.get("X-Webhook-Signature")
    assert signature is None or signature not in caplog.text


def test_unknown_assignment_is_not_marked_processed(app_client: TestClient) -> None:
    _configure_secrets(cast(FastAPI, app_client.app))
    payload = _materials_completed(str(uuid4()))
    body, headers = _signed_headers(payload, secret=MATERIALS_SECRET)

    first = app_client.post("/api/v1/webhooks/materials", content=body, headers=headers)
    replay = app_client.post(
        "/api/v1/webhooks/materials", content=body, headers=headers
    )

    assert first.status_code == replay.status_code == 404
    assert "sql" not in first.text.lower()


def test_database_failure_rolls_back_event_and_can_be_retried(
    app_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_secrets(cast(FastAPI, app_client.app))
    assignment_id = _create_assignment(
        app_client, materials_url="https://materials.example/input.zip"
    )
    payload = _materials_completed(assignment_id)
    body, headers = _signed_headers(payload, secret=MATERIALS_SECRET)

    async def fail_update(*args: object, **kwargs: object) -> bool:
        raise OperationalError("UPDATE assignments", {}, RuntimeError(MATERIALS_SECRET))

    monkeypatch.setattr(
        AssignmentRepository, "record_materials_processing_result", fail_update
    )
    unavailable = app_client.post(
        "/api/v1/webhooks/materials", content=body, headers=headers
    )
    monkeypatch.undo()
    retried = app_client.post(
        "/api/v1/webhooks/materials", content=body, headers=headers
    )

    assert unavailable.status_code == 503
    assert retried.status_code == 200
    assert MATERIALS_SECRET not in unavailable.text
