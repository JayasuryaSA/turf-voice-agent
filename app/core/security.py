"""Admin auth: verify the single admin's credentials and issue a JWT.

No users table — this is a single-admin demo. Credentials come from env.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from secrets import compare_digest
from typing import Annotated, Any

from fastapi import Depends
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from passlib.context import CryptContext

from app.core.config import settings
from app.core.errors import AppError

ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 8 * 60  # a workday; single-admin demo

_password_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
_bearer = HTTPBearer(auto_error=False)
# auto_error=False: a missing key becomes our own 401 with a consistent error body.
_agent_key_header = APIKeyHeader(name="X-Agent-Key", auto_error=False)


def verify_password(plain_password: str, password_hash: str) -> bool:
    return _password_context.verify(plain_password, password_hash)


def create_access_token(*, subject: str, expires_minutes: int = ACCESS_TOKEN_EXPIRE_MINUTES) -> str:
    now = datetime.now(UTC)
    payload: dict[str, Any] = {
        "sub": subject,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=expires_minutes)).timestamp()),
    }
    return jwt.encode(payload, settings.app_jwt_secret.get_secret_value(), algorithm=ALGORITHM)


def decode_access_token(token: str) -> dict[str, Any]:
    try:
        return jwt.decode(
            token,
            settings.app_jwt_secret.get_secret_value(),
            algorithms=[ALGORITHM],
        )
    except JWTError as exc:
        raise AppError(401, "Invalid or expired token", "invalid_token") from exc


async def require_admin(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> str:
    """FastAPI dependency: require a valid admin JWT."""
    if credentials is None or not credentials.credentials:
        raise AppError(401, "Missing admin credentials", "missing_credentials")

    payload = decode_access_token(credentials.credentials)
    subject = payload.get("sub")
    if not isinstance(subject, str) or subject != settings.admin_email:
        raise AppError(403, "Admin access required", "admin_required")
    return subject


async def require_agent(
    api_key: Annotated[str | None, Depends(_agent_key_header)],
) -> None:
    """Authenticate the voice worker's HTTP tool calls (not a human/admin user)."""
    expected = settings.agent_api_key.get_secret_value().encode("utf-8")
    provided = (api_key or "").encode("utf-8")
    if not compare_digest(provided, expected):
        raise AppError(401, "Invalid agent credentials", "invalid_agent_key")
