"""Audit logging. Records who did what; never records secrets.

Writes in its own transaction so the entry survives even if the audited action's
transaction is rolled back (e.g. a failed login is still recorded).
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.ratelimit import client_ip
from app.db import models
from app.db.session import Database

log = logging.getLogger(__name__)

_SECRET_WORDS = ("secret", "password", "token", "api_key", "apikey", "authorization", "key_id")


def redact(details: Any) -> Any:
    """Recursively mask values whose key looks like a secret (defence in depth)."""
    if isinstance(details, dict):
        return {
            k: "[REDACTED]" if any(w in str(k).lower() for w in _SECRET_WORDS) else redact(v)
            for k, v in details.items()
        }
    if isinstance(details, list):
        return [redact(v) for v in details]
    return details


class AuditService:
    def __init__(self, db: Database) -> None:
        self._db = db

    def record(
        self,
        action: str,
        *,
        user: models.User | None = None,
        username: str | None = None,
        entity_type: str | None = None,
        entity_id: str | int | None = None,
        outcome: str = "success",
        request: Request | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        try:
            with self._db.session_scope() as session:
                session.add(
                    models.AuditLog(
                        user_id=user.id if user else None,
                        username=(user.username if user else username),
                        action=action,
                        entity_type=entity_type,
                        entity_id=None if entity_id is None else str(entity_id),
                        outcome=outcome,
                        ip_address=client_ip(request) if request else None,
                        user_agent=(request.headers.get("user-agent", "")[:200] if request else None),
                        details=redact(details) if details else None,
                    )
                )
        except Exception:
            # Auditing must not take the request down, but a failure must be loud.
            log.exception("failed to write audit log entry for action=%s", action)

    @staticmethod
    def query(
        session: Session, *, limit: int = 100, offset: int = 0, action: str | None = None
    ) -> tuple[list[models.AuditLog], int]:
        from sqlalchemy import func

        base = select(models.AuditLog)
        count = select(func.count()).select_from(models.AuditLog)
        if action:
            base = base.where(models.AuditLog.action == action)
            count = count.where(models.AuditLog.action == action)
        rows = session.scalars(base.order_by(models.AuditLog.id.desc()).limit(limit).offset(offset)).all()
        return list(rows), session.scalar(count) or 0
