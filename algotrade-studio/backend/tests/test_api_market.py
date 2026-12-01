from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.db import models
from app.marketdata.types import Bar
from tests.fakes.provider import T0, make_bars

BARS = "/api/market/bars"


@pytest.fixture
def ready(client, auth_headers):
    """Authenticated client with paper credentials saved (so the fake provider is 'configured')."""
    resp = client.put(
        "/api/credentials/alpaca/paper", headers=auth_headers,
        json={"api_key": "PKABCDEFGHIJKLMNOP12", "api_secret": "secret-0123456789abcdef"},
    )  # fmt: skip
    assert resp.status_code == 200
    return client, auth_headers


# ----------------------------------------------------------------------------- no fake data, ever
def test_without_credentials_every_data_route_says_not_configured_and_returns_no_data(client, auth_headers):
    for path in (
        f"{BARS}?symbol=AAPL", "/api/market/quote/AAPL", "/api/market/instruments/AAPL",
        "/api/market/instruments/search?q=AA", "/api/market/options/contracts?underlying=AAPL",
    ):  # fmt: skip
        resp = client.get(path, headers=auth_headers)
        assert resp.status_code == 503, path
        assert resp.json()["error"]["code"] == "provider_not_configured"
        assert "bars" not in resp.json() and "bid_price" not in resp.json()


def test_stored_bars_without_any_data_are_empty_not_invented(client, auth_headers):
    body = client.get(f"{BARS}?symbol=AAPL&origin=stored", headers=auth_headers).json()
    assert body["bars"] == [] and body["validation"]["received"] == 0


# ----------------------------------------------------------------------------- catalogue
def test_providers_overview_states_capabilities_and_limits(ready):
    client, h = ready
    data = client.get("/api/market/providers", headers=h).json()
    (alpaca,) = data["providers"]
    assert alpaca["active_mode"] == "paper" and alpaca["configured_modes"] == ["paper"]
    assert alpaca["active_configured"] is True
    caps = alpaca["capabilities"]
    assert caps["markets"] == ["US"] and "nse" in " ".join(caps["unsupported"]).lower()
    markets = {m["code"]: m for m in data["markets"]}
    assert markets["US"]["status"] == "supported"
    assert (
        markets["IN-NSE"]["status"] == "requires_external_provider" and markets["IN-NSE"]["providers"] == []
    )
    assert "NSE-compatible data provider" in markets["IN-NSE"]["message"]


def test_markets_endpoint_never_claims_nifty_support(client, auth_headers):
    markets = {m["code"]: m for m in client.get("/api/market/markets", headers=auth_headers).json()}
    assert markets["IN-NSE"]["status"] != "supported"


def test_market_session_combines_local_calendar_and_broker_clock(ready):
    client, h = ready
    body = client.get("/api/market/session", headers=h).json()
    assert body["local"]["approximate"] is True and body["local"]["source"] == "local_nyse_calendar"
    assert body["broker_clock"]["source"] == "alpaca" and body["broker_clock_error"] is None


def test_market_session_works_without_credentials_and_says_why(client, auth_headers):
    body = client.get("/api/market/session", headers=auth_headers).json()
    assert body["local"]["market"] == "US" and body["broker_clock"] is None
    assert "provider_not_configured" in body["broker_clock_error"]


# ----------------------------------------------------------------------------- bars
def test_bars_are_validated_persisted_and_carry_provenance(ready, app, world):
    client, h = ready
    resp = client.get(
        f"{BARS}?symbol=aapl&timeframe=1Min&start=2025-01-02T14:30:00Z&end=2025-01-02T15:00:00Z", headers=h
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert (body["symbol"], body["provider"], body["feed"], body["adjustment"], body["timeframe"]) == (
        "AAPL", "alpaca", "iex", "raw", "1Min",
    )  # fmt: skip
    assert body["is_sample"] is False and len(body["bars"]) == 5 and body["persisted"] == 5
    assert (
        body["validation"]["ok"] is True if "ok" in body["validation"] else body["validation"]["dropped"] == 0
    )
    with app.state.db.session_scope() as s:
        assert s.scalar(select(func.count()).select_from(models.MarketCandle)) == 5
        candle = s.scalar(select(models.MarketCandle))
        assert (candle.source, candle.feed, candle.adjustment, candle.is_sample) == (
            "alpaca",
            "iex",
            "raw",
            False,
        )
        assert s.scalar(select(models.Instrument)).symbol == "AAPL"


def test_second_identical_request_is_served_from_cache(ready, world):
    client, h = ready
    url = f"{BARS}?symbol=AAPL&timeframe=1Min"
    first = client.get(url, headers=h).json()
    second = client.get(url, headers=h).json()
    assert first["cached"] is False and second["cached"] is True
    assert world.calls["get_bars"] == 1
    other = client.get(f"{BARS}?symbol=AAPL&timeframe=5Min", headers=h).json()  # different params: fresh call
    assert other["cached"] is False and world.calls["get_bars"] == 2


def test_persisting_twice_is_idempotent(ready, app, world):
    client, h = ready
    client.get(f"{BARS}?symbol=AAPL&timeframe=1Min&limit=100", headers=h)
    # A different `limit` changes the cache key, so the second request really hits the provider.
    client.get(f"{BARS}?symbol=AAPL&timeframe=1Min&limit=101", headers=h)
    with app.state.db.session_scope() as s:
        assert (
            s.scalar(select(func.count()).select_from(models.MarketCandle)) == 5
        )  # upserted, not duplicated


def test_stored_origin_reads_local_database_without_calling_the_provider(ready, world):
    client, h = ready
    client.get(f"{BARS}?symbol=AAPL&timeframe=1Min", headers=h)
    calls = world.calls["get_bars"]
    stored = client.get(f"{BARS}?symbol=AAPL&timeframe=1Min&origin=stored", headers=h).json()
    assert len(stored["bars"]) == 5 and world.calls["get_bars"] == calls
    assert stored["bars"][0]["ts"].startswith("2025-01-02T14:30:00")
    wrong_feed = client.get(f"{BARS}?symbol=AAPL&timeframe=1Min&origin=stored&feed=sip", headers=h).json()
    assert wrong_feed["bars"] == []  # IEX and SIP data are never mixed


def test_persist_false_skips_the_database(ready, app):
    client, h = ready
    body = client.get(f"{BARS}?symbol=AAPL&persist=false", headers=h).json()
    assert body["persisted"] == 0
    with app.state.db.session_scope() as s:
        assert s.scalar(select(func.count()).select_from(models.MarketCandle)) == 0


def test_bad_provider_data_is_dropped_and_reported(ready, world):
    client, h = ready
    good = make_bars(3)
    broken = Bar(ts=T0 + timedelta(minutes=10), open=100, high=90, low=95, close=100, volume=1)  # high < low
    world.bars = [*good, broken]
    body = client.get(f"{BARS}?symbol=AAPL&timeframe=1Min", headers=h).json()
    assert len(body["bars"]) == 3
    assert body["validation"]["dropped"] == 1
    assert any(i["code"] == "high_below_low" for i in body["validation"]["issues"])


def test_all_bars_invalid_is_an_error_not_silent_empty_data(ready, world):
    client, h = ready
    world.bars = [Bar(ts=T0, open=1, high=0.5, low=0.4, close=1, volume=1)]
    resp = client.get(f"{BARS}?symbol=AAPL", headers=h)
    assert resp.status_code == 502 and resp.json()["error"]["code"] == "data_validation_failed"


def test_provider_with_no_bars_returns_an_empty_series(ready, world):
    client, h = ready
    world.bars = []
    body = client.get(f"{BARS}?symbol=AAPL", headers=h).json()
    assert body["bars"] == [] and body["validation"]["received"] == 0


@pytest.mark.parametrize(
    ("query", "code"),
    [
        ("symbol=AAPL&timeframe=7Parsecs", "invalid_request"),
        ("symbol=AAPL&timeframe=61Min", "invalid_request"),
        ("symbol=AAPL&start=2025-01-02T10:00:00", "invalid_request"),  # naive datetime
        ("symbol=AAPL&start=2025-01-03T10:00:00Z&end=2025-01-02T10:00:00Z", "invalid_request"),
        ("symbol=AAPL&limit=0", "validation_error"),
        ("symbol=AAPL&limit=999999", "validation_error"),
        ("symbol=AAPL&feed=nasdaq", "validation_error"),
        ("symbol=AAPL&adjustment=magic", "validation_error"),
        ("symbol=AAPL%3BDROP", "validation_error"),
        ("symbol=", "validation_error"),
        ("timeframe=1Min", "validation_error"),  # symbol is required
    ],
)  # fmt: skip
def test_bars_input_validation(ready, query, code):
    client, h = ready
    resp = client.get(f"{BARS}?{query}", headers=h)
    assert resp.status_code in (400, 422), resp.text
    assert resp.json()["error"]["code"] == code


def test_provider_auth_failure_is_surfaced_with_stable_code(ready, world):
    client, h = ready
    world.bad_credentials = True
    resp = client.get(f"{BARS}?symbol=AAPL", headers=h)
    assert resp.status_code == 502 and resp.json()["error"]["code"] == "provider_auth_failed"


# ----------------------------------------------------------------------------- quotes / instruments / options
def test_quote_and_instrument_endpoints(ready):
    client, h = ready
    quote = client.get("/api/market/quote/MSFT", headers=h).json()
    assert (quote["symbol"], quote["bid_price"], quote["ask_price"], quote["provider"]) == (
        "MSFT",
        10.0,
        10.1,
        "alpaca",
    )
    inst = client.get("/api/market/instruments/msft", headers=h).json()
    assert inst["symbol"] == "MSFT" and inst["asset_class"] == "us_equity" and inst["lot_size"] == 1
    assert [i["symbol"] for i in client.get("/api/market/instruments/search?q=aapl", headers=h).json()] == [
        "AAPL"
    ]


def test_unknown_symbols_are_404(ready):
    client, h = ready
    for path in ("/api/market/quote/NOPE", "/api/market/instruments/NOPE"):
        resp = client.get(path, headers=h)
        assert resp.status_code == 404 and resp.json()["error"]["code"] == "symbol_not_found"


def test_instrument_metadata_is_persisted(ready, app):
    client, h = ready
    client.get("/api/market/instruments/AAPL", headers=h)
    with app.state.db.session_scope() as s:
        inst = s.scalar(select(models.Instrument))
        assert (inst.symbol, inst.exchange, inst.provider) == ("AAPL", "NASDAQ", "alpaca")


def test_option_contracts_endpoint(ready, world):
    client, h = ready
    body = client.get(
        "/api/market/options/contracts?underlying=aapl&option_type=call&strike_gte=100", headers=h
    ).json()
    assert body[0]["asset_class"] == "us_option" and body[0]["underlying_symbol"] == "AAPL"
    world.unsupported_options = True
    resp = client.get("/api/market/options/contracts?underlying=AAPL", headers=h)
    assert resp.status_code == 501 and resp.json()["error"]["code"] == "unsupported_capability"


@pytest.mark.parametrize("path", ["/api/market/quote/A$B", "/api/market/options/contracts?underlying=TOOLONGSYM",
                                  "/api/market/options/contracts?underlying=AAPL&strike_gte=-1"])  # fmt: skip
def test_path_and_query_validation(ready, path):
    client, h = ready
    assert client.get(path, headers=h).status_code == 422


def test_system_status_reports_real_state(ready):
    client, h = ready
    s = client.get("/api/system/status", headers=h).json()
    assert (
        s["database"]["ok"]
        and s["database"]["backend"] == "sqlite"
        and s["cache"] == {"backend": "memory", "ok": True}
    )
    assert s["providers"] == [
        {"key": "alpaca", "display_name": "Alpaca", "configured": True, "mode": "paper", "markets": ["US"]}
    ]
    assert s["safety"]["live_trading_enabled"] is False and "Phase 1" in s["safety"]["order_execution"]
    assert s["stream"]["state"] == "stopped"


def test_hitting_the_bar_limit_is_flagged_as_truncated(ready, world):
    """Providers apply `limit` to the earliest bars; the UI must be told the range was cut off."""
    client, h = ready
    world.bars = make_bars(5)
    capped = client.get(f"{BARS}?symbol=AAPL&timeframe=1Min&limit=5", headers=h).json()
    assert capped["truncated"] is True and len(capped["bars"]) == 5
    roomy = client.get(f"{BARS}?symbol=AAPL&timeframe=1Min&limit=50", headers=h).json()
    assert roomy["truncated"] is False
