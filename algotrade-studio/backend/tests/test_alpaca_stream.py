"""Streaming tests: the REAL alpaca-py StockDataStream against a local fake Alpaca server."""

from __future__ import annotations

import asyncio

import pytest
from alpaca.data.live.stock import StockDataStream

from app.marketdata.alpaca.stream import AlpacaQuoteStream, normalize_symbols
from app.marketdata.base import StreamEvent
from app.marketdata.errors import InvalidProviderRequest
from tests.fakes.alpaca_ws import FakeAlpacaStreamServer


class Collector:
    def __init__(self) -> None:
        self.events: list[StreamEvent] = []

    async def __call__(self, event: StreamEvent) -> None:
        self.events.append(event)

    def of(self, kind: str) -> list[StreamEvent]:
        return [e for e in self.events if e.kind == kind]

    def states(self) -> list[str]:
        return [e.status.state for e in self.of("status")]


def make_stream(server: FakeAlpacaStreamServer, collector: Collector, **kw) -> AlpacaQuoteStream:
    stream = AlpacaQuoteStream(
        kw.pop("key", "KEY"), kw.pop("secret", "SECRET"), feed="iex", on_event=collector,
        max_symbols=kw.pop("max_symbols", 5), url_override=server.url, **kw,
    )  # fmt: skip
    stream._stream._reconnect_min_backoff = 0.05  # keep reconnect tests fast (SDK default is 1s)
    stream._stream._reconnect_max_backoff = 0.2
    return stream


def test_sdk_internals_we_rely_on_still_exist():
    """If an alpaca-py upgrade removes these, the stream wrapper must be revisited - fail loudly."""
    required = (
        "_start_ws", "_dispatch", "close", "_run_forever", "stop",
        "subscribe_quotes", "subscribe_trades", "unsubscribe_quotes", "unsubscribe_trades",
    )  # fmt: skip
    for name in required:
        assert hasattr(StockDataStream, name), f"alpaca-py no longer provides StockDataStream.{name}"
    instance = StockDataStream("k", "s")
    assert instance._reconnect_min_backoff > 0 and instance._reconnect_max_backoff > 0


def test_symbol_normalisation_and_validation():
    assert normalize_symbols([" aapl", "MSFT", "aapl", "BRK.B", "bf-b"]) == ["AAPL", "MSFT", "BRK.B", "BF-B"]
    for bad in ["", "A B", "AAPL;DROP", "../etc", "x" * 20, "$AAPL"]:
        with pytest.raises(InvalidProviderRequest):
            normalize_symbols([bad])


async def test_connects_subscribes_and_delivers_quotes_and_trades():
    async with FakeAlpacaStreamServer() as server:
        collector = Collector()
        stream = make_stream(server, collector)
        await stream.start()
        assert stream.status().state == "idle"  # SDK waits for a subscription before connecting
        await stream.subscribe(["AAPL", "msft"])
        await server.wait_for(lambda: server.subscribe_messages)
        await server.wait_for(lambda: stream.status().state == "connected")

        await server.push_quote("AAPL", 190.10, 190.20)
        await server.push_trade("MSFT", 410.5)
        await server.wait_for(lambda: collector.of("quote") and collector.of("trade"))

        quote = collector.of("quote")[0].quote
        assert (quote.symbol, quote.bid_price, quote.ask_price, quote.feed, quote.provider) == (
            "AAPL", 190.10, 190.20, "iex", "alpaca",
        )  # fmt: skip
        assert quote.ts.tzinfo is not None
        assert collector.of("trade")[0].trade.price == 410.5
        status = stream.status()
        assert status.symbols == ["AAPL", "MSFT"] and status.messages_received >= 2
        assert status.connected_at and status.last_message_at and status.last_error is None
        assert set(server.subscribe_messages[-1]["quotes"]) == {"AAPL", "MSFT"}
        await stream.stop()
        assert stream.status().state == "stopped"


async def test_subscribing_while_connected_does_not_deadlock_the_event_loop():
    """The SDK's subscribe_* blocks on run_coroutine_threadsafe(...).result() while connected;
    calling it on the loop thread would hang forever. We must hop to a worker thread."""
    async with FakeAlpacaStreamServer() as server:
        stream = make_stream(server, Collector())
        await stream.start()
        await stream.subscribe(["AAPL"])
        await server.wait_for(lambda: stream.status().state == "connected")
        await asyncio.wait_for(stream.subscribe(["TSLA"]), timeout=3)  # would hang if broken
        await server.wait_for(lambda: any("TSLA" in m.get("quotes", []) for m in server.subscribe_messages))
        await asyncio.wait_for(stream.unsubscribe(["AAPL"]), timeout=3)
        await server.wait_for(lambda: server.unsubscribe_messages)
        assert server.unsubscribe_messages[0]["quotes"] == ["AAPL"]
        assert stream.status().symbols == ["TSLA"]
        await stream.stop()


async def test_reconnects_after_connection_loss_and_resubscribes_everything():
    async with FakeAlpacaStreamServer() as server:
        collector = Collector()
        stream = make_stream(server, collector)
        await stream.start()
        await stream.subscribe(["AAPL", "MSFT"])
        await server.wait_for(lambda: stream.status().state == "connected")
        assert server.connections == 1

        await server.drop_clients()  # network blip
        await server.wait_for(lambda: server.authenticated == 2)  # reconnected + re-authenticated
        await server.wait_for(lambda: stream.status().state == "connected")
        await server.wait_for(lambda: len(server.subscribe_messages) >= 2)
        assert set(server.subscribe_messages[-1]["quotes"]) == {"AAPL", "MSFT"}  # nothing lost

        await server.push_quote("MSFT", 410.0, 410.1)  # data flows again
        await server.wait_for(lambda: collector.of("quote"))
        assert stream.status().reconnect_count == 1
        assert "reconnecting" in collector.states()  # the UI was told, not left showing "live"
        await stream.stop()


async def test_bad_credentials_stop_the_stream_instead_of_retrying_forever():
    async with FakeAlpacaStreamServer(key="RIGHT", secret="RIGHT") as server:
        collector = Collector()
        stream = make_stream(server, collector, key="WRONG", secret="WRONG")
        await stream.start()
        await stream.subscribe(["AAPL"])
        await server.wait_for(lambda: stream.status().state == "auth_failed")
        status = stream.status()
        assert "auth failed" in (status.last_error or "")
        await asyncio.sleep(0.6)  # with backoff 0.05-0.2s an unguarded retry loop would reconnect repeatedly
        assert server.connections == 1, "must not hammer Alpaca with bad credentials"
        assert stream.status().state == "auth_failed"
        assert collector.of("status")[-1].status.state == "auth_failed"
        await stream.stop()


async def test_insufficient_subscription_is_fatal_too():
    async with FakeAlpacaStreamServer(auth_error="insufficient subscription") as server:
        stream = make_stream(server, Collector())
        await stream.start()
        await stream.subscribe(["AAPL"])
        await server.wait_for(lambda: stream.status().state == "auth_failed")
        await asyncio.sleep(0.4)
        assert server.connections == 1
        await stream.stop()


async def test_connection_limit_is_retried_not_fatal():
    """'connection limit exceeded' can clear once the stale session is reaped, so keep trying."""
    async with FakeAlpacaStreamServer(auth_error="connection limit exceeded") as server:
        stream = make_stream(server, Collector())
        await stream.start()
        await stream.subscribe(["AAPL"])
        await server.wait_for(lambda: server.connections >= 3)
        assert stream.status().state in ("reconnecting", "connecting")
        assert "connection limit" in (stream.status().last_error or "")
        await stream.stop()


async def test_server_side_errors_after_auth_are_surfaced():
    async with FakeAlpacaStreamServer(subscribe_error=(405, "symbol limit exceeded")) as server:
        collector = Collector()
        stream = make_stream(server, collector)
        await stream.start()
        await stream.subscribe(["AAPL"])
        await server.wait_for(lambda: "symbol limit exceeded" in (stream.status().last_error or ""))
        assert "405" in stream.status().last_error
        assert stream.status().state == "connected"  # non-fatal: still connected
        await stream.stop()


async def test_local_symbol_limit_is_enforced_without_touching_the_network():
    async with FakeAlpacaStreamServer() as server:
        stream = make_stream(server, Collector(), max_symbols=2)
        await stream.start()
        await stream.subscribe(["AAPL", "MSFT"])
        with pytest.raises(InvalidProviderRequest, match="limit is 2"):
            await stream.subscribe(["TSLA"])
        await stream.subscribe(["AAPL"])  # already subscribed: no-op, not an error
        assert stream.status().symbols == ["AAPL", "MSFT"]
        await stream.stop()


async def test_a_crashing_consumer_does_not_kill_the_connection():
    async with FakeAlpacaStreamServer() as server:
        seen: list[str] = []

        async def flaky(event: StreamEvent) -> None:
            if event.kind in ("quote", "trade"):
                seen.append(event.kind)
                raise RuntimeError("consumer bug")

        stream = AlpacaQuoteStream(
            "KEY", "SECRET", feed="iex", on_event=flaky, max_symbols=5, url_override=server.url
        )
        await stream.start()
        await stream.subscribe(["AAPL"])
        await server.wait_for(lambda: stream.status().state == "connected")
        await server.push_quote("AAPL", 1.0, 1.1)
        await server.push_quote("AAPL", 2.0, 2.1)
        await server.wait_for(lambda: len(seen) == 2)  # second quote still delivered after the first raised
        assert stream.status().state == "connected" and server.connections == 1
        await stream.stop()


async def test_stop_is_clean_and_restartable_object_state():
    async with FakeAlpacaStreamServer() as server:
        stream = make_stream(server, Collector())
        await stream.start()
        await stream.stop()  # stop before any subscription / connection
        assert stream.status().state == "stopped" and server.connections == 0
