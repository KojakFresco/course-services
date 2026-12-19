from dataclasses import dataclass
from enum import StrEnum

import jwt
from pydantic import SecretStr


class UserRole(StrEnum):
    ADMIN = "admin"
    PROFESSOR = "professor"
    STUDENT = "student"


@dataclass(frozen=True)
class CurrentUser:
    user_id: str
    role: UserRole


def decode_access_token(token: str, secret: SecretStr) -> CurrentUser:
    try:
        payload = jwt.decode(
            token,
            secret.get_secret_value(),
            algorithms=["HS256"],
            options={"require": ["sub", "role", "exp"]},
        )

        user_id = payload["sub"]
        if not isinstance(user_id, str) or not user_id:
            raise ValueError("Invalid user ID")

        role = UserRole(payload["role"])

        return CurrentUser(user_id=user_id, role=role)

    except (jwt.InvalidTokenError, ValueError, TypeError, KeyError):
        raise ValueError("Invalid access token") from None
