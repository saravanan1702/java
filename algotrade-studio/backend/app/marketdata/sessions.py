"""US equity market session detection from a local NYSE calendar.

This is an *approximation* used when no broker clock is available (or to classify
pre/post-market, which the broker clock does not). It knows the standard NYSE
holidays and scheduled early closes, but cannot know ad-hoc closures (e.g. national
days of mourning) - the result is always labelled ``approximate`` and the broker clock
(`MarketDataProvider.get_market_clock`) is authoritative when present.

Hours (America/New_York): pre-market 04:00-09:30, regular 09:30-16:00,
post-market 16:00-20:00. Early-close days: regular ends 13:00, post-market to 17:00.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from dateutil.easter import easter

from app.marketdata.types import SessionInfo

NY = ZoneInfo("America/New_York")
PRE_OPEN = time(4, 0)
REGULAR_OPEN = time(9, 30)
REGULAR_CLOSE = time(16, 0)
EARLY_CLOSE = time(13, 0)
POST_CLOSE = time(20, 0)
POST_CLOSE_EARLY = time(17, 0)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    nxt = date(year + (month == 12), (month % 12) + 1, 1)
    last = nxt - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _observed(d: date) -> date:
    if d.weekday() == 5:  # Saturday -> Friday
        return d - timedelta(days=1)
    if d.weekday() == 6:  # Sunday -> Monday
        return d + timedelta(days=1)
    return d


def nyse_holidays(year: int) -> dict[date, str]:
    holidays: dict[date, str] = {}
    jan1 = date(year, 1, 1)
    # NYSE does not observe a Saturday New Year's Day on the preceding Friday.
    if jan1.weekday() != 5:
        holidays[jan1 + timedelta(days=1) if jan1.weekday() == 6 else jan1] = "New Year's Day"
    holidays[_nth_weekday(year, 1, 0, 3)] = "Martin Luther King Jr. Day"
    holidays[_nth_weekday(year, 2, 0, 3)] = "Washington's Birthday"
    holidays[easter(year) - timedelta(days=2)] = "Good Friday"
    holidays[_last_weekday(year, 5, 0)] = "Memorial Day"
    if year >= 2022:
        holidays[_observed(date(year, 6, 19))] = "Juneteenth"
    holidays[_observed(date(year, 7, 4))] = "Independence Day"
    holidays[_nth_weekday(year, 9, 0, 1)] = "Labor Day"
    holidays[_nth_weekday(year, 11, 3, 4)] = "Thanksgiving Day"
    holidays[_observed(date(year, 12, 25))] = "Christmas Day"
    return holidays


def is_trading_day(d: date) -> bool:
    if d.weekday() >= 5:
        return False
    # Check the neighbouring year too: Jan 1 observed on Dec 31 never happens on NYSE,
    # but a holiday set for `year` can legitimately include dates near year boundaries.
    return d not in nyse_holidays(d.year)


def is_early_close(d: date) -> bool:
    if not is_trading_day(d):
        return False
    thanksgiving = _nth_weekday(d.year, 11, 3, 4)
    if d == thanksgiving + timedelta(days=1):
        return True
    if d == date(d.year, 12, 24):
        return True
    return bool(d == date(d.year, 7, 3) and date(d.year, 7, 4).weekday() < 5)


def _at(d: date, t: time) -> datetime:
    return datetime.combine(d, t, tzinfo=NY).astimezone(UTC)


def next_trading_day(d: date) -> date:
    nxt = d + timedelta(days=1)
    while not is_trading_day(nxt):
        nxt += timedelta(days=1)
    return nxt


def us_equity_session(now: datetime | None = None) -> SessionInfo:
    now = (now or datetime.now(UTC)).astimezone(UTC)
    local_date = now.astimezone(NY).date()
    trading = is_trading_day(local_date)
    early = is_early_close(local_date)

    notes = [
        "Computed from a local NYSE calendar (standard holidays and scheduled early closes). "
        "Ad-hoc closures are unknown; the broker clock is authoritative when available."
    ]
    regular_open = regular_close = None
    session = "closed"
    if trading:
        regular_open = _at(local_date, REGULAR_OPEN)
        regular_close = _at(local_date, EARLY_CLOSE if early else REGULAR_CLOSE)
        pre_open = _at(local_date, PRE_OPEN)
        post_close = _at(local_date, POST_CLOSE_EARLY if early else POST_CLOSE)
        if pre_open <= now < regular_open:
            session = "pre_market"
        elif regular_open <= now < regular_close:
            session = "regular"
        elif regular_close <= now < post_close:
            session = "post_market"
        if early:
            notes.append("Scheduled early close today (13:00 ET).")
    else:
        notes.append(
            nyse_holidays(local_date.year).get(local_date, "Weekend")
            if local_date.weekday() < 5
            else "Weekend"
        )

    if trading and now < _at(local_date, REGULAR_OPEN):
        next_open = _at(local_date, REGULAR_OPEN)
    else:
        next_open = _at(next_trading_day(local_date), REGULAR_OPEN)

    return SessionInfo(
        market="US",
        timestamp=now,
        session=session,  # type: ignore[arg-type]
        is_trading_day=trading,
        is_early_close=early,
        regular_open=regular_open,
        regular_close=regular_close,
        next_regular_open=next_open,
        source="local_nyse_calendar",
        approximate=True,
        notes=notes,
    )
