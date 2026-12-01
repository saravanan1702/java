"""OHLCV data validation.

Run on every provider response before bars are cached, persisted or used. Bars that
cannot be right are *dropped and reported* (never silently "fixed"); suspicious but
possible data (gaps, big jumps) is reported without being altered.

Notes on what is and is not an error
------------------------------------
* Missing intervals are normal for illiquid symbols (providers only emit bars for
  intervals that had trades), so gaps are reported as ``info``, never dropped.
* Large close-to-close moves are flagged ``warning`` (``suspect_outlier``) - they can
  be genuine (earnings, unadjusted splits) so the bar is kept.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from app.marketdata.types import (
    Bar,
    Timeframe,
    ValidationIssue,
    ValidationReport,
    is_finite_number,
)

MAX_ISSUES = 100
DEFAULT_OUTLIER_THRESHOLD = 0.5  # 50% close-to-close
_NY = ZoneInfo("America/New_York")


class _Issues:
    def __init__(self, cap: int) -> None:
        self.items: list[ValidationIssue] = []
        self.cap = cap
        self.truncated = False

    def add(self, code: str, severity: str, ts: datetime | None, detail: str) -> None:
        if len(self.items) >= self.cap:
            self.truncated = True
            return
        self.items.append(
            ValidationIssue(code=code, severity=severity, ts=ts, detail=detail)  # type: ignore[arg-type]
        )


def _bar_defect(bar: Bar) -> tuple[str, str] | None:
    """Return (code, detail) if the bar is structurally impossible."""
    values = (bar.open, bar.high, bar.low, bar.close, bar.volume)
    if not all(is_finite_number(v) for v in values):
        return "non_finite", "OHLCV contains NaN/inf"
    if min(bar.open, bar.high, bar.low, bar.close) <= 0:
        return "non_positive_price", "price <= 0"
    if bar.volume < 0:
        return "negative_volume", f"volume {bar.volume} < 0"
    if bar.high < bar.low:
        return "high_below_low", f"high {bar.high} < low {bar.low}"
    if bar.high < max(bar.open, bar.close):
        return "high_below_body", f"high {bar.high} < max(open, close)"
    if bar.low > min(bar.open, bar.close):
        return "low_above_body", f"low {bar.low} > min(open, close)"
    return None


def validate_bars(
    bars: Sequence[Bar],
    timeframe: Timeframe,
    *,
    now: datetime | None = None,
    max_issues: int = MAX_ISSUES,
    outlier_threshold: float = DEFAULT_OUTLIER_THRESHOLD,
    session_tz: ZoneInfo = _NY,
) -> tuple[list[Bar], ValidationReport]:
    now = now or datetime.now(UTC)
    issues = _Issues(max_issues)
    received = len(bars)

    out_of_order = any(bars[i].ts < bars[i - 1].ts for i in range(1, received))
    if out_of_order:
        issues.add("out_of_order", "warning", None, "provider returned bars out of order; sorted")

    # Allow one bar-length of slack for clock skew, but nothing further in the future.
    horizon = now + timedelta(seconds=(timeframe.seconds or 86400))
    kept: list[Bar] = []
    dropped = 0
    for bar in bars:
        defect = _bar_defect(bar)
        if defect:
            dropped += 1
            issues.add(defect[0], "error", bar.ts, f"bar dropped: {defect[1]}")
            continue
        if bar.ts > horizon:
            dropped += 1
            issues.add("future_timestamp", "error", bar.ts, "bar dropped: timestamp in the future")
            continue
        if bar.vwap is not None and (not is_finite_number(bar.vwap) or not (bar.low <= bar.vwap <= bar.high)):
            issues.add("vwap_outside_range", "warning", bar.ts, "vwap outside [low, high]; cleared")
            bar = bar.model_copy(update={"vwap": None})
        kept.append(bar)

    kept.sort(key=lambda b: b.ts)

    unique: list[Bar] = []
    duplicates = 0
    for bar in kept:
        if unique and unique[-1].ts == bar.ts:
            duplicates += 1
            issues.add("duplicate_timestamp", "warning", bar.ts, "duplicate bar; kept the last")
            unique[-1] = bar
        else:
            unique.append(bar)

    gap_count = 0
    largest_gap: int | None = None
    suspect = 0
    expected = timeframe.seconds
    for prev, cur in zip(unique, unique[1:], strict=False):
        same_session_day = prev.ts.astimezone(session_tz).date() == cur.ts.astimezone(session_tz).date()
        if timeframe.is_intraday and expected and same_session_day:
            delta = int((cur.ts - prev.ts).total_seconds())
            if delta > expected:
                gap_count += 1
                largest_gap = max(largest_gap or 0, delta)
        if timeframe.is_intraday and not same_session_day:
            continue  # overnight move is not comparable to an intraday jump
        change = abs(cur.close / prev.close - 1)
        if change > outlier_threshold:
            suspect += 1
            issues.add(
                "suspect_outlier",
                "warning",
                cur.ts,
                f"close moved {change:.0%} vs previous bar (kept; verify splits/data)",
            )
    if gap_count:
        issues.add(
            "intraday_gaps",
            "info",
            None,
            f"{gap_count} gap(s) inside trading days (largest {largest_gap}s). Normal for "
            "illiquid symbols: providers omit intervals with no trades.",
        )

    report = ValidationReport(
        received=received,
        accepted=len(unique),
        dropped=dropped,
        duplicates_removed=duplicates,
        out_of_order=out_of_order,
        gap_count=gap_count,
        largest_gap_seconds=largest_gap,
        suspect_outliers=suspect,
        issues=issues.items,
        issues_truncated=issues.truncated,
    )
    return unique, report
