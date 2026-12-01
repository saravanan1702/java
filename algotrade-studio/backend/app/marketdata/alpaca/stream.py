"""Alpaca real-time stream (quotes + trades) with supervised reconnection.

What alpaca-py already does: connects lazily once there is a subscription, reconnects
with exponential backoff (1s -> 30s) after socket errors, and re-sends every
subscription after reconnecting.

What this wrapper adds:
* **State tracking** (connecting / connected / reconnecting / auth_failed ...) and
  counters, exposed to the UI so a dead feed is never silently shown as live.
* **Fatal-error handling**: the SDK retries forever even on bad credentials, which
  would hammer Alpaca and can trip its single-connection limit. Authentication /
  entitlement failures stop the stream and report ``auth_failed``.
* **Server error visibility**: errors received after authentication (for example a
  symbol-limit error) are only logged by the SDK; they are surfaced as ``last_error``.
* **Event-loop safety**: the SDK's ``subscribe_*`` call ``run_coroutine_threadsafe(...)
  .result()`` while connected, which deadlocks if called from the loop's own thread.
  They are therefore always invoked from a worker thread.

The wrapper relies on three SDK internals (``_start_ws``, ``_dispatch``, ``close``);
``tests/test_alpaca_stream.py`` fails loudly if an SDK upgrade removes them.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from alpaca.data.enums import DataFeed
from alpaca.data.live.stock import StockDataStream

from app.marketdata.alpaca.mapping import PROVIDER, quote_from_alpaca, trade_from_alpaca
from app.marketdata.base import MarketStream, StreamCallback, StreamEvent, StreamStatus
from app.marketdata.errors import InvalidProviderRequest

log = logging.getLogger(__name__)

SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,11}$")

# Error text (the SDK raises ValueError(msg) from the auth reply) that retrying cannot fix.
_FATAL_MARKERS = ("auth failed", "not authenticated", "forbidden", "insufficient subscription")


def normalize_symbols(symbols: list[str]) -> list[str]:
    out: list[str] = []
    for raw in symbols:
        symbol = raw.strip().upper()
        if not SYMBOL_RE.match(symbol):
            raise InvalidProviderRequest(f"Invalid stream symbol {raw!r}")
        if symbol not in out:
            out.append(symbol)
    return out


class _ObservableStockDataStream(StockDataStream):
    """StockDataStream that reports lifecycle events to its owner."""

    def __init__(self, *args: Any, owner: AlpacaQuoteStream, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._owner = owner

    async def _start_ws(self) -> None:
        self._owner._on_connecting()
        try:
            await super()._start_ws()
        except Exception as exc:
            self._owner._on_connect_failed(exc)
            raise
        self._owner._on_connected()

    async def close(self) -> None:
        await super().close()
        self._owner._on_closed()

    async def _dispatch(self, msg: dict) -> None:
        if msg.get("T") == "error":
            self._owner._on_server_error(msg)
        await super()._dispatch(msg)


class AlpacaQuoteStream(MarketStream):
    def __init__(
        self,
        api_key: str,
        api_secret: str,
        *,
        feed: str,
        on_event: StreamCallback,
        max_symbols: int,
        url_override: str | None = None,
        data_timeout: float | None = None,
    ) -> None:
        self._on_event = on_event
        self._max_symbols = max_symbols
        self._symbols: list[str] = []
        self._stopping = False
        self._ever_connected = False
        self._task: asyncio.Task[None] | None = None
        self._bg: set[asyncio.Task[Any]] = set()
        self._status = StreamStatus(state="stopped", provider=PROVIDER, feed=feed)
        self._stream = _ObservableStockDataStream(
            api_key,
            api_secret,
            feed=DataFeed(feed),
            url_override=url_override,
            data_timeout=data_timeout,
            owner=self,
        )

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stopping = False
        self._set_state("idle")
        # `_run_forever` is the SDK's documented entry point for running inside an
        # existing event loop. It waits for a first subscription before connecting.
        self._task = asyncio.create_task(self._stream._run_forever(), name="alpaca-stream")
        self._task.add_done_callback(self._on_task_done)

    async def stop(self) -> None:
        self._stopping = True
        self._stream.stop()
        # The SDK only notices the stop flag when its 5s `recv()` poll times out. Closing the
        # socket makes the pending recv() fail immediately so shutdown is prompt instead of
        # blocking callers (credential changes, idle stop, app shutdown) for up to 5 seconds.
        with contextlib.suppress(Exception):
            await self._stream.close()
        task = self._task
        if task:
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=2)
            except (TimeoutError, asyncio.CancelledError):
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
            except Exception:  # noqa: S110 - already recorded by _on_task_done
                pass
        self._task = None
        self._set_state("stopped")

    def status(self) -> StreamStatus:
        return replace(self._status, symbols=list(self._symbols))

    # ------------------------------------------------------------------ subscriptions
    async def subscribe(self, symbols: list[str]) -> None:
        new = [s for s in normalize_symbols(symbols) if s not in self._symbols]
        if not new:
            return
        if len(self._symbols) + len(new) > self._max_symbols:
            raise InvalidProviderRequest(
                f"Stream symbol limit is {self._max_symbols}; "
                f"{len(self._symbols)} already subscribed. Unsubscribe some first."
            )
        # Record first: the SDK registers handlers before it sends the network message,
        # and a reconnect re-sends everything, so a failed send is recoverable.
        self._symbols.extend(new)
        try:
            await asyncio.to_thread(self._stream.subscribe_quotes, self._handle_quote, *new)
            await asyncio.to_thread(self._stream.subscribe_trades, self._handle_trade, *new)
        except Exception as exc:
            self._status.last_error = f"subscribe send failed (will retry on reconnect): {exc}"
            log.warning("alpaca stream subscribe send failed: %s", exc)

    async def unsubscribe(self, symbols: list[str]) -> None:
        targets = [s for s in normalize_symbols(symbols) if s in self._symbols]
        if not targets:
            return
        try:
            await asyncio.to_thread(self._stream.unsubscribe_quotes, *targets)
            await asyncio.to_thread(self._stream.unsubscribe_trades, *targets)
        except Exception as exc:
            log.warning("alpaca stream unsubscribe failed: %s", exc)
        self._symbols = [s for s in self._symbols if s not in targets]

    # ------------------------------------------------------------------ data handlers
    async def _handle_quote(self, raw: Any) -> None:
        self._touch()
        await self._safe_emit(
            StreamEvent(kind="quote", symbol=raw.symbol, quote=quote_from_alpaca(raw, self._status.feed))
        )

    async def _handle_trade(self, raw: Any) -> None:
        self._touch()
        await self._safe_emit(StreamEvent(kind="trade", symbol=raw.symbol, trade=trade_from_alpaca(raw)))

    def _touch(self) -> None:
        self._status.messages_received += 1
        self._status.last_message_at = datetime.now(UTC)

    async def _safe_emit(self, event: StreamEvent) -> None:
        try:
            await self._on_event(event)
        except Exception:
            # A consumer bug must never take the market-data connection down.
            log.exception("stream consumer raised")

    # ------------------------------------------------------------------ lifecycle hooks
    def _set_state(self, state: str, error: str | None = None) -> None:
        changed = state != self._status.state
        self._status.state = state  # type: ignore[assignment]
        if error is not None:
            self._status.last_error = error
        if changed:
            self._publish_status()

    def _publish_status(self) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self._safe_emit(StreamEvent(kind="status", status=self.status())))
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    def _on_connecting(self) -> None:
        self._set_state("reconnecting" if self._ever_connected else "connecting")

    def _on_connected(self) -> None:
        if self._ever_connected:
            self._status.reconnect_count += 1
        self._ever_connected = True
        self._status.connected_at = datetime.now(UTC)
        self._status.last_error = None
        self._set_state("connected")

    def _on_closed(self) -> None:
        if self._stopping or self._status.state in ("auth_failed", "stopped"):
            return
        self._set_state("reconnecting")

    def _on_connect_failed(self, exc: Exception) -> None:
        text = str(exc)
        fatal = any(marker in text.lower() for marker in _FATAL_MARKERS)
        if fatal:
            log.error("alpaca stream authentication/entitlement failure: %s", text)
            self._set_state("auth_failed", f"Alpaca rejected the stream connection: {text}")
            self._stopping = True
            self._stream.stop()  # retrying cannot succeed; stop instead of hammering Alpaca
        else:
            log.warning("alpaca stream connect failed (will retry): %s", text)
            self._set_state("reconnecting", f"connect failed: {text}")

    def _on_server_error(self, msg: dict) -> None:
        text = f"{msg.get('msg')} (code {msg.get('code')})"
        log.error("alpaca stream server error: %s", text)
        self._status.last_error = f"Server error: {text}"
        self._publish_status()

    def _on_task_done(self, task: asyncio.Task[None]) -> None:
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            log.error("alpaca stream task crashed: %r", exc)
            self._set_state("error", f"stream task crashed: {exc!r}")
        elif self._status.state not in ("auth_failed",):
            self._set_state("stopped")
