"""Admin auth endpoints (single admin, env-backed credentials)."""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.core.config import settings
from app.core.errors import AppError
from app.core.security import create_access_token, require_admin, verify_password

router = APIRouter(prefix="/admin", tags=["admin"])


class LoginRequest(BaseModel):
    email: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


@router.post("/login", response_model=TokenResponse)
async def login(payload: LoginRequest) -> TokenResponse:
    email_ok = payload.email.lower() == settings.admin_email.lower()
    password_ok = verify_password(payload.password, settings.admin_password_hash.get_secret_value())
    if not (email_ok and password_ok):
        # Don't reveal which field was wrong.
        raise AppError(401, "Invalid email or password", "invalid_credentials")

    token = create_access_token(subject=settings.admin_email)
    return TokenResponse(access_token=token)


@router.get("/me")
async def me(admin_email: Annotated[str, Depends(require_admin)]) -> dict[str, str]:
    return {"email": admin_email}
