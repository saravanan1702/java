"""FastAPI application factory."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app import __version__
from app.api import ws
from app.api.routes import auth, credentials, market, system
from app.core.cache import build_cache
from app.core.config import Settings, get_settings
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging
from app.core.ratelimit import build_counter, rate_limit
from app.core.security import CredentialCipher
from app.db.session import create_database
from app.marketdata.registry import ProviderRegistry, build_default_registry
from app.marketdata.service import MarketDataService
from app.migrate import upgrade_to_head
from app.realtime.hub import Hub
from app.services.audit import AuditService
from app.services.credentials import CredentialService
from app.services.providers import ProviderManager
from app.services.status import build_status
from app.services.stream_service import StreamService

log = logging.getLogger("app")


async def _status_broadcaster(app: FastAPI) -> None:
    interval = app.state.settings.status_push_interval_seconds
    while True:
        await asyncio.sleep(interval)
        if app.state.hub.has_subscribers("system.status"):
            try:
                snapshot = await run_in_threadpool(build_status, app.state, None)
                app.state.hub.publish("system.status", snapshot)
            except Exception:
                log.exception("status broadcast failed")


def create_app(settings: Settings | None = None, *, registry: ProviderRegistry | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if settings.auto_migrate:
            log.info("applying database migrations")
            await run_in_threadpool(upgrade_to_head, settings.database_url)
        broadcaster = asyncio.create_task(_status_broadcaster(app), name="status-broadcaster")
        log.info(
            "AlgoTrade Studio %s started (env=%s, db=%s, live_trading_enabled=%s)",
            __version__,
            settings.environment,
            "sqlite" if settings.is_sqlite else "postgresql",
            settings.live_trading_enabled,
        )
        try:
            yield
        finally:
            broadcaster.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await broadcaster
            await app.state.stream_service.shutdown()
            app.state.db.dispose()

    app = FastAPI(
        title="AlgoTrade Studio API",
        version=__version__,
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
    )

    # ---- shared services (also reachable via request.app.state) ----------------------
    db = create_database(settings)
    registry = registry or build_default_registry()
    cipher = CredentialCipher.from_settings(settings)
    credentials_service = CredentialService(db, cipher, registry)
    providers = ProviderManager(credentials_service, registry, settings)
    cache = build_cache(settings.redis_url)
    hub = Hub()
    app.state.settings = settings
    app.state.db = db
    app.state.cache = cache
    app.state.rate_counter = build_counter(settings.redis_url)
    app.state.audit = AuditService(db)
    app.state.credentials = credentials_service
    app.state.providers = providers
    app.state.market = MarketDataService(db, providers, cache, settings)
    app.state.hub = hub
    app.state.stream_service = StreamService(db, providers, hub, settings)

    # ---- middleware (last added = outermost) -----------------------------------------
    @app.middleware("http")
    async def request_context(request: Request, call_next):  # type: ignore[no-untyped-def]
        request_id = uuid.uuid4().hex[:12]
        started = time.perf_counter()
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api"):
            response.headers["Cache-Control"] = "no-store"
            response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        log.info(
            "%s %s -> %d (%.0f ms) [%s]",
            request.method,
            request.url.path,
            response.status_code,
            (time.perf_counter() - started) * 1000,
            request_id,
        )
        return response

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,  # bearer tokens, no cookies
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
        max_age=600,
    )
    # Host-header allow-list: blocks DNS-rebinding attacks against a local server.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)

    install_error_handlers(app)

    api_limit = [Depends(rate_limit("api", "rate_limit_default_per_minute"))]
    for router in (auth.router, credentials.router, market.router, system.router):
        app.include_router(router, dependencies=api_limit)
    app.include_router(ws.router)
    return app


def app_factory() -> FastAPI:  # `uvicorn app.main:app_factory --factory`
    return create_app()
