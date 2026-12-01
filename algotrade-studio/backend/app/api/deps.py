"""FastAPI dependencies. Authorization lives here, on the backend, for every route."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ForbiddenError, UnauthorizedError
from app.core.security import TokenError, decode_access_token
from app.db import models
from app.db.session import Database
from app.marketdata.service import MarketDataService
from app.realtime.hub import Hub
from app.services.audit import AuditService
from app.services.credentials import CredentialService
from app.services.providers import ProviderManager
from app.services.stream_service import StreamService

_bearer = HTTPBearer(auto_error=False)


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_database(request: Request) -> Database:
    return request.app.state.db


def get_db_session(request: Request):  # type: ignore[no-untyped-def]
    session = request.app.state.db.session()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_audit(request: Request) -> AuditService:
    return request.app.state.audit


def get_credentials(request: Request) -> CredentialService:
    return request.app.state.credentials


def get_providers(request: Request) -> ProviderManager:
    return request.app.state.providers


def get_market(request: Request) -> MarketDataService:
    return request.app.state.market


def get_stream_service(request: Request) -> StreamService:
    return request.app.state.stream_service


def get_hub(request: Request) -> Hub:
    return request.app.state.hub


def authenticate_token(settings: Settings, session: Session, token: str) -> models.User:
    try:
        claims = decode_access_token(settings, token)
    except TokenError as exc:
        raise UnauthorizedError("Invalid or expired token", code="invalid_token") from exc
    user = session.get(models.User, claims.user_id)
    if user is None or not user.is_active:
        raise UnauthorizedError("Account not found or disabled", code="invalid_token")
    return user


def current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    session: Annotated[Session, Depends(get_db_session)],
) -> models.User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError()
    return authenticate_token(request.app.state.settings, session, credentials.credentials)


def admin_user(user: Annotated[models.User, Depends(current_user)]) -> models.User:
    if not user.is_admin:
        raise ForbiddenError("Administrator privileges required")
    return user


CurrentUser = Annotated[models.User, Depends(current_user)]
AdminUser = Annotated[models.User, Depends(admin_user)]
DbSession = Annotated[Session, Depends(get_db_session)]
