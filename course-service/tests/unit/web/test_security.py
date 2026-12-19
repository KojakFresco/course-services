from datetime import UTC, datetime, timedelta

import jwt
import pytest
from pydantic import SecretStr

from course_service.web.security import CurrentUser, UserRole, decode_access_token

pytestmark = pytest.mark.unit

SECRET = SecretStr("course-service-unit-test-secret-with-extra")


def test_decode_access_token_returns_user_and_role() -> None:
    token = jwt.encode(
        {
            "sub": "student-123",
            "role": UserRole.STUDENT.value,
            "exp": datetime.now(UTC) + timedelta(minutes=5),
        },
        SECRET.get_secret_value(),
        algorithm="HS256",
    )

    assert decode_access_token(token, SECRET) == CurrentUser(
        user_id="student-123",
        role=UserRole.STUDENT,
    )


@pytest.mark.parametrize(
    "claims",
    [
        {"sub": "student-123", "role": "unknown"},
        {"sub": "", "role": UserRole.STUDENT.value},
    ],
)
def test_decode_access_token_rejects_invalid_claims(claims: dict[str, str]) -> None:
    token = jwt.encode(
        {
            **claims,
            "exp": datetime.now(UTC) + timedelta(minutes=5),
        },
        SECRET.get_secret_value(),
        algorithm="HS256",
    )

    with pytest.raises(ValueError, match="Invalid access token"):
        decode_access_token(token, SECRET)
