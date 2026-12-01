from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import pytest

from app.marketdata.types import Bar, InvalidTimeframe, Timeframe
from app.marketdata.validation import validate_bars

T0 = datetime(2025, 1, 2, 14, 30, tzinfo=UTC)  # 09:30 ET, a Thursday
NOW = T0 + timedelta(days=1)
ONE_MIN = Timeframe.parse("1Min")


def bar(i: int = 0, *, o=100.0, h=101.0, lo=99.0, c=100.5, v=1000.0, **kw) -> Bar:
    return Bar(ts=T0 + timedelta(minutes=i), open=o, high=h, low=lo, close=c, volume=v, **kw)


# ----------------------------------------------------------------------------- timeframe
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1Min", "1Min"), ("5m", "5Min"), ("15min", "15Min"), ("1Hour", "1Hour"), ("4h", "4Hour"),
        ("1Day", "1Day"), ("1d", "1Day"), ("1Week", "1Week"), ("1w", "1Week"), ("1Month", "1Month"),
        ("3M", "3Month"), ("1m", "1Min"),
    ],
)  # fmt: skip
def test_timeframe_parse(text, expected):
    assert str(Timeframe.parse(text)) == expected


@pytest.mark.parametrize("text", ["", "abc", "0Min", "60Min", "24Hour", "2Day", "5Month", "1x", "Min"])
def test_invalid_timeframes(text):
    with pytest.raises((InvalidTimeframe, ValueError)):
        Timeframe.parse(text)


def test_timeframe_seconds_and_intraday():
    assert Timeframe.parse("5Min").seconds == 300
    assert Timeframe.parse("1Hour").seconds == 3600
    assert Timeframe.parse("1Month").seconds is None
    assert Timeframe.parse("1Min").is_intraday and not Timeframe.parse("1Day").is_intraday


def test_naive_datetimes_rejected_in_models():
    with pytest.raises(ValueError, match="naive"):
        Bar(ts=datetime(2025, 1, 1), open=1, high=1, low=1, close=1, volume=0)


# ----------------------------------------------------------------------------- validation
def test_clean_data_passes_untouched():
    bars = [bar(i) for i in range(5)]
    clean, report = validate_bars(bars, ONE_MIN, now=NOW)
    assert clean == bars
    assert report.ok and report.received == 5 and report.accepted == 5 and report.dropped == 0


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"h": 98.0}, "high_below_low"),  # high < low
        ({"h": 100.2, "c": 100.5}, "high_below_body"),  # high below close
        ({"lo": 100.2, "o": 100.0}, "low_above_body"),  # low above open
        ({"lo": -1.0}, "non_positive_price"),
        ({"o": 0.0, "lo": 0.0}, "non_positive_price"),
        ({"v": -5.0}, "negative_volume"),
        ({"c": math.nan}, "non_finite"),
        ({"h": math.inf}, "non_finite"),
    ],
)  # fmt: skip
def test_structurally_impossible_bars_are_dropped_and_reported(kwargs, code):
    bars = [bar(0), bar(1, **kwargs), bar(2)]
    clean, report = validate_bars(bars, ONE_MIN, now=NOW)
    assert [b.ts for b in clean] == [bars[0].ts, bars[2].ts]
    assert report.dropped == 1 and not report.ok
    assert code in {i.code for i in report.issues}


def test_future_bars_dropped():
    bars = [bar(0), bar(60 * 24 * 3)]  # three days ahead of NOW
    clean, report = validate_bars(bars, ONE_MIN, now=NOW)
    assert len(clean) == 1 and "future_timestamp" in {i.code for i in report.issues}


def test_out_of_order_sorted_and_duplicates_collapsed_keeping_last():
    first = bar(1, c=100.1)
    dup_last = bar(1, c=100.9)
    clean, report = validate_bars([bar(2), first, bar(0), dup_last], ONE_MIN, now=NOW)
    assert [b.ts for b in clean] == sorted(b.ts for b in clean)
    assert len(clean) == 3 and report.duplicates_removed == 1 and report.out_of_order
    assert next(b for b in clean if b.ts == first.ts).close == 100.9  # last duplicate wins


def test_intraday_gaps_are_info_only_and_overnight_is_not_a_gap():
    next_day = T0 + timedelta(days=1)
    bars = [
        bar(0), bar(1), bar(5),  # 4-minute hole inside the same session
        Bar(ts=next_day, open=100, high=101, low=99, close=100.5, volume=1),  # overnight: ignore
    ]  # fmt: skip
    clean, report = validate_bars(bars, ONE_MIN, now=NOW + timedelta(days=2))
    assert len(clean) == 4 and report.ok  # gaps never cause drops
    assert report.gap_count == 1 and report.largest_gap_seconds == 240
    assert any(i.code == "intraday_gaps" and i.severity == "info" for i in report.issues)


def test_big_jumps_flagged_but_kept():
    bars = [bar(0), bar(1, o=160, h=161, lo=159, c=160)]  # +60%
    clean, report = validate_bars(bars, ONE_MIN, now=NOW)
    assert len(clean) == 2 and report.suspect_outliers == 1 and report.ok


def test_overnight_move_not_flagged_as_intraday_outlier():
    bars = [bar(0), Bar(ts=T0 + timedelta(days=1), open=160, high=161, low=159, close=160, volume=1)]
    _, report = validate_bars(bars, ONE_MIN, now=NOW + timedelta(days=2))
    assert report.suspect_outliers == 0


def test_vwap_outside_range_is_cleared_with_warning():
    clean, report = validate_bars([bar(0, vwap=500.0)], ONE_MIN, now=NOW)
    assert clean[0].vwap is None
    assert any(i.code == "vwap_outside_range" for i in report.issues) and report.ok


def test_issue_list_is_capped():
    bars = [bar(i, h=1.0) for i in range(300)]  # all invalid
    clean, report = validate_bars(bars, ONE_MIN, now=NOW, max_issues=10)
    assert clean == [] and report.dropped == 300 and len(report.issues) == 10 and report.issues_truncated


def test_empty_input():
    clean, report = validate_bars([], ONE_MIN, now=NOW)
    assert clean == [] and report.received == 0 and report.ok
