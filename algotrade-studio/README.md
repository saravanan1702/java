# AlgoTrade Studio

A locally hosted algorithmic-trading workbench: market data, strategies, backtesting, paper trading,
risk controls and alerts, with a professional dark dashboard.

> **Status: Phase 1 of 9 complete — foundations only.** The platform currently connects to a market
> data provider (Alpaca), validates and stores real historical data, streams live quotes, and has the
> full dashboard shell, authentication, encrypted credential storage and database schema. It does
> **not** yet have strategies, indicators, backtesting, a paper-trading engine, a risk engine or
> Telegram alerts — those pages exist in the navigation labelled with the phase that delivers them.
> **Nothing in this version can place an order**, and no page shows invented numbers.

## What works today

| Area | Working now |
|---|---|
| Market data | Alpaca historical OHLCV (US equities, US-listed option contracts/bars where your plan allows), latest quotes, instrument metadata & search, live quote/trade streaming, market session detection, data validation, rate-limit + retry handling, reconnecting stream |
| Provider design | Provider abstraction with declared capabilities; add a provider without touching existing code ([docs](docs/MARKET_DATA_PROVIDERS.md)) |
| Dashboard | 16 pages. Live now: **Overview, Live Market, API Configuration, System Logs, Settings**. The other 11 are honest "planned · Phase N" pages |
| Security | First-run account, Argon2id passwords, JWT sessions, login lockout, encrypted API credentials, audit log, rate limiting, CORS/host restrictions, authenticated WebSocket |
| Data | 16-table schema (SQLite or PostgreSQL) with Alembic migrations; candles stored with provider/feed/adjustment provenance |
| Ops | Windows + Unix setup scripts, Docker Compose (Postgres + Redis + backend + nginx frontend) |

**Not supported, by design:** Indian markets. Alpaca has no NSE/NIFTY data or execution. NIFTY options
need an NSE-compatible data provider and an NSE-registered broker; the platform will not show or
simulate that data. See [docs/MARKET_DATA_PROVIDERS.md](docs/MARKET_DATA_PROVIDERS.md).

## Quick start

Requirements: **Python 3.12+**, **Node.js 20+** (Docker optional).

**Windows (PowerShell)**
```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1
```

**Linux / macOS / Git-Bash**
```bash
scripts/setup.sh
scripts/dev.sh
```

Open <http://localhost:3000>. The first visit asks you to create your account; then:

1. **API Configuration** → paste your Alpaca **paper** key ID and secret → *Save* → *Verify with provider*.
   Verify reports separately whether the trading API and the market-data API accept your keys.
2. **Live Market** → pick a symbol, timeframe and range for candles; live bid/ask appears while the market trades.

Setup generates `.env` with random secrets (`scripts/gen_env.py`). It never overwrites an existing
value. **Back up `.env`**: `ALGO_ENCRYPTION_KEY` is required to read your saved API credentials.

**Docker (PostgreSQL + Redis)**
```bash
python scripts/gen_env.py
docker compose up --build
```
Open <http://localhost:8080>. Only the frontend is published, and only on loopback.

## Architecture

```
 Browser (React/Vite/TS/Tailwind, Zustand, React Query, Lightweight Charts)
    │  same-origin /api (REST)   /ws (WebSocket, token in first message)
    ▼
 FastAPI ── auth · rate limit · audit · CORS/host guards
    ├─ routes: auth · credentials · market · system        ┌── SQLite / PostgreSQL (SQLAlchemy 2, Alembic)
    ├─ services: credentials (Fernet) · providers · stream ├── Redis or memory (cache + rate counters)
    ├─ realtime hub ◄── StreamService ◄── provider stream  └── Alpaca REST + WebSocket (alpaca-py)
    └─ marketdata: types · validation · sessions · resilience · repository
                   provider interface ─► alpaca/ (provider, stream wrapper, mapping)
```

```
algotrade-studio/
├─ backend/    FastAPI app (app/), Alembic (migrations/), tests/, Dockerfile
├─ frontend/   Vite + React app (src/), nginx.conf, Dockerfile
├─ scripts/    setup/dev scripts (.sh/.ps1), gen_env.py
├─ docs/       market-data provider notes and verification log
├─ e2e/        browser journey (Playwright) used to verify the UI
└─ docker-compose.yml, .env.example
```

## Security model

* **Secrets**: broker/Telegram keys are entered in the app, encrypted with Fernet before storage
  (key rotation supported via `ALGO_ENCRYPTION_KEY_PREVIOUS`), and **never returned** by any endpoint —
  the UI shows only a masked hint. They never appear in env files for the browser, logs, or the audit
  trail (log output is also pattern-redacted as defence in depth). Paper and live credentials are
  separate rows; the Alpaca paper/live endpoint is chosen explicitly from the stored mode, never inferred.
* **Auth**: Argon2id hashes, 12+ character passwords, 5-failure lockout, constant-time-ish unknown-user
  handling, short-lived JWTs (algorithm pinned), every route authorised on the server, admin-only
  log/audit endpoints.
* **HTTP**: CORS limited to configured origins (no wildcard), `Host` allow-list (DNS-rebinding guard),
  rate limiting (stricter on auth), security headers, uniform error envelope that never echoes
  submitted values.
* **WebSocket**: `Origin` check, token sent in the first message (not the URL), 5 s auth deadline,
  closed on token expiry, bounded connections/topics/message size/rate.
* **Live trading is off at the server level** (`ALGO_LIVE_TRADING_ENABLED=false`) and the Phase 1
  provider contains no order-placement code at all.
* **Honest limits**: this is a single-user local app served over plain HTTP on loopback — put a TLS
  reverse proxy in front before exposing it beyond your machine. The token lives in `sessionStorage`
  (cleared when the tab closes); `logout` discards it client-side but does not revoke it server-side
  (tokens expire in 60 min). Behind the Docker nginx, all requests appear from one IP, so the per-IP
  rate limiter is effectively global.

## Configuration

All settings are environment variables prefixed `ALGO_` (see [`.env.example`](.env.example) for the
documented list): database URL, Redis URL, CORS origins, allowed hosts, market-data credential mode
(`paper`/`live`), default feed (`iex`/`sip`), request throttle, stream symbol cap, and the live-trading
gate. Missing/weak secrets stop the app at startup with a clear message.

## Testing

```bash
# backend (from backend/, with the venv active)
pytest                       # 321 tests, ~35 s
pytest --cov=app             # coverage: 97%
ruff check app tests

# frontend (from frontend/)
npm test                     # 52 tests
npm run typecheck && npm run build
```

PostgreSQL and Redis tests use real servers when reachable and **skip** (not fail) otherwise. Point
the PostgreSQL tests at a throw-away database with `TEST_POSTGRES_URL=postgresql+psycopg://user:pass@host/db`
(the test run **drops and recreates its `public` schema**; never aim it at data you care about).

What the backend tests cover: password/JWT/encryption primitives; schema + migration drift on SQLite
and PostgreSQL; OHLCV validation; NYSE calendar; rate limiter/retry; the Alpaca provider against fake
SDK clients built from **real alpaca-py models**; the real alpaca-py WebSocket client against a local
fake Alpaca server (reconnect, resubscribe, fatal-auth handling, no-deadlock); auth/credential/market
APIs including "secrets never leave the server"; WebSocket auth/limits/delivery; Redis (real server).

`e2e/journey.cjs` drives the whole first-run journey in a real browser (setup → credentials → live
market → logs → sign-out, plus mobile layout). It was run against the real backend with the real
Alpaca provider (which the build sandbox could not reach — verifying the honest-failure paths) and
against `backend/tests/e2e_server.py`, a **test-only harness with a synthetic provider** used to check
chart rendering and live updates. The synthetic data exists only in that harness.

### Not verified yet (read this)

* **Nothing has run against Alpaca's real servers.** The sandbox this was built in blocks Alpaca's
  hosts. The SDK surface was verified from source, plan limits from secondary summaries — see the
  [verification log](docs/MARKET_DATA_PROVIDERS.md). Real-account validation is Phase 9.
* `scripts/setup.ps1` / `dev.ps1` were written for Windows but only the Linux equivalents were run.
* Docker: `docker-compose.yml` was validated with `docker compose config`; the images were **not
  built** (no Docker daemon in the sandbox) and `nginx.conf` was not syntax-checked.

## Roadmap

| Phase | Scope | Status |
|---|---|---|
| 1 | Project setup, database, API architecture, market data providers, dashboard skeleton | **Done** |
| 2 | Indicators (pandas/numpy, no TA-Lib C dependency) and the 8 built-in strategies | Next |
| 3 | Custom strategy builder with a safe (no-`eval`) expression engine | |
| 4 | Backtesting engine (no look-ahead, costs, walk-forward, real option prices) | |
| 5 | Paper-trading engine, signals, semi-automatic approval | |
| 6 | Telegram bot (validated Approve/Reject callbacks) | |
| 7 | Dashboard completion (analytics, positions, orders, history) | |
| 8 | Backend risk engine, kill switch, deployment hardening | |
| 9 | Alpaca paper-trading integration and validation | |

Decisions made in Phase 1 worth knowing: indicators will be implemented with pandas/numpy rather than
TA-Lib (its C library is a frequent Windows install failure; the brief allowed "TA-Lib or compatible");
`shadcn/ui` components are vendored by hand in the shadcn style (the CLI needs network access to its
registry); Lightweight Charts keeps its TradingView attribution logo, as its licence requires.
