"""TEST-ONLY server for browser (Playwright) checks of the UI. NOT part of the application.

It runs the real FastAPI app wired to a *synthetic* provider so the chart and the live-quote
WebSocket path can be exercised without network access or broker credentials. Everything
it produces is randomly generated test data. The shipped application has no such mode: with
no real credentials it returns `provider_not_configured` and shows no market data.

Run:  ALGO_JWT_SECRET=... ALGO_ENCRYPTION_KEY=... python -m tests.e2e_server
"""

from __future__ import annotations

import asyncio
import os
import random
import tempfile
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import uvicorn

from app.core.config import Settings
from app.main import create_app
from app.marketdata.base import StreamEvent
from app.marketdata.types import Bar, Quote, Trade
from tests.fakes.provider import FakeWorld, make_registry


def synthetic_bars(days: int = 5, step_minutes: int = 5, seed: int = 7) -> list[Bar]:
    rng = random.Random(seed)
    price = 450.0
    bars: list[Bar] = []
    day = datetime.now(UTC).replace(hour=14, minute=30, second=0, microsecond=0) - timedelta(days=days + 2)
    produced_days = 0
    while produced_days < days:
        day += timedelta(days=1)
        if day.weekday() >= 5:
            continue
        produced_days += 1
        for i in range(78):  # 09:30-16:00 ET in 5-minute bars
            o = price
            c = max(1.0, o + rng.gauss(0, 0.35))
            h = max(o, c) + abs(rng.gauss(0, 0.2))
            lo = min(o, c) - abs(rng.gauss(0, 0.2))
            bars.append(
                Bar(
                    ts=day + timedelta(minutes=step_minutes * i), open=round(o, 2), high=round(h, 2),
                    low=round(lo, 2), close=round(c, 2), volume=float(rng.randint(2_000, 90_000)),
                )
            )  # fmt: skip
            price = c
    return bars


async def emit_synthetic_quotes(world: FakeWorld) -> None:
    rng = random.Random(11)
    mid = 450.0
    while True:
        await asyncio.sleep(0.4)
        mid = max(1.0, mid + rng.gauss(0, 0.08))
        for stream in list(world.streams):
            if stream.stopped:
                continue
            for symbol in list(stream.symbols):
                now = datetime.now(UTC)
                quote = Quote(
                    symbol=symbol, ts=now, bid_price=round(mid - 0.01, 2), bid_size=rng.randint(1, 9) * 100,
                    ask_price=round(mid + 0.01, 2), ask_size=rng.randint(1, 9) * 100, provider="alpaca", feed="iex",
                )  # fmt: skip
                await stream.emit(StreamEvent(kind="quote", symbol=symbol, quote=quote))
                trade = Trade(
                    symbol=symbol,
                    ts=now,
                    price=round(mid, 2),
                    size=rng.randint(1, 5) * 100,
                    provider="alpaca",
                )
                await stream.emit(StreamEvent(kind="trade", symbol=symbol, trade=trade))


def build() -> object:
    tmp = Path(os.environ.get("E2E_DIR") or tempfile.mkdtemp(prefix="algotrade-e2e-"))
    settings = Settings(
        environment="development",
        database_url=f"sqlite:///{(tmp / 'e2e.db').as_posix()}",
        auto_migrate=True,
        jwt_secret=os.environ["ALGO_JWT_SECRET"],
        encryption_key=os.environ["ALGO_ENCRYPTION_KEY"],
        allowed_hosts=["localhost", "127.0.0.1"],
        cors_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        rate_limit_auth_per_minute=1000,
    )  # type: ignore[arg-type]
    world = FakeWorld()
    world.bars = synthetic_bars()
    app = create_app(settings, registry=make_registry(world))
    original = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(a):  # type: ignore[no-untyped-def]
        async with original(a):
            task = asyncio.create_task(emit_synthetic_quotes(world))
            try:
                yield
            finally:
                task.cancel()

    app.router.lifespan_context = lifespan
    return app


if __name__ == "__main__":
    uvicorn.run(build(), host="127.0.0.1", port=int(os.environ.get("PORT", "8000")), log_level="warning")
