"""Database models.

Phase 1 creates the full schema so later phases only add behaviour, not tables.
Tables that later phases own are marked (Phase N) in their docstring.

Conventions
-----------
* All timestamps are timezone-aware UTC (see ``UTCDateTime``).
* Status / type columns are plain strings validated by CHECK constraints, which are
  portable between SQLite and PostgreSQL and easy to extend in a migration.
* API secrets are only ever stored encrypted (``api_credentials``).
* ``is_sample`` marks synthetic data. Real and sample data never mix silently.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import (
    Base,
    BigIntPK,
    JSONType,
    Money,
    Price,
    TimestampMixin,
    UTCDateTime,
    utcnow,
)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


ACCOUNT_MODES = ("paper_sim", "alpaca_paper", "live")
SIDES = ("buy", "sell")


# ===================================================================== users / credentials
class User(Base, TimestampMixin):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    failed_login_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    credentials: Mapped[list[ApiCredential]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class ApiCredential(Base, TimestampMixin):
    """Encrypted provider credentials. Only ``key_hint`` is ever shown in the UI/API.

    ``mode`` keeps paper and live credentials strictly separate: a paper key can never
    be used where a live key is expected, and vice versa.
    """

    __tablename__ = "api_credentials"
    __table_args__ = (
        UniqueConstraint("user_id", "provider", "mode", name="uq_api_credentials_user_provider_mode"),
        CheckConstraint(_in("mode", ("paper", "live", "none")), name="mode_valid"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)  # alpaca | telegram
    mode: Mapped[str] = mapped_column(String(8), nullable=False)
    label: Mapped[str | None] = mapped_column(String(80))
    api_key_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    api_secret_encrypted: Mapped[str | None] = mapped_column(Text)  # telegram has no secret half
    key_hint: Mapped[str] = mapped_column(String(16), nullable=False)
    last_verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_verify_status: Mapped[str | None] = mapped_column(String(24))  # ok | failed | error
    last_verify_message: Mapped[str | None] = mapped_column(String(255))

    user: Mapped[User] = relationship(back_populates="credentials")


# ===================================================================== market data
class Instrument(Base, TimestampMixin):
    __tablename__ = "instruments"
    __table_args__ = (
        UniqueConstraint("provider", "symbol", name="uq_instruments_provider_symbol"),
        CheckConstraint("lot_size > 0", name="lot_size_positive"),
        Index("ix_instruments_symbol", "symbol"),
        Index("ix_instruments_underlying", "underlying_symbol"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_asset_id: Mapped[str | None] = mapped_column(String(64))
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    asset_class: Mapped[str] = mapped_column(String(24), nullable=False)  # us_equity | us_option | ...
    exchange: Mapped[str | None] = mapped_column(String(24))
    name: Mapped[str | None] = mapped_column(String(200))
    currency: Mapped[str] = mapped_column(String(8), default="USD", nullable=False)
    tradable: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    fractionable: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    shortable: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    lot_size: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    min_order_size: Mapped[float | None] = mapped_column(Float)
    price_increment: Mapped[float | None] = mapped_column(Float)
    # Options only
    underlying_symbol: Mapped[str | None] = mapped_column(String(16))
    option_type: Mapped[str | None] = mapped_column(String(4))  # call | put
    strike_price: Mapped[float | None] = mapped_column(Float)
    expiration_date: Mapped[date | None] = mapped_column(Date)
    contract_multiplier: Mapped[int | None] = mapped_column(Integer)
    extra: Mapped[dict[str, Any] | None] = mapped_column(JSONType)


class MarketCandle(Base):
    """OHLCV bar. Unique per (instrument, timeframe, ts, source, feed, adjustment) so
    bars from different feeds/adjustments never overwrite each other."""

    __tablename__ = "market_candles"
    __table_args__ = (
        UniqueConstraint(
            "instrument_id",
            "timeframe",
            "ts",
            "source",
            "feed",
            "adjustment",
            name="uq_market_candles_key",
        ),
        Index("ix_market_candles_lookup", "instrument_id", "timeframe", "ts"),
        CheckConstraint("high >= low", name="high_ge_low"),
        CheckConstraint("volume >= 0", name="volume_nonneg"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    instrument_id: Mapped[int] = mapped_column(
        ForeignKey("instruments.id", ondelete="CASCADE"), nullable=False
    )
    timeframe: Mapped[str] = mapped_column(String(12), nullable=False)
    ts: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)  # bar OPEN time
    open: Mapped[float] = mapped_column(Price, nullable=False)
    high: Mapped[float] = mapped_column(Price, nullable=False)
    low: Mapped[float] = mapped_column(Price, nullable=False)
    close: Mapped[float] = mapped_column(Price, nullable=False)
    volume: Mapped[float] = mapped_column(Float, nullable=False)
    trade_count: Mapped[float | None] = mapped_column(Float)
    vwap: Mapped[float | None] = mapped_column(Price)
    source: Mapped[str] = mapped_column(String(24), nullable=False)  # alpaca | sample | ...
    feed: Mapped[str] = mapped_column(String(16), default="default", nullable=False)
    adjustment: Mapped[str] = mapped_column(String(16), default="raw", nullable=False)
    is_sample: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)


class Indicator(Base, TimestampMixin):
    """Catalogue of available indicators (seeded in Phase 2) used by the strategy builder."""

    __tablename__ = "indicators"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)  # ema, rsi, ...
    display_name: Mapped[str] = mapped_column(String(80), nullable=False)
    category: Mapped[str] = mapped_column(String(24), nullable=False)  # trend | momentum | ...
    params_schema: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    outputs: Mapped[list[str]] = mapped_column(JSONType, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)


# ===================================================================== strategies (Phase 2/3)
class Strategy(Base, TimestampMixin):
    __tablename__ = "strategies"
    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_strategies_user_name"),
        CheckConstraint(_in("kind", ("builtin", "custom")), name="kind_valid"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(8), nullable=False)
    builtin_key: Mapped[str | None] = mapped_column(String(48))
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    configurations: Mapped[list[StrategyConfiguration]] = relationship(
        back_populates="strategy", cascade="all, delete-orphan", order_by="StrategyConfiguration.version"
    )


class StrategyConfiguration(Base):
    """Immutable, versioned configuration. Backtests and signals reference a specific
    version so results stay reproducible after the strategy is edited."""

    __tablename__ = "strategy_configurations"
    __table_args__ = (UniqueConstraint("strategy_id", "version", name="uq_strategy_configurations_version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    strategy_id: Mapped[int] = mapped_column(ForeignKey("strategies.id", ondelete="CASCADE"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    timeframe: Mapped[str] = mapped_column(String(12), nullable=False)
    symbols: Mapped[list[str]] = mapped_column(JSONType, nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    entry_rules: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    exit_rules: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    risk: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)  # stop-loss / target
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)

    strategy: Mapped[Strategy] = relationship(back_populates="configurations")


# ===================================================================== backtesting (Phase 4)
class BacktestRun(Base):
    __tablename__ = "backtest_runs"
    __table_args__ = (
        CheckConstraint(_in("status", ("queued", "running", "completed", "failed")), name="status_valid"),
        CheckConstraint("initial_capital > 0", name="capital_positive"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    strategy_configuration_id: Mapped[int] = mapped_column(
        ForeignKey("strategy_configurations.id", ondelete="RESTRICT"), nullable=False
    )
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(12), nullable=False)
    start_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    end_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    initial_capital: Mapped[float] = mapped_column(Money, nullable=False)
    costs: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)  # brokerage/slippage/fees
    split: Mapped[dict[str, Any] | None] = mapped_column(JSONType)  # train/test + walk-forward
    data_provenance: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    status: Mapped[str] = mapped_column(String(12), default="queued", nullable=False)
    metrics: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    equity_curve: Mapped[list[Any] | None] = mapped_column(JSONType)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    trades: Mapped[list[BacktestTrade]] = relationship(back_populates="run", cascade="all, delete-orphan")


class BacktestTrade(Base):
    __tablename__ = "backtest_trades"
    __table_args__ = (
        Index("ix_backtest_trades_run", "run_id"),
        CheckConstraint(_in("side", ("long", "short")), name="side_valid"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("backtest_runs.id", ondelete="CASCADE"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    side: Mapped[str] = mapped_column(String(5), nullable=False)
    entry_time: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    exit_time: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    entry_price: Mapped[float] = mapped_column(Price, nullable=False)
    exit_price: Mapped[float] = mapped_column(Price, nullable=False)
    quantity: Mapped[float] = mapped_column(Float, nullable=False)
    gross_pnl: Mapped[float] = mapped_column(Money, nullable=False)
    costs: Mapped[float] = mapped_column(Money, nullable=False)
    net_pnl: Mapped[float] = mapped_column(Money, nullable=False)
    exit_reason: Mapped[str] = mapped_column(String(24), nullable=False)
    bars_held: Mapped[int] = mapped_column(Integer, nullable=False)
    r_multiple: Mapped[float | None] = mapped_column(Float)
    is_out_of_sample: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    run: Mapped[BacktestRun] = relationship(back_populates="trades")


# ===================================================================== signals / orders / positions
class Signal(Base):
    __tablename__ = "signals"
    __table_args__ = (
        UniqueConstraint("dedupe_key", name="uq_signals_dedupe_key"),
        Index("ix_signals_status_created", "status", "created_at"),
        CheckConstraint(_in("side", SIDES), name="side_valid"),
        CheckConstraint(_in("signal_type", ("entry", "exit")), name="type_valid"),
        CheckConstraint(
            _in(
                "status",
                (
                    "new",
                    "notified",
                    "pending_approval",
                    "approved",
                    "rejected",
                    "expired",
                    "blocked",
                    "executed",
                ),
            ),
            name="status_valid",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    strategy_id: Mapped[int | None] = mapped_column(ForeignKey("strategies.id", ondelete="SET NULL"))
    strategy_configuration_id: Mapped[int | None] = mapped_column(
        ForeignKey("strategy_configurations.id", ondelete="SET NULL")
    )
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    side: Mapped[str] = mapped_column(String(4), nullable=False)
    signal_type: Mapped[str] = mapped_column(String(5), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(12), nullable=False)
    bar_time: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    price: Mapped[float] = mapped_column(Price, nullable=False)
    stop_loss: Mapped[float | None] = mapped_column(Price)
    take_profit: Mapped[float | None] = mapped_column(Price)
    dedupe_key: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="new", nullable=False)
    execution_mode: Mapped[str | None] = mapped_column(String(16))  # alert | semi_auto | auto
    reason: Mapped[dict[str, Any] | None] = mapped_column(JSONType)  # which conditions fired
    risk_decision: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    decided_by: Mapped[str | None] = mapped_column(String(32))  # user | telegram | system
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)


class Order(Base, TimestampMixin):
    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("client_order_id", name="uq_orders_client_order_id"),
        Index("ix_orders_user_status", "user_id", "status"),
        CheckConstraint(_in("account_mode", ACCOUNT_MODES), name="account_mode_valid"),
        CheckConstraint(_in("side", SIDES), name="side_valid"),
        CheckConstraint(_in("order_type", ("market", "limit", "stop", "stop_limit")), name="type_valid"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    signal_id: Mapped[int | None] = mapped_column(ForeignKey("signals.id", ondelete="SET NULL"))
    account_mode: Mapped[str] = mapped_column(String(14), nullable=False)
    client_order_id: Mapped[str] = mapped_column(String(64), nullable=False)
    broker_order_id: Mapped[str | None] = mapped_column(String(64))
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    side: Mapped[str] = mapped_column(String(4), nullable=False)
    order_type: Mapped[str] = mapped_column(String(12), nullable=False)
    time_in_force: Mapped[str] = mapped_column(String(8), default="day", nullable=False)
    quantity: Mapped[float] = mapped_column(Float, nullable=False)
    limit_price: Mapped[float | None] = mapped_column(Price)
    stop_price: Mapped[float | None] = mapped_column(Price)
    status: Mapped[str] = mapped_column(String(20), default="new", nullable=False)
    filled_quantity: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    avg_fill_price: Mapped[float | None] = mapped_column(Price)
    fees: Mapped[float] = mapped_column(Money, default=0.0, nullable=False)
    slippage: Mapped[float] = mapped_column(Money, default=0.0, nullable=False)
    submitted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    filled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    broker_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONType)


class Position(Base, TimestampMixin):
    __tablename__ = "positions"
    __table_args__ = (
        # At most one OPEN position per user/account/symbol.
        Index(
            "uq_positions_one_open",
            "user_id",
            "account_mode",
            "symbol",
            unique=True,
            sqlite_where=text("closed_at IS NULL"),
            postgresql_where=text("closed_at IS NULL"),
        ),
        CheckConstraint(_in("account_mode", ACCOUNT_MODES), name="account_mode_valid"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    strategy_id: Mapped[int | None] = mapped_column(ForeignKey("strategies.id", ondelete="SET NULL"))
    account_mode: Mapped[str] = mapped_column(String(14), nullable=False)
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    quantity: Mapped[float] = mapped_column(Float, nullable=False)  # signed: <0 short
    avg_entry_price: Mapped[float] = mapped_column(Price, nullable=False)
    last_price: Mapped[float | None] = mapped_column(Price)
    unrealized_pnl: Mapped[float] = mapped_column(Money, default=0.0, nullable=False)
    realized_pnl: Mapped[float] = mapped_column(Money, default=0.0, nullable=False)
    stop_loss: Mapped[float | None] = mapped_column(Price)
    take_profit: Mapped[float | None] = mapped_column(Price)
    opened_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class PaperTrade(Base):
    """A completed round-trip in the simulated paper account."""

    __tablename__ = "paper_trades"
    __table_args__ = (
        Index("ix_paper_trades_user_closed", "user_id", "exit_time"),
        CheckConstraint(_in("side", ("long", "short")), name="side_valid"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    strategy_id: Mapped[int | None] = mapped_column(ForeignKey("strategies.id", ondelete="SET NULL"))
    entry_order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id", ondelete="SET NULL"))
    exit_order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id", ondelete="SET NULL"))
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    side: Mapped[str] = mapped_column(String(5), nullable=False)
    quantity: Mapped[float] = mapped_column(Float, nullable=False)
    entry_price: Mapped[float] = mapped_column(Price, nullable=False)
    exit_price: Mapped[float] = mapped_column(Price, nullable=False)
    entry_time: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    exit_time: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    gross_pnl: Mapped[float] = mapped_column(Money, nullable=False)
    fees: Mapped[float] = mapped_column(Money, default=0.0, nullable=False)
    slippage_cost: Mapped[float] = mapped_column(Money, default=0.0, nullable=False)
    net_pnl: Mapped[float] = mapped_column(Money, nullable=False)
    exit_reason: Mapped[str] = mapped_column(String(24), nullable=False)


# ===================================================================== risk / notifications / audit
class RiskSettings(Base, TimestampMixin):
    """Global risk limits. Enforced by the backend risk engine (Phase 8), never by the UI.

    Defaults are deliberately conservative. ``live_trading_armed`` can only ever be
    honoured when the server-level ``ALGO_LIVE_TRADING_ENABLED`` gate is also true.
    """

    __tablename__ = "risk_settings"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_risk_settings_user"),
        CheckConstraint("max_risk_per_trade_pct > 0 AND max_risk_per_trade_pct <= 10", name="risk_pct_range"),
        CheckConstraint("max_daily_loss > 0", name="daily_loss_positive"),
        CheckConstraint("max_open_positions >= 1", name="open_positions_min"),
        CheckConstraint("max_trades_per_day >= 1", name="trades_per_day_min"),
        CheckConstraint("max_position_size > 0", name="position_size_positive"),
        CheckConstraint("max_drawdown_pct > 0 AND max_drawdown_pct <= 100", name="drawdown_range"),
        CheckConstraint("cooldown_seconds >= 0", name="cooldown_nonneg"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    max_risk_per_trade_pct: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    max_daily_loss: Mapped[float] = mapped_column(Money, default=500.0, nullable=False)
    max_open_positions: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    max_trades_per_day: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    max_position_size: Mapped[float] = mapped_column(Money, default=5000.0, nullable=False)  # notional
    default_stop_loss_pct: Mapped[float | None] = mapped_column(Float, default=1.0)
    default_target_pct: Mapped[float | None] = mapped_column(Float, default=2.0)
    max_drawdown_pct: Mapped[float] = mapped_column(Float, default=10.0, nullable=False)
    cooldown_seconds: Mapped[int] = mapped_column(Integer, default=300, nullable=False)
    session_timezone: Mapped[str] = mapped_column(String(40), default="America/New_York", nullable=False)
    session_start: Mapped[str] = mapped_column(String(5), default="09:45", nullable=False)  # HH:MM
    session_end: Mapped[str] = mapped_column(String(5), default="15:45", nullable=False)
    kill_switch_active: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    kill_switch_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    daily_loss_locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime)
    live_trading_armed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        Index("ix_notifications_user_created", "user_id", "created_at"),
        CheckConstraint(_in("channel", ("telegram", "in_app")), name="channel_valid"),
        CheckConstraint(_in("status", ("pending", "sent", "failed", "suppressed")), name="status_valid"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    channel: Mapped[str] = mapped_column(String(10), nullable=False)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    status: Mapped[str] = mapped_column(String(12), default="pending", nullable=False)
    error: Mapped[str | None] = mapped_column(String(255))
    external_message_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class AuditLog(Base):
    """Append-only record of security- and money-relevant actions. Never stores secrets."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_created", "created_at"),
        Index("ix_audit_logs_action", "action"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    username: Mapped[str | None] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_type: Mapped[str | None] = mapped_column(String(32))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(12), default="success", nullable=False)
    ip_address: Mapped[str | None] = mapped_column(String(45))
    user_agent: Mapped[str | None] = mapped_column(String(200))
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
