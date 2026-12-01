"""Persistence for instruments and candles (SQLite + PostgreSQL)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import models
from app.db.base import utcnow
from app.marketdata.types import Bar, Instrument

_CANDLE_KEY = ["instrument_id", "timeframe", "ts", "source", "feed", "adjustment"]
_CANDLE_UPDATE = ["open", "high", "low", "close", "volume", "trade_count", "vwap", "is_sample", "fetched_at"]


def _apply_instrument(row: models.Instrument, inst: Instrument) -> None:
    row.provider_asset_id = inst.provider_asset_id
    row.asset_class = inst.asset_class.value
    row.exchange = inst.exchange
    row.name = inst.name
    row.currency = inst.currency
    row.tradable = inst.tradable
    row.fractionable = inst.fractionable
    row.shortable = inst.shortable
    row.lot_size = inst.lot_size
    row.min_order_size = inst.min_order_size
    row.price_increment = inst.price_increment
    row.underlying_symbol = inst.underlying_symbol
    row.option_type = inst.option_type
    row.strike_price = inst.strike_price
    row.expiration_date = inst.expiration_date
    row.contract_multiplier = inst.contract_multiplier
    row.extra = inst.extra


def get_instrument_row(session: Session, provider: str, symbol: str) -> models.Instrument | None:
    return session.scalar(
        select(models.Instrument).where(
            models.Instrument.provider == provider, models.Instrument.symbol == symbol
        )
    )


def upsert_instrument(session: Session, inst: Instrument) -> models.Instrument:
    row = get_instrument_row(session, inst.provider, inst.symbol)
    if row is None:
        row = models.Instrument(provider=inst.provider, symbol=inst.symbol)
        _apply_instrument(row, inst)
        session.add(row)
        try:
            session.flush()
        except IntegrityError:  # lost a race with a concurrent insert
            session.rollback()
            row = get_instrument_row(session, inst.provider, inst.symbol)
            if row is None:
                raise
            _apply_instrument(row, inst)
            session.flush()
    else:
        _apply_instrument(row, inst)
        row.updated_at = utcnow()
        session.flush()
    return row


def _insert_for(session: Session):  # type: ignore[no-untyped-def]
    name = session.get_bind().dialect.name
    if name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    elif name == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:  # pragma: no cover
        raise NotImplementedError(f"upsert not implemented for dialect {name}")
    return insert, name


def upsert_candles(
    session: Session,
    instrument_id: int,
    timeframe: str,
    bars: Sequence[Bar],
    *,
    source: str,
    feed: str = "default",
    adjustment: str = "raw",
    is_sample: bool = False,
) -> int:
    """Insert or update candles; returns the number of rows written. Idempotent."""
    if not bars:
        return 0
    insert, dialect = _insert_for(session)
    fetched_at = utcnow()
    rows = [
        {
            "instrument_id": instrument_id,
            "timeframe": timeframe,
            "ts": b.ts,
            "open": b.open,
            "high": b.high,
            "low": b.low,
            "close": b.close,
            "volume": b.volume,
            "trade_count": b.trade_count,
            "vwap": b.vwap,
            "source": source,
            "feed": feed,
            "adjustment": adjustment,
            "is_sample": is_sample,
            "fetched_at": fetched_at,
        }
        for b in bars
    ]
    chunk = 50 if dialect == "sqlite" else 1000  # stay under SQLite's bound-variable limit
    for i in range(0, len(rows), chunk):
        stmt = insert(models.MarketCandle).values(rows[i : i + chunk])
        stmt = stmt.on_conflict_do_update(
            index_elements=_CANDLE_KEY, set_={c: getattr(stmt.excluded, c) for c in _CANDLE_UPDATE}
        )
        session.execute(stmt)
    return len(rows)


def load_candles(
    session: Session,
    instrument_id: int,
    timeframe: str,
    *,
    source: str,
    feed: str = "default",
    adjustment: str = "raw",
    start: datetime | None = None,
    end: datetime | None = None,
    limit: int | None = None,
) -> list[Bar]:
    """Stored candles, ascending. Filters on provenance so feeds never mix."""
    q = select(models.MarketCandle).where(
        models.MarketCandle.instrument_id == instrument_id,
        models.MarketCandle.timeframe == timeframe,
        models.MarketCandle.source == source,
        models.MarketCandle.feed == feed,
        models.MarketCandle.adjustment == adjustment,
    )
    if start is not None:
        q = q.where(models.MarketCandle.ts >= start)
    if end is not None:
        q = q.where(models.MarketCandle.ts <= end)
    q = q.order_by(models.MarketCandle.ts.asc())
    if limit:
        q = q.limit(limit)
    return [
        Bar(
            ts=r.ts,
            open=r.open,
            high=r.high,
            low=r.low,
            close=r.close,
            volume=r.volume,
            trade_count=r.trade_count,
            vwap=r.vwap,
        )
        for r in session.scalars(q)
    ]
