"""Candle / instrument persistence, on SQLite and on PostgreSQL."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import func, select, text

from app.db import models
from app.db.base import Base
from app.db.session import create_database
from app.marketdata import repository as repo
from app.marketdata.types import AssetClass, Bar, Instrument
from app.migrate import upgrade_to_head
from tests.fakes.provider import T0, make_bars


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def db(request, tmp_path):
    if request.param == "sqlite":
        database = create_database(url=f"sqlite:///{(tmp_path / 'repo.db').as_posix()}")
        Base.metadata.create_all(database.engine)
    else:
        url = request.getfixturevalue("postgres_url")
        upgrade_to_head(url)
        database = create_database(url=url)
        with database.engine.begin() as conn:  # the Postgres database is shared: isolate each test
            names = ", ".join(t.name for t in reversed(Base.metadata.sorted_tables))
            conn.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))
    yield database
    database.dispose()


def aapl(**over) -> Instrument:
    base = dict(
        provider="alpaca",
        symbol="AAPL",
        asset_class=AssetClass.US_EQUITY,
        exchange="NASDAQ",
        name="Apple",
        tradable=True,
    )
    base.update(over)
    return Instrument(**base)


def count_candles(session) -> int:
    return session.scalar(select(func.count()).select_from(models.MarketCandle))


def test_instrument_upsert_inserts_then_updates_in_place(db):
    with db.session_scope() as s:
        first = repo.upsert_instrument(s, aapl())
        first_id = first.id
    with db.session_scope() as s:
        again = repo.upsert_instrument(s, aapl(name="Apple Inc.", tradable=False, exchange="NYSE"))
        assert again.id == first_id and again.name == "Apple Inc." and again.tradable is False
        assert s.scalar(select(func.count()).select_from(models.Instrument)) == 1
        assert repo.get_instrument_row(s, "alpaca", "NOPE") is None


def test_option_contract_fields_round_trip(db):
    from datetime import date

    opt = Instrument(
        provider="alpaca", symbol="AAPL250620C00150000", asset_class=AssetClass.US_OPTION, underlying_symbol="AAPL",
        option_type="call", strike_price=150.0, expiration_date=date(2025, 6, 20), contract_multiplier=100,
    )  # fmt: skip
    with db.session_scope() as s:
        repo.upsert_instrument(s, opt)
    with db.session_scope() as s:
        row = repo.get_instrument_row(s, "alpaca", "AAPL250620C00150000")
        assert (row.underlying_symbol, row.option_type, row.strike_price, row.expiration_date, row.contract_multiplier) == (
            "AAPL", "call", 150.0, date(2025, 6, 20), 100,
        )  # fmt: skip


def test_candle_upsert_is_idempotent_and_updates_changed_values(db):
    with db.session_scope() as s:
        inst = repo.upsert_instrument(s, aapl())
        bars = make_bars(5)
        assert repo.upsert_candles(s, inst.id, "1Min", bars, source="alpaca", feed="iex") == 5
        assert repo.upsert_candles(s, inst.id, "1Min", bars, source="alpaca", feed="iex") == 5
        assert count_candles(s) == 5  # re-fetching the same bars never duplicates
        revised = [bars[0].model_copy(update={"close": 123.0})]  # provider corrected a bar
        repo.upsert_candles(s, inst.id, "1Min", revised, source="alpaca", feed="iex")
        assert count_candles(s) == 5
        got = repo.load_candles(s, inst.id, "1Min", source="alpaca", feed="iex")
        assert got[0].close == 123.0 and len(got) == 5
        inst_id = inst.id
    assert repo.upsert_candles is not None and inst_id


def test_candles_from_different_feeds_timeframes_and_adjustments_never_mix(db):
    with db.session_scope() as s:
        inst = repo.upsert_instrument(s, aapl())
        repo.upsert_candles(s, inst.id, "1Min", make_bars(3, base=100), source="alpaca", feed="iex")
        repo.upsert_candles(s, inst.id, "1Min", make_bars(3, base=200), source="alpaca", feed="sip")
        repo.upsert_candles(s, inst.id, "5Min", make_bars(3, base=300), source="alpaca", feed="iex")
        repo.upsert_candles(
            s, inst.id, "1Min", make_bars(3, base=400), source="alpaca", feed="iex", adjustment="split"
        )
        assert count_candles(s) == 12
        assert repo.load_candles(s, inst.id, "1Min", source="alpaca", feed="iex")[0].open == 100
        assert repo.load_candles(s, inst.id, "1Min", source="alpaca", feed="sip")[0].open == 200
        assert repo.load_candles(s, inst.id, "5Min", source="alpaca", feed="iex")[0].open == 300
        assert (
            repo.load_candles(s, inst.id, "1Min", source="alpaca", feed="iex", adjustment="split")[0].open
            == 400
        )
        assert repo.load_candles(s, inst.id, "1Min", source="polygon", feed="iex") == []


def test_load_candles_filters_range_orders_and_limits(db):
    with db.session_scope() as s:
        inst = repo.upsert_instrument(s, aapl())
        repo.upsert_candles(s, inst.id, "1Min", list(reversed(make_bars(10))), source="alpaca", feed="iex")
        out = repo.load_candles(s, inst.id, "1Min", source="alpaca", feed="iex")
        assert [b.ts for b in out] == sorted(b.ts for b in out) and out[
            0
        ].ts == T0  # ascending regardless of insert order
        window = repo.load_candles(
            s, inst.id, "1Min", source="alpaca", feed="iex", start=T0 + timedelta(minutes=3), end=T0 + timedelta(minutes=6)
        )  # fmt: skip
        assert [b.ts for b in window] == [T0 + timedelta(minutes=m) for m in (3, 4, 5, 6)]
        assert len(repo.load_candles(s, inst.id, "1Min", source="alpaca", feed="iex", limit=2)) == 2
        assert all(b.ts.tzinfo is not None for b in out)


def test_large_batches_are_chunked_correctly(db):
    """> chunk size for both dialects (50 on SQLite, 1000 on PostgreSQL)."""
    n = 2300
    bars = make_bars(n)
    with db.session_scope() as s:
        inst = repo.upsert_instrument(s, aapl())
        assert repo.upsert_candles(s, inst.id, "1Min", bars, source="alpaca", feed="iex") == n
        assert count_candles(s) == n
        assert repo.upsert_candles(s, inst.id, "1Min", bars, source="alpaca", feed="iex") == n
        assert count_candles(s) == n
        last = repo.load_candles(s, inst.id, "1Min", source="alpaca", feed="iex")[-1]
        assert last.ts == bars[-1].ts and last.close == bars[-1].close


def test_empty_upsert_is_a_noop(db):
    with db.session_scope() as s:
        inst = repo.upsert_instrument(s, aapl())
        assert repo.upsert_candles(s, inst.id, "1Min", [], source="alpaca") == 0


def test_optional_fields_survive_as_null(db):
    bar = Bar(ts=T0, open=1, high=2, low=1, close=2, volume=0)
    with db.session_scope() as s:
        inst = repo.upsert_instrument(s, aapl())
        repo.upsert_candles(s, inst.id, "1Day", [bar], source="alpaca")
        got = repo.load_candles(s, inst.id, "1Day", source="alpaca")[0]
        assert got.trade_count is None and got.vwap is None and got.volume == 0
