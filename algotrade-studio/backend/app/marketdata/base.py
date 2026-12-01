"""Provider interface.

A new data source (e.g. an NSE-compatible provider) implements `MarketDataProvider`
and declares what it supports in `ProviderCapabilities`. Anything it does not
implement raises `UnsupportedCapability` - callers check capabilities first and the
UI shows exactly what each provider can and cannot do.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, Field

from app.marketdata.errors import UnsupportedCapability
from app.marketdata.types import (
    AssetClass,
    Bar,
    Instrument,
    MarketClock,
    ProviderAccountInfo,
    Quote,
    Timeframe,
    Trade,
)


class ProviderCapabilities(BaseModel):
    key: str
    display_name: str
    markets: list[str]
    asset_classes: list[AssetClass]
    data_feeds: list[str]
    default_feed: str | None = None
    supports_historical_bars: bool = False
    supports_latest_quote: bool = False
    supports_streaming: bool = False
    supports_instrument_metadata: bool = False
    supports_market_clock: bool = False
    supports_option_contracts: bool = False
    supports_option_bars: bool = False
    supports_paper_trading: bool = False
    #: Capabilities that exist in the API but depend on the user's subscription; the
    #: provider reports the real outcome (permission error) rather than guessing.
    plan_dependent: list[str] = Field(default_factory=list)
    unsupported: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------- streaming types
StreamKind = Literal["quote", "trade", "status"]
StreamState = Literal["stopped", "idle", "connecting", "connected", "reconnecting", "auth_failed", "error"]


@dataclass(frozen=True)
class StreamEvent:
    kind: StreamKind
    symbol: str | None = None
    quote: Quote | None = None
    trade: Trade | None = None
    status: StreamStatus | None = None


@dataclass
class StreamStatus:
    state: StreamState = "stopped"
    provider: str = ""
    feed: str | None = None
    symbols: list[str] = field(default_factory=list)
    connected_at: datetime | None = None
    last_message_at: datetime | None = None
    reconnect_count: int = 0
    messages_received: int = 0
    last_error: str | None = None


StreamCallback = Callable[[StreamEvent], Awaitable[None]]


class MarketStream(ABC):
    """Long-lived streaming connection owned by the application."""

    @abstractmethod
    async def start(self) -> None: ...

    @abstractmethod
    async def stop(self) -> None: ...

    @abstractmethod
    async def subscribe(self, symbols: list[str]) -> None: ...

    @abstractmethod
    async def unsubscribe(self, symbols: list[str]) -> None: ...

    @abstractmethod
    def status(self) -> StreamStatus: ...


# --------------------------------------------------------------------- provider interface
class MarketDataProvider(ABC):
    key: ClassVar[str]

    @property
    @abstractmethod
    def capabilities(self) -> ProviderCapabilities: ...

    @abstractmethod
    def get_bars(
        self,
        symbol: str,
        timeframe: Timeframe,
        start: datetime | None,
        end: datetime | None,
        *,
        limit: int | None = None,
        feed: str | None = None,
        adjustment: str | None = None,
        asset_class: AssetClass = AssetClass.US_EQUITY,
    ) -> list[Bar]:
        """Raw bars, ascending by time. Validation happens in the service layer."""

    @abstractmethod
    def get_latest_quote(
        self, symbol: str, *, feed: str | None = None, asset_class: AssetClass = AssetClass.US_EQUITY
    ) -> Quote: ...

    @abstractmethod
    def get_instrument(self, symbol: str) -> Instrument: ...

    @abstractmethod
    def verify_credentials(self) -> ProviderAccountInfo: ...

    # ---- optional capabilities: default to "not supported" ------------------------
    def search_instruments(
        self, query: str, *, limit: int = 20, asset_class: AssetClass = AssetClass.US_EQUITY
    ) -> list[Instrument]:
        raise UnsupportedCapability(f"{self.key} does not support instrument search")

    def get_market_clock(self) -> MarketClock:
        raise UnsupportedCapability(f"{self.key} does not provide a market clock")

    def list_option_contracts(
        self,
        underlying: str,
        *,
        expiration_gte: date | None = None,
        expiration_lte: date | None = None,
        option_type: Literal["call", "put"] | None = None,
        strike_gte: float | None = None,
        strike_lte: float | None = None,
        limit: int = 100,
    ) -> list[Instrument]:
        raise UnsupportedCapability(f"{self.key} does not support option contract listing")

    def create_stream(self, on_event: StreamCallback, *, max_symbols: int) -> MarketStream:
        raise UnsupportedCapability(f"{self.key} does not support streaming")


Factory = Callable[..., Any]
