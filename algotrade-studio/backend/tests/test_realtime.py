"""Hub, StreamService and the /ws endpoint."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.core.security import create_access_token
from app.main import create_app
from app.marketdata.base import StreamEvent, StreamStatus
from app.marketdata.errors import InvalidProviderRequest, ProviderAuthError, ProviderNotConfigured
from app.marketdata.types import Quote, Trade
from app.realtime.hub import MAX_TOPICS_PER_CLIENT, Hub, HubClient
from app.services.stream_service import StreamService
from tests.conftest import STRONG_PASSWORD, make_settings
from tests.fakes.provider import T0, make_registry

KEY, SECRET = "PKABCDEFGHIJKLMNOP12", "secret-0123456789abcdef"


# ============================================================================== hub
def test_topic_validation():
    for ok in ("system.status", "stream.status", "quote:AAPL", "trade:BRK.B", "quote:BF-B"):
        assert Hub.valid_topic(ok), ok
    for bad in (
        "",
        "quote:",
        "quote:aapl",
        "admin",
        "quote:A B",
        "quote:" + "A" * 20,
        "system.status ",
        "*",
        "quote:*",
    ):
        assert not Hub.valid_topic(bad), bad


async def test_publish_reaches_only_subscribers():
    hub = Hub()
    a, b = HubClient("a", 1), HubClient("b", 1)
    for c in (a, b):
        hub.add_client(c)
    hub.subscribe(a, "quote:AAPL")
    hub.subscribe(b, "quote:MSFT")
    assert hub.publish("quote:AAPL", {"bid": 1}) == 1
    assert a.queue.get_nowait() == {"type": "event", "topic": "quote:AAPL", "data": {"bid": 1}}
    assert b.queue.empty()
    hub.unsubscribe(a, "quote:AAPL")
    assert hub.publish("quote:AAPL", {}) == 0 and not hub.has_subscribers("quote:AAPL")


async def test_slow_clients_lose_oldest_messages_never_block_the_publisher():
    hub = Hub()
    client = HubClient("slow", 1, queue=asyncio.Queue(maxsize=3))
    hub.add_client(client)
    hub.subscribe(client, "quote:AAPL")
    for i in range(10):
        hub.publish("quote:AAPL", {"i": i})  # never blocks, never raises
    received = [client.queue.get_nowait()["data"]["i"] for _ in range(3)]
    assert received == [7, 8, 9] and client.dropped == 7  # newest kept


async def test_removing_a_client_cleans_up_all_its_topics():
    hub = Hub()
    c = HubClient("c", 1)
    hub.add_client(c)
    hub.subscribe(c, "system.status")
    hub.subscribe(c, "quote:AAPL")
    hub.remove_client(c)
    assert (
        hub.client_count == 0
        and not hub.has_subscribers("system.status")
        and not hub.has_subscribers("quote:AAPL")
    )


def test_topic_count_per_client_is_capped():
    hub = Hub()
    c = HubClient("c", 1)
    for i in range(MAX_TOPICS_PER_CLIENT):
        hub.subscribe(c, f"quote:S{i}")
    with pytest.raises(ValueError, match="too many"):
        hub.subscribe(c, "quote:EXTRA")
    with pytest.raises(ValueError, match="invalid topic"):
        hub.subscribe(c, "bad topic")


# ============================================================================== StreamService
@pytest.fixture
def env(app, world, settings):
    """Admin user + saved paper credentials, and a StreamService with fast timers."""
    from app.db import models

    with app.state.db.session_scope() as s:
        user = models.User(username="owner", password_hash="x", is_admin=True)
        s.add(user)
        s.flush()
        uid = user.id
    app.state.credentials.upsert(uid, "alpaca", "paper", KEY, SECRET)
    hub = Hub()
    service = StreamService(
        app.state.db, app.state.providers, hub, settings, idle_stop_seconds=0.15, coalesce_interval=0.05
    )
    return type("Env", (), {"app": app, "world": world, "hub": hub, "service": service, "uid": uid})


async def test_refcounting_subscribes_once_and_unsubscribes_with_last_client(env):
    await env.service.acquire("c1", "AAPL")
    await env.service.acquire("c2", "AAPL")
    await env.service.acquire("c2", "MSFT")
    (stream,) = env.world.streams
    assert stream.started and stream.symbols == ["AAPL", "MSFT"]
    assert env.service.status()["subscribers"] == {"AAPL": 2, "MSFT": 1}

    await env.service.release("c1", "AAPL")
    assert "AAPL" in stream.symbols  # c2 still wants it
    await env.service.release("c2", "AAPL")
    assert stream.symbols == ["MSFT"]
    await env.service.release_client("c2")
    assert stream.symbols == [] and env.service.status()["subscribers"] == {}
    await env.service.shutdown()


async def test_upstream_connection_is_stopped_after_idle_and_recreated_on_demand(env):
    await env.service.acquire("c1", "AAPL")
    first = env.world.streams[0]
    await env.service.release("c1", "AAPL")
    await asyncio.sleep(0.4)
    assert first.stopped  # not holding a provider connection slot while nobody watches
    await env.service.acquire("c1", "AAPL")
    assert len(env.world.streams) == 2 and env.world.streams[1].started
    await env.service.shutdown()


async def test_new_subscriber_cancels_pending_idle_stop(env):
    await env.service.acquire("c1", "AAPL")
    await env.service.release("c1", "AAPL")
    await asyncio.sleep(0.05)
    await env.service.acquire("c2", "MSFT")  # arrives inside the idle window
    await asyncio.sleep(0.4)
    assert len(env.world.streams) == 1 and not env.world.streams[0].stopped
    await env.service.shutdown()


async def test_symbol_limit_error_propagates_and_leaves_no_phantom_reference(env, settings):
    env.service._settings = settings.model_copy(update={"max_stream_symbols": 1})
    await env.service.acquire("c1", "AAPL")
    with pytest.raises(InvalidProviderRequest):
        await env.service.acquire("c1", "MSFT")
    assert env.service.status()["subscribers"] == {"AAPL": 1}
    await env.service.shutdown()


async def test_no_credentials_means_not_configured(app, settings):
    from app.db import models

    with app.state.db.session_scope() as s:
        s.add(models.User(username="o", password_hash="x", is_admin=True))
    service = StreamService(app.state.db, app.state.providers, Hub(), settings)
    with pytest.raises(ProviderNotConfigured):
        await service.acquire("c", "AAPL")


async def test_no_users_means_not_configured(app, settings):
    service = StreamService(app.state.db, app.state.providers, Hub(), settings)
    with pytest.raises(ProviderNotConfigured):
        await service.acquire("c", "AAPL")


async def test_quote_and_trade_events_reach_hub_subscribers(env):
    client = HubClient("browser", 1)
    env.hub.add_client(client)
    env.hub.subscribe(client, "quote:AAPL")
    env.hub.subscribe(client, "trade:AAPL")
    await env.service.acquire("browser", "AAPL")
    stream = env.world.streams[0]
    quote = Quote(
        symbol="AAPL",
        ts=T0,
        bid_price=190.1,
        bid_size=1,
        ask_price=190.2,
        ask_size=2,
        provider="alpaca",
        feed="iex",
    )
    await stream.emit(StreamEvent(kind="quote", symbol="AAPL", quote=quote))
    await stream.emit(
        StreamEvent(
            kind="trade",
            symbol="AAPL",
            trade=Trade(symbol="AAPL", ts=T0, price=190.15, size=100, provider="alpaca"),
        )
    )
    q = client.queue.get_nowait()
    t = client.queue.get_nowait()
    assert (
        q["topic"] == "quote:AAPL" and q["data"]["bid"] == 190.1 and q["data"]["mid"] == pytest.approx(190.15)
    )
    assert q["data"]["ts"].startswith("2025-01-02T14:30:00")
    assert t["topic"] == "trade:AAPL" and t["data"]["price"] == 190.15
    await env.service.shutdown()


async def test_quote_bursts_are_coalesced_and_the_latest_value_always_wins(env):
    client = HubClient("browser", 1)
    env.hub.add_client(client)
    env.hub.subscribe(client, "quote:AAPL")
    await env.service.acquire("browser", "AAPL")
    stream = env.world.streams[0]
    for i in range(100):
        q = Quote(
            symbol="AAPL",
            ts=T0,
            bid_price=100 + i,
            bid_size=1,
            ask_price=101 + i,
            ask_size=1,
            provider="alpaca",
        )
        await stream.emit(StreamEvent(kind="quote", symbol="AAPL", quote=q))
    await asyncio.sleep(0.2)  # let the trailing flush fire
    bids = []
    while not client.queue.empty():
        bids.append(client.queue.get_nowait()["data"]["bid"])
    assert 1 <= len(bids) <= 4, bids  # 100 ticks collapsed
    assert bids[-1] == 199  # and the final one is the newest, not a stale intermediate
    await env.service.shutdown()


async def test_status_events_are_forwarded_and_auth_failure_blocks_immediate_rebuild(env):
    client = HubClient("browser", 1)
    env.hub.add_client(client)
    env.hub.subscribe(client, "stream.status")
    await env.service.acquire("browser", "AAPL")
    while not client.queue.empty():  # drop the service's own "connected" status from acquire()
        client.queue.get_nowait()
    stream = env.world.streams[0]
    failed = StreamStatus(state="auth_failed", provider="alpaca", feed="iex", last_error="auth failed")
    stream.state = "auth_failed"
    await stream.emit(StreamEvent(kind="status", status=failed))
    msg = client.queue.get_nowait()
    assert msg["topic"] == "stream.status" and msg["data"]["state"] == "auth_failed"
    with pytest.raises(ProviderAuthError):  # don't hammer the provider with a known-bad credential
        await env.service.acquire("browser", "MSFT")
    await env.service.shutdown()


async def test_credential_change_resets_the_stream(env):
    await env.service.acquire("c1", "AAPL")
    first = env.world.streams[0]
    await env.service.reset()
    assert first.stopped and env.service.status()["subscribers"] == {}
    env.app.state.providers.invalidate()
    await env.service.acquire("c1", "AAPL")
    assert len(env.world.streams) == 2
    await env.service.shutdown()


async def test_provider_change_rebuilds_stream_and_resubscribes_existing_symbols(env):
    await env.service.acquire("c1", "AAPL")
    env.app.state.credentials.upsert(
        env.uid, "alpaca", "paper", "PKNEWNEWNEWNEW123456", "new-secret-0123456789"
    )
    await env.service.acquire("c2", "MSFT")  # provider instance changed under us
    old, new = env.world.streams
    assert old.stopped and set(new.symbols) == {"AAPL", "MSFT"}
    await env.service.shutdown()


# ============================================================================== /ws
def ws_login(client: TestClient) -> str:
    resp = client.post("/api/auth/register", json={"username": "trader", "password": STRONG_PASSWORD})
    assert resp.status_code == 201
    return resp.json()["access_token"]


def authed(client: TestClient, token: str, origin: str | None = "http://localhost:5173"):
    ws = client.websocket_connect("/ws", headers={"origin": origin} if origin else {})
    return ws


def handshake(ws, token: str) -> dict:
    ws.send_text(json.dumps({"type": "auth", "token": token}))
    return ws.receive_json()


def save_creds(client: TestClient, token: str) -> None:
    resp = client.put(
        "/api/credentials/alpaca/paper", headers={"Authorization": f"Bearer {token}"},
        json={"api_key": KEY, "api_secret": SECRET},
    )  # fmt: skip
    assert resp.status_code == 200


def test_ws_requires_authentication_as_first_message(client):
    ws_login(client)
    with authed(client, "") as ws:
        ws.send_text(json.dumps({"type": "subscribe", "topics": ["system.status"]}))  # no auth first
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_text()
        assert exc.value.code == 4401


@pytest.mark.parametrize(
    "payload",
    [
        "not json",
        '{"type":"auth"}',
        '{"type":"auth","token":123}',
        '{"type":"auth","token":"bad.token.here"}',
        "[]",
    ],
)
def test_ws_rejects_malformed_or_invalid_auth(client, payload):
    ws_login(client)
    with authed(client, "") as ws:
        ws.send_text(payload)
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_text()
        assert exc.value.code == 4401


def test_ws_rejects_token_of_disabled_account(client, app):
    from sqlalchemy import select

    from app.db import models

    token = ws_login(client)
    with app.state.db.session_scope() as s:
        s.scalar(select(models.User)).is_active = False
    with authed(client, token) as ws:
        ws.send_text(json.dumps({"type": "auth", "token": token}))
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_text()
        assert exc.value.code == 4401


def test_ws_unauthenticated_client_times_out(client, monkeypatch):
    import app.api.ws as ws_module

    monkeypatch.setattr(ws_module, "AUTH_TIMEOUT_SECONDS", 0.2)
    ws_login(client)
    with authed(client, "") as ws, pytest.raises(WebSocketDisconnect) as exc:
        ws.receive_text()  # we never send anything
    assert exc.value.code == 4401


def test_ws_rejects_foreign_origin(client):
    token = ws_login(client)
    with pytest.raises(WebSocketDisconnect), authed(client, token, origin="http://evil.example") as ws:
        ws.send_text(json.dumps({"type": "auth", "token": token}))


def test_ws_allows_configured_origin_and_non_browser_clients(client):
    token = ws_login(client)
    for origin in ("http://localhost:5173", None):
        with authed(client, token, origin=origin) as ws:
            ready = handshake(ws, token)
            assert ready["type"] == "ready" and "system.status" in ready["topics"]


def test_ws_ping_pong_and_bad_messages(client):
    token = ws_login(client)
    with authed(client, token) as ws:
        handshake(ws, token)
        ws.send_text(json.dumps({"type": "ping"}))
        assert ws.receive_json() == {"type": "pong"}
        ws.send_text("garbage")
        assert ws.receive_json()["code"] == "bad_message"
        ws.send_text(json.dumps({"type": "nope"}))
        assert ws.receive_json()["code"] == "unknown_type"
        ws.send_text(json.dumps({"type": "subscribe", "topics": "system.status"}))
        assert ws.receive_json()["code"] == "bad_topics"


def test_ws_system_status_snapshot_then_periodic_updates(client):
    token = ws_login(client)
    with authed(client, token) as ws:
        handshake(ws, token)
        ws.send_text(json.dumps({"type": "subscribe", "topics": ["system.status"]}))
        first = ws.receive_json()
        assert first["topic"] == "system.status" and first["data"]["database"]["ok"] is True
        assert ws.receive_json() == {"type": "subscribed", "topics": ["system.status"]}
        second = ws.receive_json()  # periodic push (interval 0.2s in tests)
        assert second["type"] == "event" and second["data"]["server_time"] >= first["data"]["server_time"]
        assert "safety" in second["data"] and "secret" not in json.dumps(second).lower()


def test_ws_invalid_and_unknown_topics_rejected(client):
    token = ws_login(client)
    with authed(client, token) as ws:
        handshake(ws, token)
        ws.send_text(json.dumps({"type": "subscribe", "topics": ["admin.secrets", "quote:*"]}))
        assert [ws.receive_json()["code"] for _ in range(2)] == ["invalid_topic", "invalid_topic"]


def test_ws_market_subscription_without_credentials_is_a_clear_error_not_fake_data(client):
    token = ws_login(client)
    with authed(client, token) as ws:
        handshake(ws, token)
        ws.send_text(json.dumps({"type": "subscribe", "topics": ["quote:AAPL"]}))
        err = ws.receive_json()
        assert (
            err["type"] == "error"
            and err["code"] == "provider_not_configured"
            and err["topic"] == "quote:AAPL"
        )


def test_ws_end_to_end_quote_delivery_and_upstream_cleanup(client, world):
    token = ws_login(client)
    save_creds(client, token)
    with authed(client, token) as ws:
        handshake(ws, token)
        ws.send_text(json.dumps({"type": "subscribe", "topics": ["quote:AAPL", "trade:AAPL"]}))
        assert ws.receive_json() == {"type": "subscribed", "topics": ["quote:AAPL", "trade:AAPL"]}
        (stream,) = world.streams
        assert stream.symbols == ["AAPL"]  # one upstream subscription serves both topics

        quote = Quote(
            symbol="AAPL",
            ts=T0,
            bid_price=190.1,
            bid_size=1,
            ask_price=190.2,
            ask_size=2,
            provider="alpaca",
            feed="iex",
        )
        client.portal.call(stream.emit, StreamEvent(kind="quote", symbol="AAPL", quote=quote))
        msg = ws.receive_json()
        assert msg["type"] == "event" and msg["topic"] == "quote:AAPL" and msg["data"]["ask"] == 190.2

        ws.send_text(json.dumps({"type": "unsubscribe", "topics": ["quote:AAPL"]}))
        assert ws.receive_json()["type"] == "unsubscribed"
        assert stream.symbols == ["AAPL"]  # trade:AAPL still active
        ws.send_text(json.dumps({"type": "unsubscribe", "topics": ["trade:AAPL"]}))
        ws.receive_json()
        assert stream.symbols == []  # last topic gone -> upstream symbol released

    # a client that just disappears must also release its upstream symbols
    with authed(client, token) as ws:
        handshake(ws, token)
        ws.send_text(json.dumps({"type": "subscribe", "topics": ["quote:MSFT"]}))
        ws.receive_json()
        assert "MSFT" in client.app.state.stream_service.status()["subscribers"]
    deadline = time.time() + 3
    while client.app.state.stream_service.status()["subscribers"] and time.time() < deadline:
        time.sleep(0.05)
    assert client.app.state.stream_service.status()["subscribers"] == {}


def test_ws_token_expiry_closes_the_connection(client, settings):
    token = ws_login(client)
    short = create_access_token(
        settings, 1, now=datetime.now(UTC) - timedelta(minutes=59, seconds=58)
    )  # ~2s left
    with authed(client, short) as ws:
        assert handshake(ws, short)["type"] == "ready"
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_text()
        assert exc.value.code == 4403
    assert token  # the long-lived token from registration is unaffected


def test_ws_message_flood_is_disconnected(client):
    token = ws_login(client)
    with authed(client, token) as ws:
        handshake(ws, token)
        for _ in range(60):
            try:
                ws.send_text(json.dumps({"type": "ping"}))
            except Exception:
                break
        with pytest.raises(WebSocketDisconnect) as exc:
            for _ in range(80):
                ws.receive_text()
        assert exc.value.code == 1008


def test_ws_oversized_message_is_disconnected(client):
    token = ws_login(client)
    with authed(client, token) as ws:
        handshake(ws, token)
        ws.send_text(json.dumps({"type": "ping", "pad": "x" * 10_000}))
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_text()
        assert exc.value.code == 1008


def test_ws_connection_cap(tmp_path, world):
    from app.db.base import Base

    app = create_app(make_settings(tmp_path, max_ws_connections=1), registry=make_registry(world))
    Base.metadata.create_all(app.state.db.engine)
    with TestClient(app) as c:
        token = ws_login(c)
        with authed(c, token) as first:
            assert handshake(first, token)["type"] == "ready"
            with pytest.raises(WebSocketDisconnect), authed(c, token) as second:
                second.send_text(json.dumps({"type": "auth", "token": token}))
        with authed(c, token) as again:  # slot freed after the first disconnects
            assert handshake(again, token)["type"] == "ready"


async def test_service_level_changes_are_published_to_status_subscribers(env):
    """The UI must not depend on the provider stream happening to emit a status event."""
    client = HubClient("browser", 1)
    env.hub.add_client(client)
    env.hub.subscribe(client, "stream.status")

    await env.service.acquire("c1", "AAPL")
    msg = client.queue.get_nowait()
    assert msg["topic"] == "stream.status"
    assert msg["data"]["state"] == "connected" and msg["data"]["subscribers"] == {"AAPL": 1}

    await env.service.release("c1", "AAPL")
    msg = client.queue.get_nowait()
    assert msg["data"]["subscribers"] == {}

    await env.service.acquire("c1", "MSFT")
    while not client.queue.empty():
        client.queue.get_nowait()
    await env.service.reset()
    assert client.queue.get_nowait()["data"]["subscribers"] == {}
    await env.service.shutdown()
