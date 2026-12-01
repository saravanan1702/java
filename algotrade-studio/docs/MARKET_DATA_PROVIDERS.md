# Market data providers

The platform never assumes what a provider offers. Each provider declares a
`ProviderCapabilities` object (`backend/app/marketdata/base.py`); anything it does not implement
raises `UnsupportedCapability`; and the UI/API (`GET /api/market/providers`, `/api/market/markets`)
report exactly what is and is not supported. **There is no mock or demo mode**: with no real
credentials the API answers `provider_not_configured` and no market data is shown.

## Alpaca — what was verified, and how

Alpaca is a **US-market** provider. It does not offer NSE data, NIFTY index data, NSE futures or
NSE options, and it cannot execute NSE orders.

| Fact | Status | Source |
|---|---|---|
| Stock bars/quotes accept `feed` (`iex`, `sip`, `delayed_sip`) and `adjustment` | **Verified** | alpaca-py 0.45 source (`StockBarsRequest`, `StockLatestQuoteRequest`, `DataFeed`) |
| `OptionBarsRequest` has **no** `feed` parameter | **Verified** | alpaca-py source. Option bars on the free plan may return a permission error for very recent data; surfaced as `provider_permission_denied` |
| Request times: tz-aware inputs are converted to UTC | **Verified** (test) | alpaca-py source + `test_non_utc_inputs_are_converted_to_the_same_utc_instant` |
| `TradingClient(paper=True/False)` selects `paper-api` vs `api` host | **Verified** (test) | `test_real_sdk_clients_are_constructed_with_the_right_credentials_and_endpoints` |
| Asset exchanges are `AMEX, ARCA, ASCX, BATS, NYSE, NASDAQ, NYSEARCA, TXSE, FTXU, CBSE, GNSS, ERSX, OTC, CRYPTO` — no NSE | **Verified** | alpaca-py `AssetExchange` enum |
| WebSocket client reconnects with 1s→30s backoff, retries forever on auth failure except "insufficient subscription" | **Verified** | alpaca-py `DataStream._drive_run`; our wrapper stops on fatal auth errors |
| Free plan = IEX feed; SIP needs a paid plan | *Not verified against primary docs* | Search-result summaries of docs.alpaca.markets |
| Free plan blocks the latest ~15 minutes of historical data | *Not verified against primary docs* | same |
| 200 historical calls/min on free plan; 10,000/min paid | *Not verified against primary docs* | same (the sources disagreed on plan names/prices) |
| ~30 symbol WebSocket limit on free plan; how channels are counted | *Not verified* | same. Default cap is a conservative 15 (`ALGO_MAX_STREAM_SYMBOLS`) |
| WebSocket error strings treated as fatal: `auth failed`, `not authenticated`, `forbidden`, `insufficient subscription` | *Partly from memory* | `connection limit exceeded` is deliberately **retried**. Confirm against live behaviour in Phase 9 |
| OPRA real-time options need a paid plan + signed agreement; free plan has indicative data | *Not verified against primary docs* | search-result summaries |

**Why the gaps:** the build sandbox's network policy blocks `docs.alpaca.markets`,
`data.alpaca.markets` and `paper-api.alpaca.markets` (HTTP 403 from the egress proxy), so primary docs
could not be read and **nothing in this repository has been run against Alpaca's real servers**. The
plan-dependent limits are therefore configuration (`.env`), never hard-coded assumptions, and the
real behaviour is discovered at runtime: **API Configuration → Verify** reports separately whether
the trading API and the market-data API accept your keys and feed. Phase 9 is the planned live
validation, run on your machine with your paper keys.

### Indian markets (NIFTY options)

Not supported. Trading NIFTY options needs an **NSE-compatible data provider** (index, futures and
*historical option-contract prices*) **and an NSE-registered broker with an API**. The system will not
show or simulate NIFTY data. When such a provider is chosen, it is added as described below; the
backtester (Phase 4) is specified to use real historical option-contract prices, never the underlying
index as a stand-in.

## Adding a provider

1. Implement `MarketDataProvider` (`backend/app/marketdata/base.py`). Implement only what the provider
   really supports; leave the rest to raise `UnsupportedCapability`.
2. Declare accurate `ProviderCapabilities` (`markets`, `asset_classes`, `data_feeds`, `plan_dependent`,
   `unsupported`, `notes`).
3. Map the vendor's errors to the `ProviderError` hierarchy (`marketdata/errors.py`) so retries and HTTP
   codes behave uniformly, and wrap calls in `RateLimiter` + `retry_call` (`marketdata/resilience.py`).
4. Register it in `build_default_registry()` (`marketdata/registry.py`). The market catalogue, the
   credential form and the capability panel pick it up automatically.
5. Add tests with a faked SDK, as in `tests/test_alpaca_provider.py` — real SDK model types, no network.

`tests/test_startup_registry.py::test_a_second_provider_can_be_added_without_touching_existing_code`
exercises this extension point.
