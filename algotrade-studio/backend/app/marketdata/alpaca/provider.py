"""Alpaca provider (alpaca-py SDK).

Read-only in Phase 1: this class contains no order-placement code at all. Order
execution (paper first) arrives with the paper-trading engine in later phases.

Verified against the alpaca-py 0.45 source:
* Stock bar/quote requests take ``feed`` (iex | sip | delayed_sip) and ``adjustment``.
* ``OptionBarsRequest`` has *no* ``feed`` parameter - Alpaca picks the feed from your
  plan - so option bars may return a permission error for very recent data on the
  free plan; that is surfaced as ``provider_permission_denied``.
* ``TradingClient(paper=...)`` selects paper-api vs api; we always pass it explicitly
  from the credential's mode and never infer it.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any, Literal, TypeVar

from app.core.config import Settings
from app.marketdata.alpaca.mapping import (
    PROVIDER,
    bar_from_alpaca,
    classify_error,
    instrument_from_asset,
    instrument_from_option_contract,
    quote_from_alpaca,
    to_alpaca_timeframe,
)
from app.marketdata.alpaca.stream import AlpacaQuoteStream
from app.marketdata.base import (
    MarketDataProvider,
    MarketStream,
    ProviderCapabilities,
    StreamCallback,
)
from app.marketdata.errors import (
    InvalidProviderRequest,
    ProviderAuthError,
    ProviderError,
    ProviderPermissionError,
    ProviderRateLimited,
    SymbolNotFound,
    UnsupportedCapability,
)
from app.marketdata.resilience import RateLimiter, retry_call
from app.marketdata.types import (
    AssetClass,
    Bar,
    Instrument,
    MarketClock,
    ProviderAccountInfo,
    Quote,
    Timeframe,
    looks_like_occ_option_symbol,
)

log = logging.getLogger(__name__)
T = TypeVar("T")

ASSET_LIST_TTL_SECONDS = 6 * 3600

ALPACA_CAPABILITIES = ProviderCapabilities(
    key=PROVIDER,
    display_name="Alpaca",
    markets=["US"],
    asset_classes=[AssetClass.US_EQUITY, AssetClass.US_OPTION],
    data_feeds=["iex", "sip", "delayed_sip"],
    default_feed="iex",
    supports_historical_bars=True,
    supports_latest_quote=True,
    supports_streaming=True,
    supports_instrument_metadata=True,
    supports_market_clock=True,
    supports_option_contracts=True,
    supports_option_bars=True,
    supports_paper_trading=True,
    plan_dependent=[
        "SIP (consolidated) equities feed - paid plan; the free plan provides IEX only",
        "Free plan: most-recent ~15 minutes of historical data is blocked",
        "Real-time OPRA option data needs a paid plan and a signed OPRA agreement; "
        "the free plan has indicative option data",
        "Request-rate and WebSocket symbol limits differ per plan",
    ],
    unsupported=[
        "NSE / BSE (India) instruments",
        "NIFTY / BANKNIFTY index data, NSE futures, NSE options",
        "Option chain snapshots / greeks (not implemented yet)",
        "Live option streaming (not implemented yet; equity quotes/trades only)",
    ],
    notes=[
        "Alpaca is a US-market provider. NSE/NIFTY needs a separate NSE-compatible data "
        "provider and execution broker.",
        "API surface verified against the alpaca-py SDK source. Plan limits come from "
        "Alpaca documentation summaries - confirm them for your own account.",
    ],
)


class AlpacaProvider(MarketDataProvider):
    key = PROVIDER

    def __init__(
        self,
        api_key: str,
        api_secret: str,
        *,
        mode: Literal["paper", "live"],
        default_feed: str = "iex",
        limiter: RateLimiter | None = None,
        retry_attempts: int = 4,
        sleep: Callable[[float], None] = time.sleep,
        stock_client: Any = None,
        option_client: Any = None,
        trading_client: Any = None,
        stream_url_override: str | None = None,
    ) -> None:
        if mode not in ("paper", "live"):
            raise ValueError("mode must be 'paper' or 'live'")
        self._api_key = api_key
        self._api_secret = api_secret
        self.mode = mode
        self.default_feed = default_feed
        self._limiter = limiter or RateLimiter(180)
        self._retry_attempts = retry_attempts
        self._sleep = sleep
        self._stock = stock_client
        self._option = option_client
        self._trading = trading_client
        self._stream_url_override = stream_url_override
        self._client_lock = threading.Lock()
        self._assets_cache: tuple[float, list[Instrument]] | None = None

    # ------------------------------------------------------------------ plumbing
    @property
    def capabilities(self) -> ProviderCapabilities:
        return ALPACA_CAPABILITIES

    def _stock_client(self) -> Any:
        with self._client_lock:
            if self._stock is None:
                from alpaca.data.historical import StockHistoricalDataClient

                self._stock = StockHistoricalDataClient(self._api_key, self._api_secret)
            return self._stock

    def _option_client(self) -> Any:
        with self._client_lock:
            if self._option is None:
                from alpaca.data.historical import OptionHistoricalDataClient

                self._option = OptionHistoricalDataClient(self._api_key, self._api_secret)
            return self._option

    def _trading_client(self) -> Any:
        with self._client_lock:
            if self._trading is None:
                from alpaca.trading.client import TradingClient

                # `paper` is passed explicitly: paper and live are never interchangeable.
                self._trading = TradingClient(self._api_key, self._api_secret, paper=(self.mode == "paper"))
            return self._trading

    def _call(self, operation: str, fn: Callable[[], T]) -> T:
        def attempt() -> T:
            self._limiter.acquire()
            try:
                return fn()
            except Exception as exc:
                error = classify_error(exc)
                if isinstance(error, ProviderRateLimited):
                    self._limiter.penalize(error.retry_after or 2.0)
                raise error from exc

        def log_retry(n: int, exc: ProviderError, delay: float) -> None:
            log.warning("alpaca %s failed (attempt %d): %s; retrying in %.1fs", operation, n, exc.code, delay)

        return retry_call(attempt, attempts=self._retry_attempts, sleep=self._sleep, on_retry=log_retry)

    def _feed(self, feed: str | None) -> Any:
        from alpaca.data.enums import DataFeed

        value = feed or self.default_feed
        try:
            return DataFeed(value)
        except ValueError:
            raise InvalidProviderRequest(
                f"Unsupported feed {value!r}; use one of {ALPACA_CAPABILITIES.data_feeds}"
            ) from None

    # ------------------------------------------------------------------ market data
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
        tf = to_alpaca_timeframe(timeframe)
        if asset_class == AssetClass.US_OPTION:
            from alpaca.data.requests import OptionBarsRequest

            if feed not in (None, "default"):
                raise InvalidProviderRequest("Option bars do not accept a feed parameter")
            request = OptionBarsRequest(
                symbol_or_symbols=symbol, timeframe=tf, start=start, end=end, limit=limit
            )
            result = self._call("option_bars", lambda: self._option_client().get_option_bars(request))
        else:
            from alpaca.data.enums import Adjustment
            from alpaca.data.requests import StockBarsRequest

            try:
                adj = Adjustment(adjustment or "raw")
            except ValueError:
                raise InvalidProviderRequest(
                    f"Unsupported adjustment {adjustment!r}; use raw, split, dividend or all"
                ) from None
            request = StockBarsRequest(
                symbol_or_symbols=symbol,
                timeframe=tf,
                start=start,
                end=end,
                limit=limit,
                feed=self._feed(feed),
                adjustment=adj,
            )
            result = self._call("stock_bars", lambda: self._stock_client().get_stock_bars(request))
        return [bar_from_alpaca(b) for b in result.data.get(symbol, [])]

    def get_latest_quote(
        self,
        symbol: str,
        *,
        feed: str | None = None,
        asset_class: AssetClass = AssetClass.US_EQUITY,
    ) -> Quote:
        if asset_class == AssetClass.US_OPTION:
            from alpaca.data.requests import OptionLatestQuoteRequest

            opt_request = OptionLatestQuoteRequest(symbol_or_symbols=symbol)
            quotes = self._call(
                "option_quote", lambda: self._option_client().get_option_latest_quote(opt_request)
            )
            used_feed = None
        else:
            from alpaca.data.requests import StockLatestQuoteRequest

            data_feed = self._feed(feed)
            request = StockLatestQuoteRequest(symbol_or_symbols=symbol, feed=data_feed)
            quotes = self._call("stock_quote", lambda: self._stock_client().get_stock_latest_quote(request))
            used_feed = data_feed.value
        if symbol not in quotes:
            raise SymbolNotFound(f"No quote returned for {symbol}")
        return quote_from_alpaca(quotes[symbol], used_feed)

    def get_instrument(self, symbol: str) -> Instrument:
        if looks_like_occ_option_symbol(symbol):
            contract = self._call(
                "option_contract", lambda: self._trading_client().get_option_contract(symbol)
            )
            return instrument_from_option_contract(contract)
        asset = self._call("asset", lambda: self._trading_client().get_asset(symbol))
        return instrument_from_asset(asset)

    def _all_equities(self) -> list[Instrument]:
        now = time.monotonic()
        cached = self._assets_cache
        if cached and now - cached[0] < ASSET_LIST_TTL_SECONDS:
            return cached[1]
        from alpaca.trading.enums import AssetClass as AlpacaAssetClass
        from alpaca.trading.enums import AssetStatus
        from alpaca.trading.requests import GetAssetsRequest

        request = GetAssetsRequest(status=AssetStatus.ACTIVE, asset_class=AlpacaAssetClass.US_EQUITY)
        assets = self._call("assets", lambda: self._trading_client().get_all_assets(request))
        instruments = [instrument_from_asset(a) for a in assets]
        self._assets_cache = (now, instruments)
        return instruments

    def search_instruments(
        self, query: str, *, limit: int = 20, asset_class: AssetClass = AssetClass.US_EQUITY
    ) -> list[Instrument]:
        if asset_class != AssetClass.US_EQUITY:
            raise UnsupportedCapability("Search supports US equities; use option contract listing")
        q = query.strip().upper()
        if not q:
            return []
        exact, prefix, name_match = [], [], []
        for inst in self._all_equities():
            if inst.symbol == q:
                exact.append(inst)
            elif inst.symbol.startswith(q):
                prefix.append(inst)
            elif inst.name and q in inst.name.upper():
                name_match.append(inst)
        rank = lambda i: (not i.tradable, len(i.symbol), i.symbol)  # noqa: E731
        ordered = exact + sorted(prefix, key=rank) + sorted(name_match, key=rank)
        return ordered[:limit]

    def get_market_clock(self) -> MarketClock:
        clock = self._call("clock", lambda: self._trading_client().get_clock())
        return MarketClock(
            market="US",
            timestamp=clock.timestamp.astimezone(UTC),
            is_open=bool(clock.is_open),
            next_open=clock.next_open.astimezone(UTC),
            next_close=clock.next_close.astimezone(UTC),
            source=PROVIDER,
        )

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
        from alpaca.trading.enums import ContractType
        from alpaca.trading.requests import GetOptionContractsRequest

        request = GetOptionContractsRequest(
            underlying_symbols=[underlying],
            expiration_date_gte=expiration_gte,
            expiration_date_lte=expiration_lte,
            type=ContractType(option_type) if option_type else None,
            strike_price_gte=None if strike_gte is None else str(strike_gte),
            strike_price_lte=None if strike_lte is None else str(strike_lte),
            limit=min(limit, 1000),
        )
        response = self._call(
            "option_contracts", lambda: self._trading_client().get_option_contracts(request)
        )
        return [instrument_from_option_contract(c) for c in (response.option_contracts or [])][:limit]

    # ------------------------------------------------------------------ verification
    def verify_credentials(self) -> ProviderAccountInfo:
        messages: list[str] = []
        account_ok = data_ok = False
        status = currency = None
        trading_blocked = account_blocked = None
        auth_failures = 0

        try:
            account = self._call("account", lambda: self._trading_client().get_account())
            account_ok = True
            status = str(getattr(account.status, "value", account.status))
            currency = account.currency
            trading_blocked = account.trading_blocked
            account_blocked = account.account_blocked
        except ProviderAuthError as exc:
            auth_failures += 1
            messages.append(f"Trading API: {exc.message}")
        except ProviderError as exc:
            messages.append(f"Trading API: {exc.message}")

        try:
            self.get_latest_quote("SPY")
            data_ok = True
        except ProviderPermissionError as exc:
            messages.append(
                f"Market data: credentials are valid but the {self.default_feed!r} feed is not "
                f"permitted ({exc.message})"
            )
        except ProviderAuthError as exc:
            auth_failures += 1
            messages.append(f"Market data API: {exc.message}")
        except ProviderError as exc:
            messages.append(f"Market data API: {exc.message}")

        if auth_failures:
            messages.append(
                f"Check that these are {self.mode.upper()} keys: paper and live keys are not "
                "interchangeable, and each must be saved under its own mode."
            )
        return ProviderAccountInfo(
            provider=PROVIDER,
            mode=self.mode,
            account_ok=account_ok,
            account_status=status,
            currency=currency,
            trading_blocked=trading_blocked,
            account_blocked=account_blocked,
            data_ok=data_ok,
            data_feed=self.default_feed,
            messages=messages,
        )

    # ------------------------------------------------------------------ streaming
    def create_stream(self, on_event: StreamCallback, *, max_symbols: int) -> MarketStream:
        return AlpacaQuoteStream(
            self._api_key,
            self._api_secret,
            feed=self.default_feed,
            on_event=on_event,
            max_symbols=max_symbols,
            url_override=self._stream_url_override,
        )


def create_alpaca_provider(api_key: str, api_secret: str, mode: str, settings: Settings) -> AlpacaProvider:
    return AlpacaProvider(
        api_key,
        api_secret,
        mode=mode,  # type: ignore[arg-type]
        default_feed=settings.alpaca_default_feed,
        limiter=RateLimiter(settings.alpaca_requests_per_minute),
    )
