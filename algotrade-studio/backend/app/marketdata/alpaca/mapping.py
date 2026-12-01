"""Pure conversions between alpaca-py types and the provider-neutral types, plus
translation of SDK/HTTP failures into `ProviderError` subclasses.

Kept free of I/O so it can be unit-tested exhaustively.
"""

from __future__ import annotations

import json
from typing import Any

import requests
from alpaca.common.exceptions import APIError
from alpaca.data.timeframe import TimeFrame, TimeFrameUnit

from app.marketdata.errors import (
    InvalidProviderRequest,
    ProviderAuthError,
    ProviderError,
    ProviderPermissionError,
    ProviderRateLimited,
    ProviderUnavailable,
    SymbolNotFound,
)
from app.marketdata.types import AssetClass, Bar, Instrument, Quote, Timeframe, Trade

PROVIDER = "alpaca"

_UNIT_MAP = {
    "Min": TimeFrameUnit.Minute,
    "Hour": TimeFrameUnit.Hour,
    "Day": TimeFrameUnit.Day,
    "Week": TimeFrameUnit.Week,
    "Month": TimeFrameUnit.Month,
}

# Phrases Alpaca uses when credentials are valid but the plan lacks entitlement.
_PERMISSION_HINTS = ("subscription", "permit", "opra", "not entitled", "entitle", "plan")


def to_alpaca_timeframe(tf: Timeframe) -> TimeFrame:
    return TimeFrame(tf.amount, _UNIT_MAP[tf.unit])


def bar_from_alpaca(bar: Any) -> Bar:
    return Bar(
        ts=bar.timestamp,
        open=bar.open,
        high=bar.high,
        low=bar.low,
        close=bar.close,
        volume=bar.volume,
        trade_count=getattr(bar, "trade_count", None),
        vwap=getattr(bar, "vwap", None),
    )


def quote_from_alpaca(quote: Any, feed: str | None = None) -> Quote:
    return Quote(
        symbol=quote.symbol,
        ts=quote.timestamp,
        bid_price=quote.bid_price,
        bid_size=quote.bid_size,
        ask_price=quote.ask_price,
        ask_size=quote.ask_size,
        provider=PROVIDER,
        feed=feed,
    )


def trade_from_alpaca(trade: Any) -> Trade:
    return Trade(
        symbol=trade.symbol, ts=trade.timestamp, price=trade.price, size=trade.size, provider=PROVIDER
    )


def _enum_value(value: Any) -> str | None:
    if value is None:
        return None
    return str(getattr(value, "value", value)) or None


def instrument_from_asset(asset: Any) -> Instrument:
    asset_class = _enum_value(asset.asset_class)
    if asset_class != AssetClass.US_EQUITY.value:
        raise InvalidProviderRequest(
            f"{asset.symbol} is asset class {asset_class!r}; only US equities and US-listed "
            "options are supported"
        )
    return Instrument(
        provider=PROVIDER,
        provider_asset_id=str(asset.id),
        symbol=asset.symbol,
        asset_class=AssetClass.US_EQUITY,
        exchange=_enum_value(asset.exchange),
        name=asset.name,
        tradable=bool(asset.tradable),
        fractionable=bool(asset.fractionable),
        shortable=bool(asset.shortable),
        marginable=bool(asset.marginable),
        lot_size=1,
        min_order_size=getattr(asset, "min_order_size", None),
        price_increment=getattr(asset, "price_increment", None),
    )


def _to_int(value: Any) -> int | None:
    try:
        return None if value in (None, "") else int(float(value))
    except (TypeError, ValueError):
        return None


def instrument_from_option_contract(contract: Any) -> Instrument:
    return Instrument(
        provider=PROVIDER,
        provider_asset_id=str(contract.id),
        symbol=contract.symbol,
        asset_class=AssetClass.US_OPTION,
        exchange="OPRA",
        name=contract.name,
        tradable=bool(contract.tradable),
        lot_size=1,  # options trade in whole contracts
        underlying_symbol=contract.underlying_symbol,
        option_type=_enum_value(contract.type),  # type: ignore[arg-type]
        strike_price=float(contract.strike_price),
        expiration_date=contract.expiration_date,
        contract_multiplier=_to_int(contract.multiplier) or _to_int(contract.size) or 100,
        open_interest=_to_int(getattr(contract, "open_interest", None)),
        extra={"style": _enum_value(getattr(contract, "style", None))},
    )


# ------------------------------------------------------------------------ errors
def _api_message(exc: APIError) -> str:
    try:
        return str(json.loads(str(exc))["message"])
    except Exception:
        return str(exc)[:300]


def _retry_after(exc: APIError) -> float | None:
    response = getattr(exc, "response", None)
    value = response.headers.get("Retry-After") if response is not None else None
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def classify_error(exc: Exception) -> ProviderError:
    """Translate any exception raised by the SDK into a `ProviderError`."""
    if isinstance(exc, ProviderError):
        return exc

    if isinstance(exc, APIError):
        status = exc.status_code
        message = _api_message(exc)
        if status == 429:
            return ProviderRateLimited(
                f"Alpaca rate limit exceeded: {message}", retry_after=_retry_after(exc)
            )
        if status == 401:
            return ProviderAuthError(f"Alpaca rejected the credentials: {message}")
        if status == 403:
            if any(hint in message.lower() for hint in _PERMISSION_HINTS):
                return ProviderPermissionError(
                    f"Your Alpaca plan does not permit this request: {message}. "
                    "Use feed 'iex' or request data older than 15 minutes, or upgrade the "
                    "market-data plan."
                )
            return ProviderAuthError(f"Alpaca rejected the credentials: {message}")
        if status == 404:
            return SymbolNotFound(f"Not found at Alpaca: {message}")
        if status in (400, 422):
            return InvalidProviderRequest(f"Alpaca rejected the request: {message}")
        if status is None or status >= 500:
            return ProviderUnavailable(f"Alpaca service error ({status}): {message}")
        return ProviderError(f"Alpaca error ({status}): {message}")

    if isinstance(exc, requests.exceptions.RequestException):
        return ProviderUnavailable(f"Cannot reach Alpaca: {type(exc).__name__}")

    if isinstance(exc, ValueError):
        # The SDK validates request parameters client-side and raises ValueError.
        return InvalidProviderRequest(str(exc)[:300])

    return ProviderError(f"Unexpected provider failure: {type(exc).__name__}")
