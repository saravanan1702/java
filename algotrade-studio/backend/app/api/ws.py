"""Authenticated WebSocket endpoint.

Security properties:
* The handshake is rejected unless the browser ``Origin`` is in the CORS allow-list
  (cross-site WebSocket hijacking protection). Non-browser clients send no Origin.
* The token is sent in the FIRST message, not the URL, so it never lands in access logs
  or browser history. The client has 5 seconds to authenticate.
* The connection is closed when the token expires.
* Limits: connection count, topics per client, message size and message rate.

Protocol (JSON):
  client -> {"type":"auth","token":"..."}            first message
  server -> {"type":"ready", ...}
  client -> {"type":"subscribe","topics":["system.status","quote:AAPL"]}
  client -> {"type":"unsubscribe","topics":[...]}
  client -> {"type":"ping"}
  server -> {"type":"event","topic":...,"data":{...}} | {"type":"subscribed"|"pong"|"error",...}
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool

from app.core.errors import AppError
from app.core.security import TokenError, decode_access_token
from app.db import models
from app.realtime.hub import Hub, HubClient
from app.services.status import build_status

log = logging.getLogger(__name__)
router = APIRouter()

AUTH_TIMEOUT_SECONDS = 5
MAX_MESSAGE_BYTES = 4096
MAX_MESSAGES_PER_SECOND = 20

CLOSE_UNAUTHORIZED = 4401
CLOSE_TOKEN_EXPIRED = 4403


def _load_active_user(db: Any, user_id: int) -> bool:
    with db.session_scope() as session:
        user = session.get(models.User, user_id)
        return bool(user and user.is_active)


async def _authenticate(ws: WebSocket) -> tuple[int, datetime] | None:
    try:
        raw = await asyncio.wait_for(ws.receive_text(), timeout=AUTH_TIMEOUT_SECONDS)
        if len(raw) > MAX_MESSAGE_BYTES:
            return None
        message = json.loads(raw)
        if not isinstance(message, dict) or message.get("type") != "auth":
            return None
        token = message.get("token")
        if not isinstance(token, str):
            return None
        claims = decode_access_token(ws.app.state.settings, token)
        if not await run_in_threadpool(_load_active_user, ws.app.state.db, claims.user_id):
            return None
        return claims.user_id, claims.expires_at
    except (TimeoutError, json.JSONDecodeError, TokenError, WebSocketDisconnect):
        return None


@router.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    app = ws.app
    settings, hub, streams = app.state.settings, app.state.hub, app.state.stream_service

    origin = ws.headers.get("origin")
    if origin is not None and origin not in settings.cors_origins:
        log.warning("websocket rejected: origin %r not allowed", origin)
        await ws.close(code=1008)
        return
    if hub.client_count >= settings.max_ws_connections:
        await ws.close(code=1013)  # try again later
        return

    await ws.accept()
    auth = await _authenticate(ws)
    if auth is None:
        with contextlib.suppress(Exception):
            await ws.close(code=CLOSE_UNAUTHORIZED)
        return
    user_id, expires_at = auth

    client = HubClient(id=uuid.uuid4().hex, user_id=user_id)
    hub.add_client(client)
    hub.send_to(
        client,
        {
            "type": "ready",
            "server_time": datetime.now(UTC).isoformat(),
            "topics": ["system.status", "stream.status", "quote:<SYMBOL>", "trade:<SYMBOL>"],
        },
    )
    writer = asyncio.create_task(_writer(ws, client))
    try:
        await _reader(ws, hub, streams, client, app, expires_at)
    except WebSocketDisconnect:
        pass
    except Exception:
        log.exception("websocket handler error")
    finally:
        writer.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await writer
        hub.remove_client(client)
        await streams.release_client(client.id)


async def _writer(ws: WebSocket, client: HubClient) -> None:
    while True:
        message = await client.queue.get()
        await ws.send_json(message)


async def _reader(
    ws: WebSocket, hub: Hub, streams: Any, client: HubClient, app: Any, expires_at: datetime
) -> None:
    window_start, window_count = time.monotonic(), 0
    while True:
        remaining = (expires_at - datetime.now(UTC)).total_seconds()
        if remaining <= 0:
            await ws.close(code=CLOSE_TOKEN_EXPIRED)
            return
        try:
            raw = await asyncio.wait_for(ws.receive_text(), timeout=min(remaining, 60))
        except TimeoutError:
            continue  # re-check token expiry
        now = time.monotonic()
        if now - window_start >= 1:
            window_start, window_count = now, 0
        window_count += 1
        if window_count > MAX_MESSAGES_PER_SECOND or len(raw) > MAX_MESSAGE_BYTES:
            await ws.close(code=1008)
            return
        try:
            message = json.loads(raw)
            kind = message["type"]
        except (json.JSONDecodeError, KeyError, TypeError):
            hub.send_to(
                client, {"type": "error", "code": "bad_message", "message": "Expected JSON with a 'type'"}
            )
            continue

        if kind == "ping":
            hub.send_to(client, {"type": "pong"})
        elif kind == "subscribe":
            await _subscribe(hub, streams, client, app, message.get("topics"))
        elif kind == "unsubscribe":
            await _unsubscribe(hub, streams, client, message.get("topics"))
        else:
            hub.send_to(
                client, {"type": "error", "code": "unknown_type", "message": f"Unknown type {kind!r}"}
            )


def _topic_list(value: Any) -> list[str] | None:
    if isinstance(value, list) and all(isinstance(t, str) for t in value) and len(value) <= 60:
        return value
    return None


def _symbol_of(topic: str) -> str | None:
    kind, _, symbol = topic.partition(":")
    return symbol if kind in ("quote", "trade") and symbol else None


async def _subscribe(hub: Hub, streams: Any, client: HubClient, app: Any, topics: Any) -> None:
    topic_list = _topic_list(topics)
    if topic_list is None:
        hub.send_to(
            client, {"type": "error", "code": "bad_topics", "message": "topics must be a list of strings"}
        )
        return
    accepted: list[str] = []
    for topic in topic_list:
        if not hub.valid_topic(topic):
            hub.send_to(
                client, {"type": "error", "topic": topic, "code": "invalid_topic", "message": "Unknown topic"}
            )
            continue
        symbol = _symbol_of(topic)
        try:
            if symbol:
                await streams.acquire(client.id, symbol)
            hub.subscribe(client, topic)
        except AppError as exc:
            hub.send_to(client, {"type": "error", "topic": topic, "code": exc.code, "message": exc.message})
            continue
        except ValueError as exc:
            hub.send_to(
                client, {"type": "error", "topic": topic, "code": "subscribe_failed", "message": str(exc)}
            )
            continue
        accepted.append(topic)
        if topic == "system.status":  # don't make the UI wait for the next periodic push
            snapshot = await run_in_threadpool(build_status, app.state, None)
            hub.send_to(client, {"type": "event", "topic": topic, "data": snapshot})
        elif topic == "stream.status":
            hub.send_to(client, {"type": "event", "topic": topic, "data": streams.status()})
    if accepted:
        hub.send_to(client, {"type": "subscribed", "topics": accepted})


async def _unsubscribe(hub: Hub, streams: Any, client: HubClient, topics: Any) -> None:
    topic_list = _topic_list(topics)
    if topic_list is None:
        return
    touched: set[str] = set()
    for topic in topic_list:
        hub.unsubscribe(client, topic)
        if symbol := _symbol_of(topic):
            touched.add(symbol)
    for symbol in touched:  # release upstream only if neither quote: nor trade: remains
        if f"quote:{symbol}" not in client.topics and f"trade:{symbol}" not in client.topics:
            await streams.release(client.id, symbol)
    hub.send_to(client, {"type": "unsubscribed", "topics": topic_list})
