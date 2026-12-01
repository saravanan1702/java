"""Fake alpaca-py clients for provider tests.

They return *real* alpaca-py model objects (BarSet, Quote, Asset, ...), built from the same
raw dictionaries the HTTP API returns, so the field mapping is exercised against the SDK's
actual types. No network is touched.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from alpaca.common.exceptions import APIError
from alpaca.data.models import BarSet
from alpaca.data.models.quotes import Quote as AlpacaQuote
from alpaca.trading.models import Asset, Clock, OptionContractsResponse, TradeAccount


def api_error(status: int, message: str, headers: dict[str, str] | None = None) -> APIError:
    http_error = SimpleNamespace(
        response=SimpleNamespace(status_code=status, headers=headers or {}), request=None
    )
    return APIError(json.dumps({"code": status * 10000, "message": message}), http_error)


def raw_bar(minute: int = 0, *, o=100.0, h=101.0, low=99.0, c=100.5, v=1000, day: str = "2025-01-02") -> dict:
    return {
        "t": f"{day}T14:{30 + minute:02d}:00Z",
        "o": o, "h": h, "l": low, "c": c, "v": v, "n": 10, "vw": 100.2,
    }  # fmt: skip


def raw_quote(bid=190.10, ask=190.20) -> dict:
    return {"t": "2025-01-02T14:30:00.123456Z", "bp": bid, "bs": 2, "ap": ask, "as": 3, "bx": "V", "ax": "V"}


def make_asset(
    symbol="AAPL", *, asset_class="us_equity", exchange="NASDAQ", name="Apple Inc.", tradable=True
) -> Asset:
    return Asset(
        **{
            "id": str(uuid4()), "class": asset_class, "exchange": exchange, "symbol": symbol, "name": name,
            "status": "active", "tradable": tradable, "marginable": True, "shortable": True,
            "fractionable": True, "easy_to_borrow": True,
        }
    )  # fmt: skip


def make_clock(is_open=True) -> Clock:
    return Clock(
        timestamp=datetime(2025, 1, 2, 10, 0, tzinfo=UTC),
        is_open=is_open,
        next_open=datetime(2025, 1, 3, 14, 30, tzinfo=UTC),
        next_close=datetime(2025, 1, 2, 21, 0, tzinfo=UTC),
    )


def make_account(**over: Any) -> TradeAccount:
    base = {
        "id": str(uuid4()), "account_number": "PA123", "status": "ACTIVE", "currency": "USD",
        "portfolio_value": "100000", "trading_blocked": False, "account_blocked": False,
    }  # fmt: skip
    base.update(over)
    return TradeAccount(**base)


def make_option_contracts(*symbols: str) -> OptionContractsResponse:
    return OptionContractsResponse(
        option_contracts=[
            {
                "id": str(uuid4()), "symbol": s, "name": f"{s} contract", "status": "active",
                "tradable": True,
                "expiration_date": "2025-06-20", "root_symbol": "AAPL", "underlying_symbol": "AAPL",
                "underlying_asset_id": str(uuid4()), "type": "call", "style": "american",
                "strike_price": "150", "size": "100", "open_interest": "1234",
            }
            for s in symbols
        ]
    )  # fmt: skip


class _Scripted:
    """Mixin: raise queued errors before answering, and count calls."""

    def __init__(self) -> None:
        self.errors: list[Exception] = []
        self.calls = 0

    def _enter(self) -> None:
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)


class FakeStockClient(_Scripted):
    def __init__(self) -> None:
        super().__init__()
        self.bar_requests: list[Any] = []
        self.quote_requests: list[Any] = []
        self.bars: dict[str, list[dict]] = {}
        self.quotes: dict[str, dict] = {"SPY": raw_quote()}

    def get_stock_bars(self, request: Any) -> BarSet:
        self._enter()
        self.bar_requests.append(request)
        return BarSet(self.bars)

    def get_stock_latest_quote(self, request: Any) -> dict[str, AlpacaQuote]:
        self._enter()
        self.quote_requests.append(request)
        symbols = (
            [request.symbol_or_symbols]
            if isinstance(request.symbol_or_symbols, str)
            else request.symbol_or_symbols
        )
        return {s: AlpacaQuote(s, self.quotes[s]) for s in symbols if s in self.quotes}


class FakeOptionClient(_Scripted):
    def __init__(self) -> None:
        super().__init__()
        self.bar_requests: list[Any] = []
        self.bars: dict[str, list[dict]] = {}

    def get_option_bars(self, request: Any) -> BarSet:
        self._enter()
        self.bar_requests.append(request)
        return BarSet(self.bars)

    def get_option_latest_quote(self, request: Any) -> dict[str, AlpacaQuote]:
        self._enter()
        symbols = (
            [request.symbol_or_symbols]
            if isinstance(request.symbol_or_symbols, str)
            else request.symbol_or_symbols
        )
        return {s: AlpacaQuote(s, raw_quote(1.0, 1.1)) for s in symbols}


class FakeTradingClient(_Scripted):
    def __init__(self) -> None:
        super().__init__()
        self.assets: list[Asset] = [
            make_asset("AAPL"),
            make_asset("AAPLX", name="Aapl Fund"),
            make_asset("MSFT", name="Microsoft Corp"),
        ]
        self.asset_list_calls = 0
        self.clock = make_clock()
        self.account = make_account()
        self.option_requests: list[Any] = []
        self.contracts = make_option_contracts("AAPL250620C00150000")

    def get_asset(self, symbol: str) -> Asset:
        self._enter()
        for a in self.assets:
            if a.symbol == symbol:
                return a
        raise api_error(404, "asset not found")

    def get_all_assets(self, request: Any = None) -> list[Asset]:
        self._enter()
        self.asset_list_calls += 1
        return self.assets

    def get_clock(self) -> Clock:
        self._enter()
        return self.clock

    def get_account(self) -> TradeAccount:
        self._enter()
        return self.account

    def get_option_contracts(self, request: Any) -> OptionContractsResponse:
        self._enter()
        self.option_requests.append(request)
        return self.contracts

    def get_option_contract(self, symbol: str) -> Any:
        self._enter()
        return self.contracts.option_contracts[0]
