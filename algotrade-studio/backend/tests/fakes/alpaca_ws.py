"""A local WebSocket server that speaks Alpaca's market-data stream protocol (msgpack).

Used only by tests, bound to 127.0.0.1, to drive the real alpaca-py client through
connect / auth / subscribe / data / disconnect / reconnect without any network access.
It is test infrastructure - it is never reachable from the application at runtime.
"""

from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime
from typing import Any

import msgpack
from websockets.asyncio.server import ServerConnection, serve


def _pack(messages: list[dict[str, Any]]) -> bytes:
    return msgpack.packb(messages)


def timestamp(dt: datetime | None = None) -> msgpack.Timestamp:
    dt = dt or datetime.now(UTC)
    return msgpack.Timestamp.from_datetime(dt)


class FakeAlpacaStreamServer:
    def __init__(
        self,
        *,
        key: str = "KEY",
        secret: str = "SECRET",  # noqa: S107 (fake test credential)
        auth_error: str | None = None,
        subscribe_error: tuple[int, str] | None = None,
    ) -> None:
        self.key, self.secret = key, secret
        self.auth_error = auth_error
        self.subscribe_error = subscribe_error
        self.connections = 0
        self.authenticated = 0
        self.subscribe_messages: list[dict[str, Any]] = []
        self.unsubscribe_messages: list[dict[str, Any]] = []
        self._clients: set[ServerConnection] = set()
        self._server: Any = None
        self.port = 0

    @property
    def url(self) -> str:
        return f"ws://127.0.0.1:{self.port}"

    async def __aenter__(self) -> FakeAlpacaStreamServer:
        self._server = await serve(self._handler, "127.0.0.1", 0, max_size=2**20)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc: object) -> None:
        self._server.close()
        await self._server.wait_closed()

    async def _handler(self, ws: ServerConnection) -> None:
        self.connections += 1
        await ws.send(_pack([{"T": "success", "msg": "connected"}]))
        try:
            auth = msgpack.unpackb(await ws.recv())
            if self.auth_error or auth.get("key") != self.key or auth.get("secret") != self.secret:
                await ws.send(_pack([{"T": "error", "code": 402, "msg": self.auth_error or "auth failed"}]))
                await ws.close()
                return
            self.authenticated += 1
            await ws.send(_pack([{"T": "success", "msg": "authenticated"}]))
            self._clients.add(ws)
            async for raw in ws:
                data = msgpack.unpackb(raw)
                action = data.get("action")
                if action == "subscribe":
                    self.subscribe_messages.append(data)
                    if self.subscribe_error:
                        code, text = self.subscribe_error
                        await ws.send(_pack([{"T": "error", "code": code, "msg": text}]))
                    else:
                        await ws.send(
                            _pack(
                                [
                                    {
                                        "T": "subscription",
                                        "trades": data.get("trades", []),
                                        "quotes": data.get("quotes", []),
                                        "bars": [],
                                    }
                                ]
                            )
                        )
                elif action == "unsubscribe":
                    self.unsubscribe_messages.append(data)
        except Exception:  # noqa: S110 - connection torn down by the test
            pass
        finally:
            self._clients.discard(ws)

    # ------------------------------------------------------------------ controls
    async def push_quote(self, symbol: str, bid: float, ask: float) -> None:
        message = {
            "T": "q", "S": symbol, "bx": "V", "bp": bid, "bs": 1, "ax": "V", "ap": ask, "as": 2,
            "c": ["R"], "z": "C", "t": timestamp(),
        }  # fmt: skip
        await self._broadcast(_pack([message]))

    async def push_trade(self, symbol: str, price: float, size: int = 100) -> None:
        message = {
            "T": "t",
            "S": symbol,
            "x": "V",
            "p": price,
            "s": size,
            "i": 1,
            "c": ["@"],
            "z": "C",
            "t": timestamp(),
        }
        await self._broadcast(_pack([message]))

    async def _broadcast(self, payload: bytes) -> None:
        for ws in list(self._clients):
            with contextlib.suppress(Exception):
                await ws.send(payload)

    async def drop_clients(self) -> None:
        """Abruptly close every connection (simulates a network blip / server restart)."""
        for ws in list(self._clients):
            with contextlib.suppress(Exception):
                await ws.close(code=1011)

    async def wait_for(self, predicate: Any, timeout: float = 5.0) -> None:
        deadline = asyncio.get_running_loop().time() + timeout
        while not predicate():
            if asyncio.get_running_loop().time() > deadline:
                raise AssertionError("timed out waiting for condition")
            await asyncio.sleep(0.02)
