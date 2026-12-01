from __future__ import annotations

from datetime import UTC, datetime

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.exc import IntegrityError, StatementError

from app.db import models
from app.db.base import Base
from app.db.session import create_database
from app.migrate import upgrade_to_head

REQUIRED_TABLES = {
    "users", "api_credentials", "instruments", "market_candles", "indicators", "strategies",
    "strategy_configurations", "backtest_runs", "backtest_trades", "signals", "orders",
    "positions", "paper_trades", "risk_settings", "notifications", "audit_logs",
}  # fmt: skip


def test_all_required_tables_are_modelled():
    assert set(Base.metadata.tables) == REQUIRED_TABLES


def _drift(url: str):
    engine = create_engine(url)
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"compare_type": True})
        return compare_metadata(ctx, Base.metadata), set(inspect(conn).get_table_names())


def test_sqlite_migration_matches_models(tmp_path):
    url = f"sqlite:///{(tmp_path / 'm.db').as_posix()}"
    upgrade_to_head(url)
    diff, tables = _drift(url)
    assert diff == [], f"models and migration have drifted: {diff}"
    assert tables >= REQUIRED_TABLES


@pytest.mark.postgres
def test_postgres_migration_matches_models(postgres_url):
    upgrade_to_head(postgres_url)
    diff, tables = _drift(postgres_url)
    assert diff == []
    assert tables >= REQUIRED_TABLES


@pytest.fixture
def db(tmp_path):
    database = create_database(url=f"sqlite:///{(tmp_path / 'models.db').as_posix()}")
    Base.metadata.create_all(database.engine)
    yield database
    database.dispose()


@pytest.fixture
def user(db):
    with db.session_scope() as s:
        u = models.User(username="u", password_hash="x")
        s.add(u)
        s.flush()
        return u.id


def test_datetimes_roundtrip_as_utc_and_naive_is_rejected(db):
    ts = datetime(2025, 1, 2, 14, 30, tzinfo=UTC)
    with db.session_scope() as s:
        s.add(models.AuditLog(action="x", created_at=ts))
    with db.session_scope() as s:
        got = s.scalar(select(models.AuditLog)).created_at
    assert got == ts and got.tzinfo is not None
    # SQLAlchemy wraps the type's ValueError in a StatementError; the message is preserved.
    with pytest.raises(StatementError, match="Naive datetime"), db.session_scope() as s:
        s.add(models.AuditLog(action="y", created_at=datetime(2025, 1, 1)))
        s.flush()


def test_only_one_open_position_per_symbol_but_history_allowed(db, user):
    def pos(closed: bool):
        return models.Position(
            user_id=user, account_mode="paper_sim", symbol="AAPL", quantity=1, avg_entry_price=100,
            closed_at=datetime.now(UTC) if closed else None,
        )  # fmt: skip

    with db.session_scope() as s:
        s.add_all([pos(True), pos(True), pos(False)])  # many closed + one open: fine
    with pytest.raises(IntegrityError), db.session_scope() as s:
        s.add(pos(False))  # second open position: rejected by the database itself


def test_risk_settings_constraints_enforced_in_database(db, user):
    with db.session_scope() as s:
        s.add(models.RiskSettings(user_id=user))
    with db.session_scope() as s:
        rs = s.scalar(select(models.RiskSettings))
        # Conservative defaults, live trading not armed
        assert (rs.max_risk_per_trade_pct, rs.max_open_positions, rs.live_trading_armed) == (1.0, 3, False)
        assert rs.kill_switch_active is False

    invalid = [
        {"max_risk_per_trade_pct": 50},
        {"max_daily_loss": 0},
        {"max_open_positions": 0},
        {"max_trades_per_day": 0},
        {"max_position_size": 0},
        {"max_drawdown_pct": 0},
        {"cooldown_seconds": -1},
    ]
    for i, bad in enumerate(invalid):
        # A fresh real user each time, so the failure can only come from the CHECK constraint
        # (not the foreign key or the one-settings-row-per-user unique constraint).
        with db.session_scope() as s:
            other = models.User(username=f"risk{i}", password_hash="x")
            s.add(other)
            s.flush()
            other_id = other.id
        with pytest.raises(IntegrityError, match="CHECK constraint failed"), db.session_scope() as s:
            s.add(models.RiskSettings(user_id=other_id, **bad))
            s.flush()


def _candle(instrument_id: int, *, feed: str = "default", high: float = 2, low: float = 1):
    return models.MarketCandle(
        instrument_id=instrument_id,
        timeframe="1Min",
        ts=datetime(2025, 1, 2, 14, 30, tzinfo=UTC),
        open=1.5,
        high=high,
        low=low,
        close=1.5,
        volume=1,
        source="alpaca",
        feed=feed,
        adjustment="raw",
    )


@pytest.fixture
def instrument_id(db):
    with db.session_scope() as s:
        inst = models.Instrument(provider="alpaca", symbol="AAPL", asset_class="us_equity")
        s.add(inst)
        s.flush()
        return inst.id


def test_candle_uniqueness_includes_feed_so_feeds_do_not_collide(db, instrument_id):
    with db.session_scope() as s:
        s.add_all([_candle(instrument_id, feed="iex"), _candle(instrument_id, feed="sip")])  # allowed
    with pytest.raises(IntegrityError, match="UNIQUE constraint failed"), db.session_scope() as s:
        s.add(_candle(instrument_id, feed="iex"))  # exact duplicate of an existing candle
        s.flush()


def test_candle_check_constraints(db, instrument_id):
    with pytest.raises(IntegrityError, match="CHECK constraint failed"), db.session_scope() as s:
        s.add(_candle(instrument_id, high=1, low=2))  # high < low
        s.flush()


def test_signal_dedupe_key_unique_and_status_constrained(db):
    def sig(key, status="new"):
        return models.Signal(
            symbol="AAPL", side="buy", signal_type="entry", timeframe="1Min", bar_time=datetime.now(UTC),
            price=100, dedupe_key=key, status=status,
        )  # fmt: skip

    with db.session_scope() as s:
        s.add(sig("k1"))
    with pytest.raises(IntegrityError), db.session_scope() as s:
        s.add(sig("k1"))
    with pytest.raises(IntegrityError), db.session_scope() as s:
        s.add(sig("k2", status="bogus"))


def test_credentials_unique_per_user_provider_mode_and_cascade(db, user):
    def cred(mode):
        return models.ApiCredential(
            user_id=user, provider="alpaca", mode=mode, api_key_encrypted="enc", key_hint="****1234"
        )

    with db.session_scope() as s:
        s.add_all([cred("paper"), cred("live")])  # paper and live coexist, separately
    with pytest.raises(IntegrityError), db.session_scope() as s:
        s.add(cred("paper"))
    with pytest.raises(IntegrityError), db.session_scope() as s:
        s.add(cred("sandbox"))  # invalid mode
    with db.session_scope() as s:
        s.delete(s.get(models.User, user))
    with db.session_scope() as s:
        assert s.scalar(select(models.ApiCredential)) is None  # cascade delete (FKs enforced)
