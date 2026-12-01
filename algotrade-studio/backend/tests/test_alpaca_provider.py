from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone

import pytest
import requests
from alpaca.data.enums import Adjustment, DataFeed
from alpaca.data.requests import OptionBarsRequest, StockBarsRequest
from alpaca.data.timeframe import TimeFrame, TimeFrameUnit

from app.marketdata.alpaca.mapping import classify_error, to_alpaca_timeframe
from app.marketdata.alpaca.provider import ALPACA_CAPABILITIES, AlpacaProvider
from app.marketdata.errors import (
    InvalidProviderRequest,
    ProviderAuthError,
    ProviderError,
    ProviderPermissionError,
    ProviderRateLimited,
    ProviderUnavailable,
    SymbolNotFound,
    UnsupportedCapability,
)
from app.marketdata.resilience import RateLimiter
from app.marketdata.types import AssetClass, Timeframe
from tests.fakes.alpaca_sdk import (
    FakeOptionClient,
    FakeStockClient,
    FakeTradingClient,
    api_error,
    raw_bar,
)

START = datetime(2025, 1, 2, 14, 30, tzinfo=UTC)
END = datetime(2025, 1, 2, 21, 0, tzinfo=UTC)


class FakeTime:
    """One clock for both the retry sleeper and the rate limiter, as in production."""

    def __init__(self) -> None:
        self.t = 0.0
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self.t

    def __call__(self, seconds: float) -> None:  # used as `sleep`
        self.sleeps.append(seconds)
        self.t += seconds


@pytest.fixture
def stock():
    return FakeStockClient()


@pytest.fixture
def option():
    return FakeOptionClient()


@pytest.fixture
def trading():
    return FakeTradingClient()


@pytest.fixture
def sleeper():
    return FakeTime()


@pytest.fixture
def provider(stock, option, trading, sleeper):
    return AlpacaProvider(
        "PKTESTKEY123456",
        "secretsecretsecret",
        mode="paper",
        limiter=RateLimiter(100_000, clock=sleeper.now, sleep=sleeper),
        sleep=sleeper,
        stock_client=stock,
        option_client=option,
        trading_client=trading,
    )


# ----------------------------------------------------------------------------- capabilities
def test_capabilities_are_honest_about_markets():
    caps = ALPACA_CAPABILITIES
    assert caps.markets == ["US"]
    assert set(caps.asset_classes) == {AssetClass.US_EQUITY, AssetClass.US_OPTION}
    blob = " ".join(caps.unsupported + caps.notes).lower()
    assert "nse" in blob and "nifty" in blob
    assert caps.supports_paper_trading and caps.supports_streaming
    assert "iex" in caps.data_feeds and caps.default_feed == "iex"


def test_phase1_provider_has_no_order_placement_surface(provider):
    for name in ("submit_order", "place_order", "cancel_order", "close_position", "create_order"):
        assert not hasattr(provider, name)


# ----------------------------------------------------------------------------- bars
def test_stock_bars_request_is_built_correctly_and_mapped(provider, stock):
    stock.bars = {"AAPL": [raw_bar(0), raw_bar(1, c=101.0, h=101.5)]}
    bars = provider.get_bars("AAPL", Timeframe.parse("5Min"), START, END, limit=500)

    request = stock.bar_requests[0]
    assert isinstance(request, StockBarsRequest)
    assert request.symbol_or_symbols == "AAPL"
    assert request.timeframe.amount == 5 and request.timeframe.unit == TimeFrameUnit.Minute
    assert request.feed == DataFeed.IEX  # free feed by default, never SIP implicitly
    assert request.adjustment == Adjustment.RAW
    # alpaca-py stores request times as naive UTC; they must equal our UTC instants.
    assert (request.start, request.end, request.limit) == (
        START.replace(tzinfo=None),
        END.replace(tzinfo=None),
        500,
    )

    assert [b.close for b in bars] == [100.5, 101.0]
    assert bars[0].ts == datetime(2025, 1, 2, 14, 30, tzinfo=UTC)
    assert bars[0].trade_count == 10 and bars[0].vwap == 100.2


def test_explicit_feed_and_adjustment_are_passed_through(provider, stock):
    provider.get_bars("AAPL", Timeframe.parse("1Day"), START, END, feed="sip", adjustment="split")
    request = stock.bar_requests[0]
    assert request.feed == DataFeed.SIP and request.adjustment == Adjustment.SPLIT


def test_non_utc_inputs_are_converted_to_the_same_utc_instant(provider, stock):
    new_york = timezone(timedelta(hours=-5))
    local_open = datetime(2025, 1, 2, 9, 30, tzinfo=new_york)  # == 14:30 UTC
    provider.get_bars("AAPL", Timeframe.parse("1Min"), local_open, local_open + timedelta(hours=1))
    request = stock.bar_requests[0]
    assert request.start == datetime(2025, 1, 2, 14, 30)
    assert request.to_request_fields()["start"].endswith("+00:00")  # sent to Alpaca as UTC


def test_unknown_symbol_returns_no_bars(provider, stock):
    stock.bars = {}
    assert provider.get_bars("ZZZZ", Timeframe.parse("1Day"), START, END) == []


@pytest.mark.parametrize(
    ("kwargs", "text"), [({"feed": "nasdaq"}, "feed"), ({"adjustment": "magic"}, "adjustment")]
)
def test_invalid_feed_or_adjustment_rejected_before_any_call(provider, stock, kwargs, text):
    with pytest.raises(InvalidProviderRequest, match=text):
        provider.get_bars("AAPL", Timeframe.parse("1Day"), START, END, **kwargs)
    assert stock.calls == 0


def test_option_bars_use_option_client_and_have_no_feed(provider, option, stock):
    option.bars = {"AAPL250620C00150000": [raw_bar(0)]}
    bars = provider.get_bars(
        "AAPL250620C00150000", Timeframe.parse("1Min"), START, END, asset_class=AssetClass.US_OPTION
    )
    assert len(bars) == 1 and stock.calls == 0
    request = option.bar_requests[0]
    assert isinstance(request, OptionBarsRequest) and not hasattr(request, "feed")
    with pytest.raises(InvalidProviderRequest, match="feed"):
        provider.get_bars(
            "X", Timeframe.parse("1Min"), START, END, feed="iex", asset_class=AssetClass.US_OPTION
        )


# ----------------------------------------------------------------------------- errors / retry
def test_rate_limit_is_retried_after_retry_after_header(provider, stock, sleeper):
    stock.errors = [api_error(429, "rate limit exceeded", {"Retry-After": "2"})]
    stock.bars = {"AAPL": [raw_bar(0)]}
    assert len(provider.get_bars("AAPL", Timeframe.parse("1Min"), START, END)) == 1
    assert stock.calls == 2
    # Exactly one 2s wait: the limiter cool-down and the retry back-off overlap, they don't add up.
    assert sleeper.sleeps == [2.0] and sleeper.t == 2.0


def test_rate_limit_without_header_backs_off_and_eventually_gives_up(provider, stock, sleeper):
    stock.errors = [api_error(429, "slow down")] * 10
    with pytest.raises(ProviderRateLimited):
        provider.get_bars("AAPL", Timeframe.parse("1Min"), START, END)
    assert stock.calls == 4  # default retry_attempts
    # Each of the 3 retries waits at least the 2s default cool-down, and not much more.
    assert 6.0 <= sleeper.t < 12.0


def test_subscription_error_is_a_permission_error_and_not_retried(provider, stock):
    stock.errors = [api_error(403, "subscription does not permit querying recent SIP data")]
    with pytest.raises(ProviderPermissionError, match="iex"):
        provider.get_bars("AAPL", Timeframe.parse("1Min"), START, END, feed="sip")
    assert stock.calls == 1


def test_bad_credentials_are_an_auth_error_not_retried(provider, stock):
    stock.errors = [api_error(401, "unauthorized")]
    with pytest.raises(ProviderAuthError):
        provider.get_bars("AAPL", Timeframe.parse("1Min"), START, END)
    stock.errors = [api_error(403, "forbidden.")]
    with pytest.raises(ProviderAuthError):
        provider.get_bars("AAPL", Timeframe.parse("1Min"), START, END)
    assert stock.calls == 2


def test_server_errors_and_network_failures_are_retried(provider, stock):
    stock.errors = [api_error(503, "unavailable"), requests.exceptions.ConnectionError("boom")]
    stock.bars = {"AAPL": [raw_bar(0)]}
    assert provider.get_bars("AAPL", Timeframe.parse("1Min"), START, END)
    assert stock.calls == 3


def test_bad_request_is_not_retried(provider, stock):
    stock.errors = [api_error(422, "invalid timeframe")]
    with pytest.raises(InvalidProviderRequest):
        provider.get_bars("AAPL", Timeframe.parse("1Min"), START, END)
    assert stock.calls == 1


def test_429_penalises_the_shared_rate_limiter(stock, option, trading):
    now = [0.0]
    limiter = RateLimiter(
        6000, burst=10, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s)
    )
    p = AlpacaProvider("K" * 10, "S" * 10, mode="paper", limiter=limiter, sleep=lambda _: None,
                       stock_client=stock, option_client=option, trading_client=trading)  # fmt: skip
    stock.errors = [api_error(429, "slow", {"Retry-After": "3"})]
    stock.bars = {"AAPL": [raw_bar(0)]}
    p.get_bars("AAPL", Timeframe.parse("1Min"), START, END)
    assert now[0] >= 3.0  # the next acquire waited out the cool-down


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (api_error(401, "x"), ProviderAuthError),
        (api_error(404, "x"), SymbolNotFound),
        (api_error(422, "x"), InvalidProviderRequest),
        (api_error(500, "x"), ProviderUnavailable),
        (requests.exceptions.Timeout(), ProviderUnavailable),
        (ValueError("bad param"), InvalidProviderRequest),
        (RuntimeError("???"), ProviderError),
    ],
)
def test_error_classification(exc, expected):
    assert type(classify_error(exc)) is expected


def test_retry_after_parsing_tolerates_garbage_header():
    err = classify_error(api_error(429, "x", {"Retry-After": "soon"}))
    assert isinstance(err, ProviderRateLimited) and err.retry_after is None


# ----------------------------------------------------------------------------- quotes / instruments
def test_latest_quote_mapped(provider, stock):
    quote = provider.get_latest_quote("SPY")
    assert (quote.bid_price, quote.ask_price, quote.feed) == (190.10, 190.20, "iex")
    assert quote.spread == pytest.approx(0.10) and quote.mid == pytest.approx(190.15)
    assert stock.quote_requests[0].feed == DataFeed.IEX


def test_missing_quote_is_symbol_not_found(provider):
    with pytest.raises(SymbolNotFound):
        provider.get_latest_quote("NOPE")


def test_equity_instrument_metadata(provider):
    inst = provider.get_instrument("AAPL")
    assert (inst.symbol, inst.asset_class, inst.exchange, inst.tradable, inst.lot_size) == (
        "AAPL", AssetClass.US_EQUITY, "NASDAQ", True, 1,
    )  # fmt: skip


def test_unknown_symbol_is_404(provider):
    with pytest.raises(SymbolNotFound):
        provider.get_instrument("NOPE")


def test_non_us_equity_asset_class_is_refused(provider, trading):
    from tests.fakes.alpaca_sdk import make_asset

    trading.assets.append(make_asset("BTC/USD", asset_class="crypto", exchange="CRYPTO"))
    with pytest.raises(InvalidProviderRequest, match="only US equities"):
        provider.get_instrument("BTC/USD")


def test_occ_symbol_resolves_to_option_contract(provider):
    inst = provider.get_instrument("AAPL250620C00150000")
    assert inst.asset_class == AssetClass.US_OPTION
    assert (inst.underlying_symbol, inst.option_type, inst.strike_price) == ("AAPL", "call", 150.0)
    assert inst.expiration_date == date(2025, 6, 20) and inst.contract_multiplier == 100
    assert inst.open_interest == 1234


def test_search_ranks_exact_then_prefix_then_name_and_caches_asset_list(provider, trading):
    results = provider.search_instruments("aapl")
    assert [i.symbol for i in results] == ["AAPL", "AAPLX"]
    assert [i.symbol for i in provider.search_instruments("microsoft")] == ["MSFT"]
    assert provider.search_instruments("   ") == []
    assert trading.asset_list_calls == 1  # the ~12k-row asset list is fetched once


def test_search_only_supports_equities(provider):
    with pytest.raises(UnsupportedCapability):
        provider.search_instruments("AAPL", asset_class=AssetClass.US_OPTION)


def test_market_clock(provider):
    clock = provider.get_market_clock()
    assert clock.is_open and clock.source == "alpaca" and clock.market == "US"
    assert clock.next_open.tzinfo is not None


def test_option_contract_listing_builds_request(provider, trading):
    out = provider.list_option_contracts(
        "AAPL", expiration_gte=date(2025, 6, 1), expiration_lte=date(2025, 7, 1), option_type="call",
        strike_gte=140, strike_lte=160, limit=50,
    )  # fmt: skip
    request = trading.option_requests[0]
    assert request.underlying_symbols == ["AAPL"]
    assert request.type.value == "call"
    assert (request.strike_price_gte, request.strike_price_lte, request.limit) == ("140", "160", 50)
    assert request.expiration_date_gte == date(2025, 6, 1)
    assert len(out) == 1 and out[0].asset_class == AssetClass.US_OPTION


# ----------------------------------------------------------------------------- verify
def test_verify_all_ok(provider):
    info = provider.verify_credentials()
    assert info.account_ok and info.data_ok and info.mode == "paper"
    assert info.account_status == "ACTIVE" or "active" in (info.account_status or "").lower()
    assert info.messages == []
    assert not hasattr(info, "buying_power") and "equity" not in info.model_dump()  # no balances leaked


def test_verify_reports_each_half_independently(provider, trading, stock):
    trading.errors = [api_error(401, "unauthorized")]
    stock.errors = [api_error(403, "subscription does not permit querying recent SIP data")]
    info = provider.verify_credentials()
    assert not info.account_ok and not info.data_ok
    text = " ".join(info.messages)
    assert "Trading API" in text and "not permitted" in text
    assert "PAPER keys" in text  # actionable hint: paper vs live mix-up


def test_verify_data_failure_only(provider, stock):
    stock.errors = [api_error(403, "subscription does not permit querying recent SIP data")]
    info = provider.verify_credentials()
    assert info.account_ok and not info.data_ok


# ----------------------------------------------------------------------------- paper vs live
@pytest.mark.parametrize(("mode", "paper_flag"), [("paper", True), ("live", False)])
def test_trading_client_gets_explicit_paper_flag(monkeypatch, mode, paper_flag):
    captured: dict = {}

    class Capture:
        def __init__(self, api_key, secret_key, *, paper):
            captured.update(api_key=api_key, paper=paper)

    monkeypatch.setattr("alpaca.trading.client.TradingClient", Capture)
    p = AlpacaProvider("KEY123456789", "SECRET123456789", mode=mode)
    p._trading_client()
    assert captured["paper"] is paper_flag


def test_invalid_mode_rejected():
    with pytest.raises(ValueError):
        AlpacaProvider("k", "s", mode="sandbox")  # type: ignore[arg-type]


def test_timeframe_mapping_covers_every_unit():
    cases = {
        "1Min": (1, TimeFrameUnit.Minute),
        "2Hour": (2, TimeFrameUnit.Hour),
        "1Day": (1, TimeFrameUnit.Day),
        "1Week": (1, TimeFrameUnit.Week),
        "3Month": (3, TimeFrameUnit.Month),
    }
    for text, (amount, unit) in cases.items():
        tf = to_alpaca_timeframe(Timeframe.parse(text))
        assert isinstance(tf, TimeFrame) and (tf.amount, tf.unit) == (amount, unit)
