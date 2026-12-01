"""Request/response models for the HTTP API."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{3,32}$")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ------------------------------------------------------------------------- auth
class AuthStatus(BaseModel):
    setup_required: bool
    registration_open: bool


class RegisterRequest(_Strict):
    username: str
    password: SecretStr

    @field_validator("username")
    @classmethod
    def _username(cls, v: str) -> str:
        v = v.strip()
        if not USERNAME_RE.match(v):
            raise ValueError("username must be 3-32 characters: letters, digits, '_', '.', '-'")
        return v.lower()


class LoginRequest(_Strict):
    username: str = Field(min_length=1, max_length=64)
    password: SecretStr = Field(min_length=1, max_length=256)


class UserOut(BaseModel):
    id: int
    username: str
    is_admin: bool
    last_login_at: datetime | None = None


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105 (OAuth token type, not a secret)
    expires_in: int
    user: UserOut


# ------------------------------------------------------------------------- credentials
class CredentialUpsert(_Strict):
    api_key: SecretStr = Field(min_length=8, max_length=200)
    api_secret: SecretStr | None = Field(default=None, max_length=200)
    label: str | None = Field(default=None, max_length=80)


class CredentialOut(BaseModel):
    provider: str
    mode: str
    label: str | None
    key_hint: str
    has_secret: bool
    last_verified_at: datetime | None
    last_verify_status: str | None
    last_verify_message: str | None
    updated_at: datetime
    warnings: list[str] = []


class CredentialSpecOut(BaseModel):
    provider: str
    modes: list[str]
    requires_secret: bool
    description: str


# ------------------------------------------------------------------------- system
class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
    username: str | None
    action: str
    entity_type: str | None
    entity_id: str | None
    outcome: str
    ip_address: str | None
    details: dict | None


class AuditLogPage(BaseModel):
    total: int
    items: list[AuditLogOut]
