from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from app.marketdata.errors import ProviderError, ProviderRateLimited, ProviderUnavailable
from app.marketdata.resilience import RateLimiter, retry_call
from app.marketdata.sessions import (
    is_early_close,
    is_trading_day,
    nyse_holidays,
    us_equity_session,
)


def utc(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=UTC)


# ----------------------------------------------------------------------------- calendar
HOLIDAYS_2025 = {
    date(2025, 1, 1), date(2025, 1, 20), date(2025, 2, 17), date(2025, 4, 18), date(2025, 5, 26),
    date(2025, 6, 19), date(2025, 7, 4), date(2025, 9, 1), date(2025, 11, 27), date(2025, 12, 25),
}  # fmt: skip
HOLIDAYS_2026 = {
    date(2026, 1, 1), date(2026, 1, 19), date(2026, 2, 16), date(2026, 4, 3), date(2026, 5, 25),
    date(2026, 6, 19), date(2026, 7, 3), date(2026, 9, 7), date(2026, 11, 26), date(2026, 12, 25),
}  # fmt: skip


@pytest.mark.parametrize(("year", "expected"), [(2025, HOLIDAYS_2025), (2026, HOLIDAYS_2026)])
def test_known_nyse_holidays(year, expected):
    assert set(nyse_holidays(year)) == expected


def test_weekend_observance_rules():
    # 2026-07-04 is a Saturday -> observed Friday 07-03.
    assert not is_trading_day(date(2026, 7, 3))
    # 2027-12-25 is a Saturday -> observed Friday 12-24 (so no early close that day either).
    assert not is_trading_day(date(2027, 12, 24)) and not is_early_close(date(2027, 12, 24))
    # 2022-01-01 was a Saturday: NYSE did NOT close Friday 2021-12-31.
    assert is_trading_day(date(2021, 12, 31))
    # 2023-01-01 was a Sunday -> observed Monday 01-02.
    assert not is_trading_day(date(2023, 1, 2))


def test_early_closes():
    assert is_early_close(date(2025, 11, 28))  # day after Thanksgiving
    assert is_early_close(date(2025, 12, 24))  # Christmas Eve (Wednesday)
    assert is_early_close(date(2025, 7, 3))  # day before a Friday July 4th
    assert not is_early_close(date(2026, 7, 2))  # July 3rd is the holiday in 2026
    assert not is_early_close(date(2025, 12, 26))
    assert not is_early_close(date(2025, 11, 27))  # holiday, not early close


def test_session_classification_through_a_trading_day():
    # Tuesday 2025-12-02, EST (UTC-5)
    cases = {
        "2025-12-02T08:00:00": "closed",  # 03:00 ET
        "2025-12-02T09:00:00": "pre_market",  # 04:00 ET
        "2025-12-02T14:29:59": "pre_market",
        "2025-12-02T14:30:00": "regular",  # 09:30 ET
        "2025-12-02T20:59:59": "regular",
        "2025-12-02T21:00:00": "post_market",  # 16:00 ET
        "2025-12-03T00:59:59": "post_market",
        "2025-12-03T01:00:00": "closed",  # 20:00 ET
    }
    for ts, expected in cases.items():
        assert us_equity_session(utc(ts)).session == expected, ts


def test_session_handles_daylight_saving():
    # Monday 2025-07-14, EDT (UTC-4): regular session opens 13:30 UTC.
    assert us_equity_session(utc("2025-07-14T13:29:00")).session == "pre_market"
    assert us_equity_session(utc("2025-07-14T13:30:00")).session == "regular"


def test_early_close_day_session_boundaries():
    # Friday 2025-11-28 (EST): regular ends 13:00 ET = 18:00 UTC; post-market to 17:00 ET = 22:00 UTC.
    info = us_equity_session(utc("2025-11-28T17:59:00"))
    assert info.session == "regular" and info.is_early_close
    assert us_equity_session(utc("2025-11-28T18:00:00")).session == "post_market"
    assert us_equity_session(utc("2025-11-28T22:00:00")).session == "closed"


def test_closed_days_and_next_open():
    sat = us_equity_session(utc("2025-12-06T15:00:00"))
    assert sat.session == "closed" and not sat.is_trading_day
    assert sat.next_regular_open == utc("2025-12-08T14:30:00")  # Monday 09:30 ET
    xmas = us_equity_session(utc("2025-12-25T15:00:00"))
    assert not xmas.is_trading_day and xmas.next_regular_open == utc("2025-12-26T14:30:00")
    tue_pre = us_equity_session(utc("2025-12-02T10:00:00"))
    assert tue_pre.next_regular_open == utc("2025-12-02T14:30:00")  # same day, still ahead


def test_session_is_always_labelled_approximate():
    info = us_equity_session(utc("2025-12-02T15:00:00"))
    assert info.approximate and info.source == "local_nyse_calendar"


# ----------------------------------------------------------------------------- rate limiter
class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0
        self.slept: list[float] = []

    def now(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.slept.append(s)
        self.t += s


def test_rate_limiter_allows_burst_then_throttles_to_rate():
    clock = FakeClock()
    limiter = RateLimiter(60, burst=3, clock=clock.now, sleep=clock.sleep)  # 1 token/sec
    for _ in range(3):
        assert limiter.acquire() == 0.0  # burst is free
    assert limiter.acquire() == pytest.approx(1.0)  # 4th call must wait for a refill
    assert limiter.acquire() == pytest.approx(1.0)
    assert clock.slept == pytest.approx([1.0, 1.0])


def test_rate_limiter_long_run_never_exceeds_configured_rate():
    clock = FakeClock()
    limiter = RateLimiter(120, burst=5, clock=clock.now, sleep=clock.sleep)  # 2/sec
    start = clock.t
    for _ in range(125):
        limiter.acquire()
    elapsed = clock.t - start
    # 125 calls = burst(5) + 120 refilled tokens at 2/sec -> 60s
    assert elapsed == pytest.approx(60.0, abs=0.01)


def test_rate_limiter_fails_fast_instead_of_blocking_forever():
    clock = FakeClock()
    limiter = RateLimiter(6, burst=1, clock=clock.now, sleep=clock.sleep)  # 1 per 10s
    limiter.acquire()
    with pytest.raises(ProviderRateLimited) as exc:
        limiter.acquire(timeout=2.0)
    assert exc.value.retry_after == pytest.approx(10.0)


def test_penalize_pauses_everyone_after_a_429():
    clock = FakeClock()
    limiter = RateLimiter(600, burst=10, clock=clock.now, sleep=clock.sleep)
    limiter.penalize(5.0)
    assert limiter.acquire() >= 5.0


def test_rate_limiter_validates_input():
    with pytest.raises(ValueError):
        RateLimiter(0)


# ----------------------------------------------------------------------------- retry
def test_retry_recovers_after_transient_errors_with_backoff():
    calls, sleeps = [], []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise ProviderUnavailable("down")
        return "ok"

    assert retry_call(flaky, attempts=4, base_delay=1.0, sleep=sleeps.append, jitter=lambda: 1.0) == "ok"
    assert len(calls) == 3 and sleeps == [1.0, 2.0]  # exponential


def test_retry_honours_retry_after_and_caps_it():
    sleeps, calls = [], []

    def limited():
        calls.append(1)
        if len(calls) == 1:
            raise ProviderRateLimited("slow down", retry_after=7)
        if len(calls) == 2:
            raise ProviderRateLimited("slow down", retry_after=999)
        return 1

    retry_call(limited, attempts=3, max_delay=20, sleep=sleeps.append)
    assert sleeps == [7.0, 20.0]


def test_retry_does_not_retry_permanent_errors():
    calls = []

    def bad():
        calls.append(1)
        raise ProviderError("nope")  # retryable = False

    with pytest.raises(ProviderError):
        retry_call(bad, attempts=5, sleep=lambda _: None)
    assert len(calls) == 1


def test_retry_gives_up_after_max_attempts():
    calls = []

    def always():
        calls.append(1)
        raise ProviderUnavailable("down")

    with pytest.raises(ProviderUnavailable):
        retry_call(always, attempts=3, sleep=lambda _: None)
    assert len(calls) == 3
