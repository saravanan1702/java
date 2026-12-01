"""Market data endpoints. Every response is real provider data - there is no mock mode."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query

from app.api.deps import (
    CurrentUser,
    get_credentials,
    get_market,
    get_providers,
    get_stream_service,
)
from app.marketdata.errors import InvalidProviderRequest, UnsupportedCapability
from app.marketdata.markets import MarketSupport, market_catalog
from app.marketdata.service import MarketDataService, MarketSessionResponse
from app.marketdata.types import (
    AssetClass,
    BarSeries,
    Instrument,
    InvalidTimeframe,
    Quote,
    Timeframe,
)
from app.services.credentials import CredentialService
from app.services.providers import DEFAULT_PROVIDER, ProviderManager
from app.services.stream_service import StreamService

router = APIRouter(prefix="/api/market", tags=["market"])

_SYMBOL_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9.\-]{0,39}$"
SymbolPath = Annotated[str, Path(pattern=_SYMBOL_PATTERN)]
SymbolQuery = Annotated[str, Query(pattern=_SYMBOL_PATTERN)]


def _timeframe(text: str) -> Timeframe:
    try:
        return Timeframe.parse(text)
    except (InvalidTimeframe, ValueError) as exc:
        raise InvalidProviderRequest(str(exc)) from exc


@router.get("/providers")
def providers_overview(
    user: CurrentUser,
    providers: ProviderManager = Depends(get_providers),
    credentials: CredentialService = Depends(get_credentials),
) -> dict[str, Any]:
    """Capabilities of each registered provider, which credential modes are stored, and
    the market-support catalogue (including what is NOT supported)."""
    stored = credentials.list(user.id)
    settings_mode = providers.settings.market_data_credential_mode
    items = []
    for reg in providers.registry.all():
        modes = [c for c in stored if c.provider == reg.key]
        items.append(
            {
                "key": reg.key,
                "capabilities": reg.capabilities.model_dump(mode="json"),
                "active_mode": settings_mode,
                "configured_modes": [c.mode for c in modes],
                "active_configured": any(c.mode == settings_mode for c in modes),
                "verification": {
                    c.mode: {
                        "status": c.last_verify_status,
                        "at": c.last_verified_at,
                        "message": c.last_verify_message,
                    }
                    for c in modes
                },
            }
        )
    return {
        "providers": items,
        "markets": [m.model_dump(mode="json") for m in market_catalog(providers.registry)],
    }


@router.get("/markets", response_model=list[MarketSupport])
def markets(user: CurrentUser, providers: ProviderManager = Depends(get_providers)) -> list[MarketSupport]:
    return market_catalog(providers.registry)


@router.get("/session", response_model=MarketSessionResponse)
def market_session(
    user: CurrentUser, market: MarketDataService = Depends(get_market)
) -> MarketSessionResponse:
    return market.market_session(user.id)


@router.get("/bars", response_model=BarSeries)
def bars(
    user: CurrentUser,
    symbol: SymbolQuery,
    timeframe: str = "1Day",
    start: datetime | None = None,
    end: datetime | None = None,
    limit: Annotated[int | None, Query(ge=1, le=50_000)] = None,
    feed: Annotated[str | None, Query(pattern=r"^(iex|sip|delayed_sip)$")] = None,
    adjustment: Annotated[str | None, Query(pattern=r"^(raw|split|dividend|all)$")] = None,
    asset_class: AssetClass = AssetClass.US_EQUITY,
    origin: Literal["provider", "stored"] = "provider",
    persist: bool = True,
    market: MarketDataService = Depends(get_market),
) -> BarSeries:
    """Historical OHLCV. `origin=stored` reads only candles already saved in the local
    database (works offline); `origin=provider` fetches fresh data and validates it."""
    return market.get_bars(
        user.id,
        symbol,
        _timeframe(timeframe),
        start=start,
        end=end,
        limit=limit,
        feed=feed,
        adjustment=adjustment,
        asset_class=asset_class,
        origin=origin,
        persist=persist,
    )


@router.get("/quote/{symbol}", response_model=Quote)
def quote(
    user: CurrentUser,
    symbol: SymbolPath,
    feed: Annotated[str | None, Query(pattern=r"^(iex|sip|delayed_sip)$")] = None,
    asset_class: AssetClass = AssetClass.US_EQUITY,
    market: MarketDataService = Depends(get_market),
) -> Quote:
    return market.get_quote(user.id, symbol, feed=feed, asset_class=asset_class)


@router.get("/instruments/search", response_model=list[Instrument])
def search_instruments(
    user: CurrentUser,
    q: Annotated[str, Query(min_length=1, max_length=40)],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    market: MarketDataService = Depends(get_market),
) -> list[Instrument]:
    return market.search_instruments(user.id, q, limit=limit)


@router.get("/instruments/{symbol}", response_model=Instrument)
def instrument(
    user: CurrentUser, symbol: SymbolPath, market: MarketDataService = Depends(get_market)
) -> Instrument:
    return market.get_instrument(user.id, symbol)


@router.get("/options/contracts", response_model=list[Instrument])
def option_contracts(
    user: CurrentUser,
    underlying: Annotated[str, Query(pattern=r"^[A-Za-z]{1,6}$")],
    expiration_gte: date | None = None,
    expiration_lte: date | None = None,
    option_type: Literal["call", "put"] | None = None,
    strike_gte: Annotated[float | None, Query(gt=0)] = None,
    strike_lte: Annotated[float | None, Query(gt=0)] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    providers: ProviderManager = Depends(get_providers),
) -> list[Instrument]:
    """US-listed option contracts (metadata). Availability of option *prices* depends on
    your Alpaca data plan."""
    provider = providers.provider_for(user.id, DEFAULT_PROVIDER)
    if not provider.capabilities.supports_option_contracts:
        raise UnsupportedCapability("Active provider does not list option contracts")
    return provider.list_option_contracts(
        underlying.upper(),
        expiration_gte=expiration_gte,
        expiration_lte=expiration_lte,
        option_type=option_type,
        strike_gte=strike_gte,
        strike_lte=strike_lte,
        limit=limit,
    )


@router.get("/stream/status")
def stream_status(user: CurrentUser, streams: StreamService = Depends(get_stream_service)) -> dict[str, Any]:
    return streams.status()
