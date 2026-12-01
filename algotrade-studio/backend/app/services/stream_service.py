"""Bridges the provider's market-data stream to browser WebSocket clients.

* Reference-counted subscriptions: a symbol is subscribed upstream when the first
  client wants it and unsubscribed when the last client leaves.
* The upstream connection is stopped after a short idle period so it does not hold a
  provider connection slot (some plans allow only one) while nobody is watching.
* Quotes/trades are coalesced to at most one message per topic per interval, always
  delivering the latest value (no stale final quote after a burst).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from typing import Any

from sqlalchemy import func, select

from app.core.config import Settings
from app.db import models
from app.db.session import Database
from app.marketdata.base import MarketDataProvider, MarketStream, StreamEvent, StreamStatus
from app.marketdata.errors import ProviderAuthError, ProviderNotConfigured
from app.realtime.hub import Hub
from app.services.providers import ProviderManager

log = logging.getLogger(__name__)

IDLE_STOP_SECONDS = 30.0
COALESCE_INTERVAL = 0.1
REBUILD_BACKOFF_AFTER_AUTH_FAILURE = 10.0


def status_payload(status: StreamStatus | None) -> dict[str, Any]:
    if status is None:
        return {"state": "stopped", "symbols": [], "provider": None}
    return {
        "state": status.state,
        "provider": status.provider,
        "feed": status.feed,
        "symbols": status.symbols,
        "connected_at": status.connected_at.isoformat() if status.connected_at else None,
        "last_message_at": status.last_message_at.isoformat() if status.last_message_at else None,
        "reconnect_count": status.reconnect_count,
        "messages_received": status.messages_received,
        "last_error": status.last_error,
    }


class StreamService:
    def __init__(
        self,
        db: Database,
        providers: ProviderManager,
        hub: Hub,
        settings: Settings,
        *,
        idle_stop_seconds: float = IDLE_STOP_SECONDS,
        coalesce_interval: float = COALESCE_INTERVAL,
    ) -> None:
        self._db = db
        self._providers = providers
        self._hub = hub
        self._settings = settings
        self._idle_stop_seconds = idle_stop_seconds
        self._coalesce_interval = coalesce_interval
        self._stream: MarketStream | None = None
        self._provider: MarketDataProvider | None = None
        self._refs: dict[str, set[str]] = {}
        self._lock = asyncio.Lock()
        self._idle_task: asyncio.Task[None] | None = None
        self._last_status: StreamStatus | None = None
        self._last_auth_failure = 0.0
        # coalescing
        self._pending: dict[str, dict[str, Any]] = {}
        self._last_sent: dict[str, float] = {}
        self._timers: dict[str, asyncio.TimerHandle] = {}

    # ------------------------------------------------------------------ public
    def status(self) -> dict[str, Any]:
        live = self._stream.status() if self._stream else self._last_status
        payload = status_payload(live)
        payload["subscribers"] = {s: len(c) for s, c in self._refs.items()}
        return payload

    async def acquire(self, client_id: str, symbol: str) -> None:
        async with self._lock:
            self._cancel_idle()
            stream = await self._ensure_stream()
            if symbol not in self._refs:
                await stream.subscribe([symbol])  # may raise (symbol limit)
                self._refs[symbol] = set()
            self._refs[symbol].add(client_id)
        self._publish_status()

    async def release(self, client_id: str, symbol: str) -> None:
        async with self._lock:
            clients = self._refs.get(symbol)
            if not clients or client_id not in clients:
                return
            clients.discard(client_id)
            if not clients:
                del self._refs[symbol]
                if self._stream:
                    with contextlib.suppress(Exception):
                        await self._stream.unsubscribe([symbol])
            if not self._refs:
                self._schedule_idle_stop()
        self._publish_status()

    async def release_client(self, client_id: str) -> None:
        for symbol in [s for s, c in self._refs.items() if client_id in c]:
            await self.release(client_id, symbol)

    async def reset(self) -> None:
        """Credentials changed: drop the upstream connection; clients re-subscribe on demand."""
        async with self._lock:
            await self._teardown()
            self._refs.clear()
        self._publish_status()

    async def shutdown(self) -> None:
        async with self._lock:
            self._cancel_idle()
            for timer in self._timers.values():
                timer.cancel()
            self._timers.clear()
            await self._teardown()

    # ------------------------------------------------------------------ internals
    def _publish_status(self) -> None:
        """Tell subscribers about service-level changes (symbols added/removed, stream started or
        stopped) - not only the provider stream's own events - so the UI never shows stale state."""
        self._hub.publish("stream.status", self.status())

    def _owner_user_id(self) -> int | None:
        with self._db.session_scope() as session:
            return session.scalar(
                select(func.min(models.User.id)).where(
                    models.User.is_admin.is_(True), models.User.is_active.is_(True)
                )
            )

    async def _ensure_stream(self) -> MarketStream:
        owner = await asyncio.to_thread(self._owner_user_id)
        if owner is None:
            raise ProviderNotConfigured("No user account exists yet")
        provider = await asyncio.to_thread(self._providers.provider_for, owner)  # may raise

        stream = self._stream
        needs_rebuild = stream is None or self._provider is not provider
        if stream is not None and not needs_rebuild:
            state = stream.status().state
            if state in ("auth_failed", "error", "stopped"):
                if (
                    state == "auth_failed"
                    and time.monotonic() - self._last_auth_failure < REBUILD_BACKOFF_AFTER_AUTH_FAILURE
                ):
                    raise ProviderAuthError(stream.status().last_error or "Stream authentication failed")
                needs_rebuild = True
        if needs_rebuild:
            previous = list(self._refs)
            await self._teardown()
            stream = provider.create_stream(self._on_event, max_symbols=self._settings.max_stream_symbols)
            self._provider = provider
            self._stream = stream
            await stream.start()
            if previous:
                await stream.subscribe(previous)
        assert stream is not None
        return stream

    async def _teardown(self) -> None:
        stream, self._stream, self._provider = self._stream, None, None
        if stream is not None:
            self._last_status = stream.status()
            with contextlib.suppress(Exception):
                await stream.stop()
            self._last_status = stream.status()

    def _schedule_idle_stop(self) -> None:
        self._cancel_idle()
        self._idle_task = asyncio.create_task(self._idle_stop())

    def _cancel_idle(self) -> None:
        if self._idle_task and not self._idle_task.done() and self._idle_task is not asyncio.current_task():
            self._idle_task.cancel()
        self._idle_task = None

    async def _idle_stop(self) -> None:
        try:
            await asyncio.sleep(self._idle_stop_seconds)
        except asyncio.CancelledError:
            return
        async with self._lock:
            if not self._refs:
                log.info("stopping market stream after idle period")
                await self._teardown()
                self._publish_status()

    # ------------------------------------------------------------------ events
    async def _on_event(self, event: StreamEvent) -> None:
        if event.kind == "quote" and event.quote:
            q = event.quote
            self._coalesce(
                f"quote:{event.symbol}",
                {
                    "symbol": q.symbol,
                    "ts": q.ts.isoformat(),
                    "bid": q.bid_price,
                    "bid_size": q.bid_size,
                    "ask": q.ask_price,
                    "ask_size": q.ask_size,
                    "mid": q.mid,
                    "spread": q.spread,
                    "feed": q.feed,
                },
            )
        elif event.kind == "trade" and event.trade:
            t = event.trade
            self._coalesce(
                f"trade:{event.symbol}",
                {"symbol": t.symbol, "ts": t.ts.isoformat(), "price": t.price, "size": t.size},
            )
        elif event.kind == "status" and event.status:
            self._last_status = event.status
            if event.status.state == "auth_failed":
                self._last_auth_failure = time.monotonic()
            self._hub.publish("stream.status", status_payload(event.status))

    def _coalesce(self, topic: str, payload: dict[str, Any]) -> None:
        loop = asyncio.get_running_loop()
        now = loop.time()
        elapsed = now - self._last_sent.get(topic, 0.0)
        if elapsed >= self._coalesce_interval and topic not in self._timers:
            self._last_sent[topic] = now
            self._hub.publish(topic, payload)
            return
        self._pending[topic] = payload  # keep only the newest
        if topic not in self._timers:
            self._timers[topic] = loop.call_later(
                max(0.0, self._coalesce_interval - elapsed), self._flush, topic
            )

    def _flush(self, topic: str) -> None:
        self._timers.pop(topic, None)
        payload = self._pending.pop(topic, None)
        if payload is not None:
            self._last_sent[topic] = asyncio.get_running_loop().time()
            self._hub.publish(topic, payload)
