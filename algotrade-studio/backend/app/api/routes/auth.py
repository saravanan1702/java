"""Authentication: first-run setup, login (with lockout), current user."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import func, select

from app.api.deps import CurrentUser, DbSession, get_audit, get_settings
from app.api.schemas import AuthStatus, LoginRequest, RegisterRequest, TokenResponse, UserOut
from app.core.config import Settings
from app.core.errors import AppError, ForbiddenError, UnauthorizedError
from app.core.ratelimit import rate_limit
from app.core.security import (
    DUMMY_PASSWORD_HASH,
    WeakPasswordError,
    create_access_token,
    hash_password,
    password_needs_rehash,
    validate_password_strength,
    verify_password,
)
from app.db import models
from app.services.audit import AuditService

router = APIRouter(prefix="/api/auth", tags=["auth"])
_auth_limit = Depends(rate_limit("auth", "rate_limit_auth_per_minute"))
_register_lock = threading.Lock()  # serialises first-user creation within this process


def _user_out(user: models.User) -> UserOut:
    return UserOut(
        id=user.id, username=user.username, is_admin=user.is_admin, last_login_at=user.last_login_at
    )


def _token_response(settings: Settings, user: models.User) -> TokenResponse:
    return TokenResponse(
        access_token=create_access_token(settings, user.id),
        expires_in=settings.access_token_minutes * 60,
        user=_user_out(user),
    )


def _user_count(session) -> int:  # type: ignore[no-untyped-def]
    return session.scalar(select(func.count()).select_from(models.User)) or 0


@router.get("/status", response_model=AuthStatus)
def auth_status(session: DbSession, settings: Settings = Depends(get_settings)) -> AuthStatus:
    return AuthStatus(setup_required=_user_count(session) == 0, registration_open=settings.registration_open)


@router.post("/register", response_model=TokenResponse, status_code=201, dependencies=[_auth_limit])
def register(
    body: RegisterRequest,
    request: Request,
    session: DbSession,
    settings: Settings = Depends(get_settings),
    audit: AuditService = Depends(get_audit),
) -> TokenResponse:
    password = body.password.get_secret_value()
    try:
        validate_password_strength(password)
    except WeakPasswordError as exc:
        raise AppError(str(exc), code="weak_password", status_code=422) from exc

    with _register_lock:
        first_user = _user_count(session) == 0
        if not first_user and not settings.registration_open:
            audit.record("auth.register", username=body.username, outcome="denied", request=request)
            raise ForbiddenError(
                "Registration is closed. The first account is created during initial setup.",
                code="registration_closed",
            )
        if session.scalar(select(models.User).where(models.User.username == body.username)):
            raise AppError("Username is already taken", code="username_taken", status_code=409)
        user = models.User(username=body.username, password_hash=hash_password(password), is_admin=first_user)
        session.add(user)
        session.commit()

    audit.record(
        "auth.register",
        user=user,
        entity_type="user",
        entity_id=user.id,
        request=request,
        details={"first_user": first_user},
    )
    return _token_response(settings, user)


@router.post("/login", response_model=TokenResponse, dependencies=[_auth_limit])
def login(
    body: LoginRequest,
    request: Request,
    session: DbSession,
    settings: Settings = Depends(get_settings),
    audit: AuditService = Depends(get_audit),
) -> TokenResponse:
    username = body.username.strip().lower()
    password = body.password.get_secret_value()
    now = datetime.now(UTC)
    user = session.scalar(select(models.User).where(models.User.username == username))

    def reject(reason: str, **extra: object) -> UnauthorizedError:
        # Commit first: the audit writer uses a separate connection and SQLite allows a
        # single writer, so an open write transaction here would stall it.
        session.commit()
        audit.record(
            "auth.login",
            user=user,
            username=username,
            outcome="failure",
            request=request,
            details={"reason": reason, **extra},
        )
        return UnauthorizedError("Invalid username or password", code="invalid_credentials")

    if user is None:
        verify_password(password, DUMMY_PASSWORD_HASH)  # equalise timing with a real check
        raise reject("unknown_user")

    if user.locked_until and user.locked_until > now:
        remaining = int((user.locked_until - now).total_seconds()) + 1
        audit.record("auth.login", user=user, outcome="locked", request=request)
        raise AppError(
            f"Too many failed attempts. Try again in {max(1, remaining // 60)} minute(s).",
            status_code=429,
            code="account_locked",
            headers={"Retry-After": str(remaining)},
        )

    if not user.is_active or not verify_password(password, user.password_hash):
        user.failed_login_count += 1
        locked = user.failed_login_count >= settings.login_max_failures
        if locked:
            user.locked_until = now + timedelta(minutes=settings.login_lockout_minutes)
            user.failed_login_count = 0
        raise reject("bad_password" if user.is_active else "inactive", locked=locked)

    user.failed_login_count = 0
    user.locked_until = None
    user.last_login_at = now
    if password_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    session.commit()
    audit.record("auth.login", user=user, request=request)
    return _token_response(settings, user)


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser) -> UserOut:
    return _user_out(user)


@router.post("/logout", status_code=204)
def logout(request: Request, user: CurrentUser, audit: AuditService = Depends(get_audit)) -> Response:
    # Tokens are short-lived and stateless; the client discards its token. This records the event.
    audit.record("auth.logout", user=user, request=request)
    return Response(status_code=204)
