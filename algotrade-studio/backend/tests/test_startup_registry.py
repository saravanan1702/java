"""First-run behaviour, provider registry and real-SDK client construction (no network)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect

from app.main import create_app
from app.marketdata.alpaca.provider import ALPACA_CAPABILITIES, AlpacaProvider, create_alpaca_provider
from app.marketdata.errors import InvalidProviderRequest, UnsupportedCapability
from app.marketdata.registry import ProviderRegistration, ProviderRegistry, build_default_registry
from app.marketdata.types import AssetClass
from tests.conftest import STRONG_PASSWORD, make_settings
from tests.fakes.provider import FakeWorld, make_registry


def test_first_run_applies_migrations_automatically(tmp_path):
    """A brand-new install: empty database file -> app starts -> schema is created by Alembic."""
    settings = make_settings(tmp_path, auto_migrate=True)
    app = create_app(settings, registry=make_registry(FakeWorld()))
    with TestClient(app) as client:
        tables = set(inspect(app.state.db.engine).get_table_names())
        assert {"users", "api_credentials", "market_candles", "audit_logs", "alembic_version"} <= tables
        assert client.get("/api/auth/status").json()["setup_required"] is True
        token = client.post(
            "/api/auth/register", json={"username": "trader", "password": STRONG_PASSWORD}
        ).json()["access_token"]
        status = client.get("/api/system/status", headers={"Authorization": f"Bearer {token}"}).json()
        assert status["database"]["schema_revision"] == "0001"  # migration history is tracked


def test_restarting_on_an_existing_database_is_safe(tmp_path):
    settings = make_settings(tmp_path, auto_migrate=True)
    for _ in range(2):  # second start must not fail or wipe data
        app = create_app(settings, registry=make_registry(FakeWorld()))
        with TestClient(app) as client:
            if client.get("/api/auth/status").json()["setup_required"]:
                client.post("/api/auth/register", json={"username": "trader", "password": STRONG_PASSWORD})
    app = create_app(settings, registry=make_registry(FakeWorld()))
    with TestClient(app) as client:
        assert client.get("/api/auth/status").json()["setup_required"] is False  # the user survived restarts


def test_registry_rejects_duplicates_and_unknown_keys():
    registry = build_default_registry()
    assert registry.keys() == ["alpaca"]
    with pytest.raises(ValueError, match="already registered"):
        registry.register(registry.get("alpaca"))
    with pytest.raises(InvalidProviderRequest, match="Unknown provider 'polygon'"):
        registry.get("polygon")


def test_a_second_provider_can_be_added_without_touching_existing_code():
    """The extension point for e.g. an NSE-compatible provider."""
    registry = build_default_registry()
    nse_caps = ALPACA_CAPABILITIES.model_copy(update={"key": "nse_demo", "markets": ["IN-NSE"]})
    registry.register(ProviderRegistration(key="nse_demo", capabilities=nse_caps, factory=lambda *a: None))  # type: ignore[arg-type,return-value]
    from app.marketdata.markets import market_catalog

    catalog = {m.code: m for m in market_catalog(registry)}
    assert registry.keys() == ["alpaca", "nse_demo"]
    assert catalog["US"].providers == ["alpaca"]  # providers are matched to markets by declared capability


def test_empty_registry_reports_markets_as_unserved():
    from app.marketdata.markets import market_catalog

    assert all(m.status == "requires_external_provider" for m in market_catalog(ProviderRegistry()))


def test_real_sdk_clients_are_constructed_with_the_right_credentials_and_endpoints():
    """No network: SDK clients only store configuration at construction time."""
    provider = AlpacaProvider("PKTESTKEY0123456789", "secret-0123456789", mode="paper")
    stock, option, trading = provider._stock_client(), provider._option_client(), provider._trading_client()
    assert stock is provider._stock_client() and trading is provider._trading_client()  # created once, reused
    url = lambda client: str(getattr(client._base_url, "value", client._base_url))  # noqa: E731
    assert url(stock) == url(option) == "https://data.alpaca.markets"
    assert url(trading) == "https://paper-api.alpaca.markets"  # paper mode must hit the PAPER endpoint

    live = AlpacaProvider("AKTESTKEY0123456789", "secret-0123456789", mode="live")
    assert url(live._trading_client()) == "https://api.alpaca.markets"  # and live mode the live one


def test_factory_applies_settings(settings):
    provider = create_alpaca_provider("k" * 12, "s" * 12, "paper", settings)
    assert provider.mode == "paper" and provider.default_feed == settings.alpaca_default_feed
    assert provider._limiter.per_minute == settings.alpaca_requests_per_minute


def test_default_stream_url_uses_the_documented_iex_endpoint():
    provider = AlpacaProvider("k" * 12, "s" * 12, mode="paper", default_feed="iex")
    stream = provider.create_stream(lambda e: None, max_symbols=5)  # type: ignore[arg-type]
    assert stream._stream._endpoint == "wss://stream.data.alpaca.markets/v2/iex"
    sip = AlpacaProvider("k" * 12, "s" * 12, mode="paper", default_feed="sip").create_stream(
        lambda e: None,  # type: ignore[arg-type]
        max_symbols=5,
    )
    assert sip._stream._endpoint.endswith("/v2/sip")


def test_base_provider_defaults_to_unsupported(settings):
    from app.marketdata.base import MarketDataProvider

    class Minimal(MarketDataProvider):
        key = "minimal"
        capabilities = ALPACA_CAPABILITIES

        def get_bars(self, *a, **k):
            return []

        def get_latest_quote(self, *a, **k):
            raise NotImplementedError

        def get_instrument(self, *a, **k):
            raise NotImplementedError

        def verify_credentials(self):
            raise NotImplementedError

    p = Minimal()
    for call in (
        lambda: p.search_instruments("A"),
        p.get_market_clock,
        lambda: p.list_option_contracts("AAPL"),
        lambda: p.create_stream(lambda e: None, max_symbols=1),  # type: ignore[arg-type]
    ):
        with pytest.raises(UnsupportedCapability):
            call()
    assert AssetClass.US_OPTION in ALPACA_CAPABILITIES.asset_classes
