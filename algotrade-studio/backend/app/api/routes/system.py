"""System health, status, audit trail and application logs."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query, Request

from app.api.deps import AdminUser, CurrentUser, DbSession
from app.api.schemas import AuditLogOut, AuditLogPage
from app.core.logging import ring_buffer
from app.services.audit import AuditService
from app.services.status import build_status

router = APIRouter(prefix="/api/system", tags=["system"])


@router.get("/health")
def health() -> dict[str, str]:
    """Liveness probe (public, reveals nothing beyond 'up')."""
    return {"status": "ok"}


@router.get("/status")
def status(request: Request, user: CurrentUser) -> dict[str, Any]:
    return build_status(request.app.state, user.id)


@router.get("/audit-logs", response_model=AuditLogPage)
def audit_logs(
    user: AdminUser,
    session: DbSession,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    action: Annotated[str | None, Query(max_length=64)] = None,
) -> AuditLogPage:
    rows, total = AuditService.query(session, limit=limit, offset=offset, action=action)
    return AuditLogPage(total=total, items=[AuditLogOut.model_validate(r) for r in rows])


@router.get("/logs")
def app_logs(
    user: AdminUser,
    level: Annotated[str, Query(pattern=r"^(DEBUG|INFO|WARNING|ERROR|CRITICAL)$")] = "INFO",
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> dict[str, Any]:
    """Recent application log lines (in-memory ring buffer, secrets redacted)."""
    return {"items": ring_buffer.snapshot(min_level=level, limit=limit)}
