"""Provider-neutral market data types.

Everything a provider returns is converted into these models, so strategies, the
backtester and the UI never see a vendor SDK type. All datetimes are UTC-aware.
"""

from __future__ import annotations

import math
import re
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AssetClass(StrEnum):
    US_EQUITY = "us_equity"
    US_OPTION = "us_option"


# ------------------------------------------------------------------------ timeframe
_UNITS = ("Min", "Hour", "Day", "Week", "Month")
_UNIT_SECONDS = {"Min": 60, "Hour": 3600, "Day": 86400, "Week": 7 * 86400}
_LONG = {
    "min": "Min",
    "mins": "Min",
    "minute": "Min",
    "minutes": "Min",
    "hour": "Hour",
    "hours": "Hour",
    "day": "Day",
    "days": "Day",
    "week": "Week",
    "weeks": "Week",
    "month": "Month",
    "months": "Month",
}
_SHORT = {"m": "Min", "h": "Hour", "d": "Day", "w": "Week", "M": "Month"}  # case-sensitive
_VALID_MONTHS = (1, 2, 3, 4, 6, 12)
_TF_RE = re.compile(r"^\s*(\d+)\s*([A-Za-z]+)\s*$")


class InvalidTimeframe(ValueError):
    pass


class Timeframe(BaseModel):
    """Bar size, e.g. ``5Min``, ``1Hour``, ``1Day``. Limits mirror Alpaca's bar API."""

    model_config = ConfigDict(frozen=True)

    amount: int
    unit: Literal["Min", "Hour", "Day", "Week", "Month"]

    @field_validator("amount")
    @classmethod
    def _positive(cls, v: int) -> int:
        if v < 1:
            raise ValueError("timeframe amount must be >= 1")
        return v

    def model_post_init(self, _ctx: Any) -> None:
        a, u = self.amount, self.unit
        ok = (
            (u == "Min" and 1 <= a <= 59)
            or (u == "Hour" and 1 <= a <= 23)
            or (u in ("Day", "Week") and a == 1)
            or (u == "Month" and a in _VALID_MONTHS)
        )
        if not ok:
            raise InvalidTimeframe(
                f"Unsupported timeframe {a}{u}: minutes 1-59, hours 1-23, 1Day, 1Week, "
                f"months in {_VALID_MONTHS}"
            )

    @classmethod
    def parse(cls, text: str) -> Timeframe:
        match = _TF_RE.match(text or "")
        if not match:
            raise InvalidTimeframe(f"Cannot parse timeframe {text!r} (examples: 1Min, 5Min, 1Hour, 1Day)")
        amount, token = int(match.group(1)), match.group(2)
        unit = _SHORT.get(token) if len(token) == 1 else _LONG.get(token.lower())
        if unit is None:
            raise InvalidTimeframe(f"Unknown timeframe unit {token!r} in {text!r}")
        return cls(amount=amount, unit=unit)  # type: ignore[arg-type]

    def __str__(self) -> str:
        return f"{self.amount}{self.unit}"

    @property
    def is_intraday(self) -> bool:
        return self.unit in ("Min", "Hour")

    @property
    def seconds(self) -> int | None:
        """Nominal bar length; ``None`` for months (variable length)."""
        base = _UNIT_SECONDS.get(self.unit)
        return None if base is None else base * self.amount


# ------------------------------------------------------------------------ market data
def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("naive datetime not allowed; use timezone-aware datetimes")
    return value.astimezone(UTC)


class Bar(BaseModel):
    """One OHLCV bar. ``ts`` is the bar's OPEN time (UTC)."""

    ts: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    trade_count: float | None = None
    vwap: float | None = None

    @field_validator("ts")
    @classmethod
    def _ts_utc(cls, v: datetime) -> datetime:
        return _utc(v)


class ValidationIssue(BaseModel):
    code: str
    severity: Literal["info", "warning", "error"]
    ts: datetime | None = None
    detail: str


class ValidationReport(BaseModel):
    received: int
    accepted: int
    dropped: int = 0
    duplicates_removed: int = 0
    out_of_order: bool = False
    gap_count: int = 0
    largest_gap_seconds: int | None = None
    suspect_outliers: int = 0
    issues: list[ValidationIssue] = Field(default_factory=list)
    issues_truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.dropped == 0 and not any(i.severity == "error" for i in self.issues)


class BarSeries(BaseModel):
    """Validated bars plus full provenance, so downstream consumers (backtests) can
    record exactly which data they used."""

    symbol: str
    asset_class: AssetClass
    timeframe: str
    provider: str
    feed: str
    adjustment: str
    is_sample: bool = False
    bars: list[Bar]
    validation: ValidationReport
    persisted: int = 0
    cached: bool = False
    #: True when the provider returned exactly the requested limit: the range likely holds more
    #: bars than were returned. Providers apply `limit` to the EARLIEST bars, so the data shown
    #: is the start of the range, not the most recent part - callers must narrow the range.
    truncated: bool = False


class Quote(BaseModel):
    symbol: str
    ts: datetime
    bid_price: float
    bid_size: float
    ask_price: float
    ask_size: float
    provider: str
    feed: str | None = None

    @field_validator("ts")
    @classmethod
    def _ts_utc(cls, v: datetime) -> datetime:
        return _utc(v)

    @property
    def is_crossed_or_empty(self) -> bool:
        return self.bid_price <= 0 or self.ask_price <= 0 or self.bid_price > self.ask_price

    @property
    def mid(self) -> float | None:
        return None if self.is_crossed_or_empty else (self.bid_price + self.ask_price) / 2

    @property
    def spread(self) -> float | None:
        return None if self.is_crossed_or_empty else self.ask_price - self.bid_price


class Trade(BaseModel):
    symbol: str
    ts: datetime
    price: float
    size: float
    provider: str

    @field_validator("ts")
    @classmethod
    def _ts_utc(cls, v: datetime) -> datetime:
        return _utc(v)


class Instrument(BaseModel):
    provider: str
    provider_asset_id: str | None = None
    symbol: str
    asset_class: AssetClass
    exchange: str | None = None
    name: str | None = None
    currency: str = "USD"
    tradable: bool = False
    fractionable: bool = False
    shortable: bool = False
    marginable: bool = False
    lot_size: int = 1
    min_order_size: float | None = None
    price_increment: float | None = None
    # options
    underlying_symbol: str | None = None
    option_type: Literal["call", "put"] | None = None
    strike_price: float | None = None
    expiration_date: date | None = None
    contract_multiplier: int | None = None
    open_interest: int | None = None
    extra: dict[str, Any] | None = None


class MarketClock(BaseModel):
    """Clock as reported by a provider/broker (authoritative for holidays/early closes)."""

    market: str
    timestamp: datetime
    is_open: bool
    next_open: datetime
    next_close: datetime
    source: str


class SessionInfo(BaseModel):
    market: str
    timestamp: datetime
    session: Literal["pre_market", "regular", "post_market", "closed"]
    is_trading_day: bool
    is_early_close: bool
    regular_open: datetime | None
    regular_close: datetime | None
    next_regular_open: datetime
    source: str
    approximate: bool
    notes: list[str] = Field(default_factory=list)


class ProviderAccountInfo(BaseModel):
    """Result of verifying credentials. Deliberately excludes balances."""

    provider: str
    mode: Literal["paper", "live"]
    account_ok: bool
    account_status: str | None = None
    currency: str | None = None
    trading_blocked: bool | None = None
    account_blocked: bool | None = None
    data_ok: bool
    data_feed: str | None = None
    messages: list[str] = Field(default_factory=list)


def is_finite_number(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


_OCC_RE = re.compile(r"^[A-Z]{1,6}\d{6}[CP]\d{8}$")


def looks_like_occ_option_symbol(symbol: str) -> bool:
    """OCC option symbol, e.g. ``AAPL250117C00150000``."""
    return bool(_OCC_RE.match(symbol))
