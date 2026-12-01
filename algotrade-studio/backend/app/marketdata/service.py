"""Application-facing market data operations.

Wraps a provider with: response validation, caching, persistence of candles, and clock
handling. Persistence is best-effort - failing to store candles never blocks returning
valid data to the caller.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel

from app.core.cache import Cache
from app.core.config import Settings
from app.db.session import Database
from app.marketdata import repository
from app.marketdata.errors import DataValidationError, InvalidProviderRequest, ProviderError
from app.marketdata.sessions import us_equity_session
from app.marketdata.types import (
    AssetClass,
    BarSeries,
    Instrument,
    MarketClock,
    Quote,
    SessionInfo,
    Timeframe,
    ValidationReport,
)
from app.marketdata.validation import validate_bars
from app.services.providers import DEFAULT_PROVIDER, ProviderManager

log = logging.getLogger(__name__)

MAX_BARS = 50_000
DEFAULT_BARS_LIMIT = 10_000
INSTRUMENT_FRESH_FOR = timedelta(hours=24)


class MarketSessionResponse(BaseModel):
    local: SessionInfo
    broker_clock: MarketClock | None = None
    broker_clock_error: str | None = None


class MarketDataService:
    def __init__(self, db: Database, providers: ProviderManager, cache: Cache, settings: Settings) -> None:
        self._db = db
        self._providers = providers
        self._cache = cache
        self._settings = settings

    # ------------------------------------------------------------------ bars
    def get_bars(
        self,
        user_id: int,
        symbol: str,
        timeframe: Timeframe,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int | None = None,
        feed: str | None = None,
        adjustment: str | None = None,
        asset_class: AssetClass = AssetClass.US_EQUITY,
        origin: Literal["provider", "stored"] = "provider",
        persist: bool = True,
    ) -> BarSeries:
        symbol = symbol.strip().upper()
        if limit is not None and not 1 <= limit <= MAX_BARS:
            raise InvalidProviderRequest(f"limit must be between 1 and {MAX_BARS}")
        for label, value in (("start", start), ("end", end)):
            if value is not None and value.tzinfo is None:
                raise InvalidProviderRequest(f"{label} must be timezone-aware (e.g. 2025-01-02T14:30:00Z)")
        if start and end and start >= end:
            raise InvalidProviderRequest("start must be before end")

        effective_feed = (
            "default" if asset_class == AssetClass.US_OPTION else (feed or self._settings.alpaca_default_feed)
        )
        effective_adjustment = adjustment or "raw"

        if origin == "stored":
            return self._stored_bars(
                symbol, timeframe, start, end, limit, effective_feed, effective_adjustment, asset_class
            )

        effective_limit = limit or DEFAULT_BARS_LIMIT
        cache_key = self._bars_cache_key(
            user_id,
            symbol,
            timeframe,
            start,
            end,
            effective_limit,
            effective_feed,
            effective_adjustment,
            asset_class,
        )
        cached = self._cache.get(cache_key)
        if cached is not None:
            series = BarSeries.model_validate(cached)
            return series.model_copy(update={"cached": True})

        provider = self._providers.provider_for(user_id)
        raw = provider.get_bars(
            symbol,
            timeframe,
            start,
            end,
            limit=effective_limit,
            feed=effective_feed if asset_class == AssetClass.US_EQUITY else None,
            adjustment=effective_adjustment,
            asset_class=asset_class,
        )
        bars, report = validate_bars(raw, timeframe)
        if raw and not bars:
            raise DataValidationError(
                f"Provider returned {len(raw)} bars for {symbol} but none passed validation",
                details=report.model_dump(mode="json"),
            )
        series = BarSeries(
            symbol=symbol,
            asset_class=asset_class,
            timeframe=str(timeframe),
            provider=provider.key,
            feed=effective_feed,
            adjustment=effective_adjustment,
            bars=bars,
            validation=report,
            truncated=len(raw) >= effective_limit,
        )
        if persist and bars:
            series.persisted = self._persist(
                user_id,
                provider.key,
                symbol,
                asset_class,
                timeframe,
                bars,
                effective_feed,
                effective_adjustment,
            )
        ttl = 30 if (end is None or end > datetime.now(UTC) - timedelta(days=1)) else 3600
        self._cache.set(cache_key, series.model_dump(mode="json"), ttl)
        return series

    def _persist(self, user_id, provider_key, symbol, asset_class, timeframe, bars, feed, adjustment) -> int:  # type: ignore[no-untyped-def]
        try:
            instrument = self._ensure_instrument(user_id, symbol, asset_class)
            with self._db.session_scope() as session:
                return repository.upsert_candles(
                    session,
                    instrument.id,
                    str(timeframe),
                    bars,
                    source=provider_key,
                    feed=feed,
                    adjustment=adjustment,
                )
        except ProviderError as exc:
            log.warning("candles for %s not persisted (instrument lookup failed): %s", symbol, exc.code)
        except Exception:
            log.exception("failed to persist candles for %s", symbol)
        return 0

    def _ensure_instrument(self, user_id: int, symbol: str, asset_class: AssetClass):  # type: ignore[no-untyped-def]
        with self._db.session_scope() as session:
            row = repository.get_instrument_row(session, DEFAULT_PROVIDER, symbol)
            if row is not None and datetime.now(UTC) - row.updated_at < INSTRUMENT_FRESH_FOR:
                return row
        inst = self.get_instrument(user_id, symbol)
        with self._db.session_scope() as session:
            return repository.upsert_instrument(session, inst)

    def _stored_bars(self, symbol, timeframe, start, end, limit, feed, adjustment, asset_class) -> BarSeries:  # type: ignore[no-untyped-def]
        with self._db.session_scope() as session:
            row = repository.get_instrument_row(session, DEFAULT_PROVIDER, symbol)
            bars = (
                repository.load_candles(
                    session,
                    row.id,
                    str(timeframe),
                    source=DEFAULT_PROVIDER,
                    feed=feed,
                    adjustment=adjustment,
                    start=start,
                    end=end,
                    limit=limit,
                )
                if row
                else []
            )
        return BarSeries(
            symbol=symbol,
            asset_class=asset_class,
            timeframe=str(timeframe),
            provider=DEFAULT_PROVIDER,
            feed=feed,
            adjustment=adjustment,
            bars=bars,
            validation=ValidationReport(received=len(bars), accepted=len(bars)),
            cached=False,
        )

    @staticmethod
    def _bars_cache_key(user_id, symbol, timeframe, start, end, limit, feed, adjustment, asset_class) -> str:  # type: ignore[no-untyped-def]
        raw = "|".join(
            str(x)
            for x in (user_id, symbol, timeframe, start, end, limit, feed, adjustment, asset_class.value)
        )
        return "bars:" + hashlib.sha256(raw.encode()).hexdigest()[:32]

    # ------------------------------------------------------------------ quotes / instruments
    def get_quote(
        self,
        user_id: int,
        symbol: str,
        *,
        feed: str | None = None,
        asset_class: AssetClass = AssetClass.US_EQUITY,
    ) -> Quote:
        symbol = symbol.strip().upper()
        key = f"quote:{user_id}:{symbol}:{feed}:{asset_class.value}"
        cached = self._cache.get(key)
        if cached is not None:
            return Quote.model_validate(cached)
        quote = self._providers.provider_for(user_id).get_latest_quote(
            symbol, feed=feed, asset_class=asset_class
        )
        self._cache.set(key, quote.model_dump(mode="json"), 1.0)  # collapse bursts, never serve stale
        return quote

    def get_instrument(self, user_id: int, symbol: str) -> Instrument:
        symbol = symbol.strip().upper()
        key = f"instrument:{symbol}"
        cached = self._cache.get(key)
        if cached is not None:
            return Instrument.model_validate(cached)
        inst = self._providers.provider_for(user_id).get_instrument(symbol)
        with self._db.session_scope() as session:
            repository.upsert_instrument(session, inst)
        self._cache.set(key, inst.model_dump(mode="json"), 3600)
        return inst

    def search_instruments(self, user_id: int, query: str, *, limit: int = 20) -> list[Instrument]:
        key = f"search:{query.strip().upper()}:{limit}"
        cached = self._cache.get(key)
        if cached is not None:
            return [Instrument.model_validate(i) for i in cached]
        results = self._providers.provider_for(user_id).search_instruments(query, limit=limit)
        self._cache.set(key, [r.model_dump(mode="json") for r in results], 300)
        return results

    # ------------------------------------------------------------------ sessions
    def market_session(self, user_id: int | None) -> MarketSessionResponse:
        local = us_equity_session()
        clock: MarketClock | None = None
        error: str | None = None
        if user_id is not None:
            try:
                key = f"clock:{user_id}"
                cached = self._cache.get(key)
                if cached is not None:
                    clock = MarketClock.model_validate(cached)
                else:
                    clock = self._providers.provider_for(user_id).get_market_clock()
                    self._cache.set(key, clock.model_dump(mode="json"), 30)
            except ProviderError as exc:
                error = f"{exc.code}: {exc.message}"
        return MarketSessionResponse(local=local, broker_clock=clock, broker_clock_error=error)
