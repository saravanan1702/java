"""System status snapshot used by the REST endpoint and the WebSocket broadcaster."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, text

from app import __version__
from app.db import models
from app.marketdata.sessions import us_equity_session
from app.services.stream_service import status_payload


def _owner_user_id(db) -> int | None:  # type: ignore[no-untyped-def]
    with db.session_scope() as session:
        return session.scalar(
            select(func.min(models.User.id)).where(
                models.User.is_admin.is_(True), models.User.is_active.is_(True)
            )
        )


def build_status(state: Any, user_id: int | None = None) -> dict[str, Any]:
    """Blocking (does DB I/O). Call from a thread in async code.

    ``state`` is ``app.state``. Reports connectivity/health only - never secrets or balances.
    """
    settings = state.settings
    started = time.perf_counter()
    db_ok, schema_revision, db_error = True, None, None
    try:
        with state.db.session_scope() as session:
            session.execute(text("SELECT 1"))
            try:
                schema_revision = session.scalar(text("SELECT version_num FROM alembic_version"))
            except Exception:
                schema_revision = None
    except Exception as exc:
        db_ok, db_error = False, type(exc).__name__
    db_ms = round((time.perf_counter() - started) * 1000, 1)

    uid = user_id if user_id is not None else (_owner_user_id(state.db) if db_ok else None)
    provider_rows = []
    for reg in state.providers.registry.all():
        configured = bool(uid is not None and db_ok and state.providers.is_configured(uid, reg.key))
        provider_rows.append(
            {
                "key": reg.key,
                "display_name": reg.capabilities.display_name,
                "configured": configured,
                "mode": settings.market_data_credential_mode,
                "markets": reg.capabilities.markets,
            }
        )

    stream = status_payload(None)
    stream.update(state.stream_service.status())
    local = us_equity_session()
    return {
        "version": __version__,
        "environment": settings.environment,
        "server_time": datetime.now(UTC).isoformat(),
        "database": {
            "ok": db_ok,
            "backend": "sqlite" if settings.is_sqlite else "postgresql",
            "latency_ms": db_ms,
            "schema_revision": schema_revision,
            "error": db_error,
        },
        "cache": {"backend": state.cache.backend, "ok": state.cache.ping()},
        "providers": provider_rows,
        "stream": stream,
        "market_session": {
            "market": local.market,
            "session": local.session,
            "is_trading_day": local.is_trading_day,
            "next_regular_open": local.next_regular_open.isoformat(),
            "source": local.source,
            "approximate": local.approximate,
        },
        "websocket_clients": state.hub.client_count,
        "safety": {
            "live_trading_enabled": settings.live_trading_enabled,
            "order_execution": "not implemented in Phase 1 (read-only market data)",
        },
    }
