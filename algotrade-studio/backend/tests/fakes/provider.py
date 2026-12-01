"""A fake `MarketDataProvider` for API-level tests.

It implements the real provider interface, so routes, services, caching, persistence and
the WebSocket hub run unmodified; only the vendor SDK is replaced. The behaviour is driven
by a shared `FakeWorld` the test can edit (bars, errors, stream events).
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta

from app.core.config import Settings
from app.marketdata.alpaca.provider import ALPACA_CAPABILITIES
from app.marketdata.base import (
    MarketDataProvider,
    MarketStream,
    ProviderCapabilities,
    StreamCallback,
    StreamEvent,
    StreamStatus,
)
from app.marketdata.errors import InvalidProviderRequest, ProviderAuthError, SymbolNotFound
from app.marketdata.registry import ProviderRegistration, ProviderRegistry
from app.marketdata.types import (
    AssetClass,
    Bar,
    Instrument,
    MarketClock,
    ProviderAccountInfo,
    Quote,
    Timeframe,
)

T0 = datetime(2025, 1, 2, 14, 30, tzinfo=UTC)


def make_bars(n: int = 5, *, start: datetime = T0, step_minutes: int = 1, base: float = 100.0) -> list[Bar]:
    return [
        Bar(
            ts=start + timedelta(minutes=i * step_minutes), open=base + i, high=base + i + 1, low=base + i - 1,
            close=base + i + 0.5, volume=1000 + i, trade_count=10, vwap=base + i + 0.2,
        )
        for i in range(n)
    ]  # fmt: skip


class FakeStream(MarketStream):
    def __init__(self, on_event: StreamCallback, max_symbols: int, world: FakeWorld) -> None:
        self.on_event = on_event
        self.max_symbols = max_symbols
        self.world = world
        self.symbols: list[str] = []
        self.started = False
        self.stopped = False
        self.state = "stopped"

    async def start(self) -> None:
        self.started, self.stopped, self.state = True, False, "idle"

    async def stop(self) -> None:
        self.stopped, self.state = True, "stopped"

    async def subscribe(self, symbols: list[str]) -> None:
        for s in symbols:
            if s not in self.symbols:
                if len(self.symbols) >= self.max_symbols:
                    raise InvalidProviderRequest(f"Stream symbol limit is {self.max_symbols}")
                self.symbols.append(s)
        self.state = "connected"

    async def unsubscribe(self, symbols: list[str]) -> None:
        self.symbols = [s for s in self.symbols if s not in symbols]

    def status(self) -> StreamStatus:
        return StreamStatus(state=self.state, provider="alpaca", feed="iex", symbols=list(self.symbols))  # type: ignore[arg-type]

    async def emit(self, event: StreamEvent) -> None:
        await self.on_event(event)


class FakeWorld:
    """Mutable state shared by every FakeProvider the registry builds."""

    def __init__(self) -> None:
        self.bars: list[Bar] = make_bars()
        self.calls: Counter[str] = Counter()
        self.built_with: list[tuple[str, str, str]] = []  # (api_key, api_secret, mode)
        self.verify_result: ProviderAccountInfo | None = None
        self.bad_credentials = False
        self.streams: list[FakeStream] = []
        self.unsupported_options = False


class FakeProvider(MarketDataProvider):
    key = "alpaca"

    def __init__(self, world: FakeWorld, api_key: str, api_secret: str, mode: str) -> None:
        self.world, self.mode = world, mode
        world.built_with.append((api_key, api_secret, mode))

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ALPACA_CAPABILITIES

    def get_bars(
        self, symbol, timeframe: Timeframe, start, end, *, limit=None, feed=None, adjustment=None,
        asset_class=AssetClass.US_EQUITY,
    ) -> list[Bar]:  # fmt: skip
        self.world.calls["get_bars"] += 1
        if self.world.bad_credentials:
            raise ProviderAuthError("Alpaca rejected the credentials")
        return list(self.world.bars)

    def get_latest_quote(self, symbol, *, feed=None, asset_class=AssetClass.US_EQUITY) -> Quote:
        self.world.calls["get_latest_quote"] += 1
        if symbol == "NOPE":
            raise SymbolNotFound("no quote")
        return Quote(symbol=symbol, ts=T0, bid_price=10.0, bid_size=1, ask_price=10.1, ask_size=1,
                     provider="alpaca", feed=feed or "iex")  # fmt: skip

    def get_instrument(self, symbol: str) -> Instrument:
        self.world.calls["get_instrument"] += 1
        if symbol == "NOPE":
            raise SymbolNotFound("asset not found")
        return Instrument(provider="alpaca", symbol=symbol, asset_class=AssetClass.US_EQUITY, exchange="NASDAQ",
                          name=f"{symbol} Inc.", tradable=True)  # fmt: skip

    def search_instruments(self, query, *, limit=20, asset_class=AssetClass.US_EQUITY) -> list[Instrument]:
        self.world.calls["search"] += 1
        return [self.get_instrument(query.upper())]

    def get_market_clock(self) -> MarketClock:
        self.world.calls["clock"] += 1
        return MarketClock(market="US", timestamp=T0, is_open=True, next_open=T0 + timedelta(days=1),
                           next_close=T0 + timedelta(hours=6), source="alpaca")  # fmt: skip

    def list_option_contracts(self, underlying, **kw) -> list[Instrument]:
        if self.world.unsupported_options:
            return super().list_option_contracts(underlying, **kw)
        return [Instrument(provider="alpaca", symbol=f"{underlying}250620C00150000", asset_class=AssetClass.US_OPTION,
                           underlying_symbol=underlying, option_type="call", strike_price=150.0)]  # fmt: skip

    def verify_credentials(self) -> ProviderAccountInfo:
        self.world.calls["verify"] += 1
        return self.world.verify_result or ProviderAccountInfo(
            provider="alpaca", mode=self.mode, account_ok=True, account_status="ACTIVE", currency="USD",  # type: ignore[arg-type]
            trading_blocked=False, account_blocked=False, data_ok=True, data_feed="iex",
        )  # fmt: skip

    def create_stream(self, on_event: StreamCallback, *, max_symbols: int) -> MarketStream:
        stream = FakeStream(on_event, max_symbols, self.world)
        self.world.streams.append(stream)
        return stream


def make_registry(world: FakeWorld) -> ProviderRegistry:
    def factory(api_key: str, api_secret: str, mode: str, settings: Settings) -> MarketDataProvider:
        return FakeProvider(world, api_key, api_secret, mode)

    registry = ProviderRegistry()
    registry.register(ProviderRegistration(key="alpaca", capabilities=ALPACA_CAPABILITIES, factory=factory))
    return registry
