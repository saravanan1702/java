"""Which markets the platform can serve, and with what.

This is the single source of truth the API/UI uses so that no market is ever implied to
be supported when it is not. In particular: Alpaca is a US-market provider. It does not
offer NSE data or NSE execution, so NIFTY instruments are reported as unsupported until
an NSE-compatible data provider and broker are integrated. Nothing is simulated in
their place.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from app.marketdata.registry import ProviderRegistry


class MarketSupport(BaseModel):
    code: str
    name: str
    instruments: list[str]
    status: Literal["supported", "requires_external_provider"]
    providers: list[str]
    message: str


def market_catalog(registry: ProviderRegistry) -> list[MarketSupport]:
    us_providers = [r.key for r in registry.all() if "US" in r.capabilities.markets]
    return [
        MarketSupport(
            code="US",
            name="United States (NYSE / Nasdaq / OPRA options)",
            instruments=["US equities & ETFs", "US-listed options (data plan dependent)"],
            status="supported" if us_providers else "requires_external_provider",
            providers=us_providers,
            message=(
                "Historical data, quotes, streaming and paper trading via Alpaca. Real-time "
                "SIP equities and OPRA options require the matching paid Alpaca data plan; "
                "the free plan provides the IEX feed and indicative option data."
            ),
        ),
        MarketSupport(
            code="IN-NSE",
            name="India - NSE (NIFTY / BANKNIFTY index, futures and options)",
            instruments=["NIFTY 50 index", "NSE futures", "NIFTY / BANKNIFTY option chain"],
            status="requires_external_provider",
            providers=[],
            message=(
                "Not supported. Alpaca does not provide NSE market data and cannot execute NSE "
                "orders. Trading NIFTY options needs an NSE-compatible data provider (index, "
                "futures and historical option-contract prices) AND an NSE-registered broker "
                "with an API. The provider interface is built so one can be added; until then "
                "the platform will not show or simulate NIFTY data."
            ),
        ),
    ]
