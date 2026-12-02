from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from course_service.domain.entities import Submission, SubmissionStatus
from course_service.infrastructure.persistence.memory.outbox import InMemoryOutbox
from course_service.infrastructure.persistence.memory.store import InMemoryStore
from course_service.infrastructure.persistence.memory.unit_of_work import (
    InMemoryUnitOfWork,
)

STUDENT_ID = "77777777-7777-7777-7777-777777777777"


@pytest.mark.asyncio
async def test_unit_of_work_rolls_back_submission_and_outbox() -> None:
    store = InMemoryStore()
    outbox = InMemoryOutbox()
    unit_of_work = InMemoryUnitOfWork(store, outbox)

    with pytest.raises(RuntimeError, match="rollback"):
        async with unit_of_work:
            submission = Submission.model_validate(
                {
                    "id": uuid4(),
                    "assignment_id": uuid4(),
                    "student_id": UUID(STUDENT_ID),
                    "submitted_at": datetime.now(UTC),
                    "repository_url": "https://github.com/student/solution",
                    "status": SubmissionStatus.SUBMITTED,
                }
            )
            store.submissions[submission.id] = submission
            await outbox.add("checks.command", {"submission_id": "test"})
            raise RuntimeError("rollback")

    assert store.submissions == {}
    assert await outbox.pending() == []
