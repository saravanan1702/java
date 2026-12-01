import { PhasePlaceholder } from "@/pages/Placeholder";

const DATA = "Validated historical bars from the Alpaca provider (Live Market)";
const DB = (tables: string) => `Database tables: ${tables}`;

export const StrategyLibraryPage = () => (
  <PhasePlaceholder
    title="Strategy Library" phase={2}
    summary="Built-in strategies with editable parameters, entry and exit conditions, stop-loss, target, timeframe and instrument."
    will={[
      "EMA crossover, EMA + VWAP, RSI, MACD, Bollinger Bands, Supertrend, ADX trend and a combined multi-indicator strategy",
      "Editable parameters per strategy, with validation",
      "Backtest or paper-trade any strategy straight from its card",
      "No profitability claims: every number comes from a backtest you run",
    ]}
    ready={[DATA, DB("strategies, strategy_configurations (versioned), indicators"), "Market-session and data-validation utilities"]}
  />
);
export const StrategyBuilderPage = () => (
  <PhasePlaceholder
    title="Strategy Builder" phase={3}
    summary="Build your own strategies visually, without touching source code."
    will={[
      "Drag-and-drop indicators (EMA, SMA, RSI, MACD, VWAP, ADX, Bollinger, ATR, Supertrend, Stochastic, Volume, Support/Resistance)",
      "Conditions: >, <, crosses above/below, =, between, with AND / OR / NOT and nested groups",
      "Separate entry and exit rules; save, edit, duplicate, delete; import/export as JSON",
      "A safe expression engine - user rules are data, never executed as code (no eval)",
    ]}
    ready={[DB("strategies, strategy_configurations (rules stored as JSON)"), "Strict input validation conventions (Pydantic) used across the API"]}
  />
);
export const BacktestingPage = () => (
  <PhasePlaceholder
    title="Backtesting" phase={4}
    summary="Historical backtests with realistic costs and protection against look-ahead bias."
    will={[
      "Choose instrument, timeframe, date range, strategy and parameters; set capital, brokerage, slippage and costs",
      "Results: trades, win rate, profit factor, drawdown, Sharpe, equity curve, monthly returns, trade-by-trade report",
      "Chronological train/test split and walk-forward testing; no repainting, no future-data leakage",
      "Options use actual historical option-contract prices, never the underlying as a stand-in",
    ]}
    ready={[DATA, DB("backtest_runs, backtest_trades"), "Stored candles carry provider, feed and adjustment so results record exactly which data they used"]}
  />
);
export const PaperTradingPage = () => (
  <PhasePlaceholder
    title="Paper Trading" phase={5}
    summary="Simulated trading with virtual capital and realistic fills."
    will={[
      "Market, limit, stop-loss and target orders with brokerage and slippage simulation",
      "Live unrealized P&L, realized P&L, position tracking, trade history",
      "Alpaca's official paper-trading API, with paper credentials kept separate from live ones",
    ]}
    ready={[DB("orders, positions, paper_trades"), "Paper and live credentials stored separately; the paper endpoint is selected explicitly, never inferred", "Live streaming quotes (Live Market)"]}
  />
);
export const AutomatedTradingPage = () => (
  <PhasePlaceholder
    title="Automated Trading" phase={5}
    summary="Alert-only, semi-automatic (approve / reject / expire) and automatic execution modes."
    will={[
      "Automatic mode works with paper trading only at first",
      "Live automation will additionally require explicit configuration, a second confirmation, broker capability checks, strict risk limits and an emergency kill switch (Phase 8)",
    ]}
    ready={[DB("signals (with de-duplication key and approval states)"), "Server-level safety gate: live trading is disabled (ALGO_LIVE_TRADING_ENABLED=false)"]}
    note="Nothing in this version can place an order. The Alpaca provider is read-only by construction."
  />
);
export const OpenPositionsPage = () => (
  <PhasePlaceholder title="Open Positions" phase={5} summary="Positions with live P&L, stops and targets."
    will={["Open positions per account with live unrealized P&L", "Stop-loss and target levels, one-click close (paper)"]}
    ready={[DB("positions (database allows only one open position per symbol and account)"), "Live quote stream"]} />
);
export const OrdersPage = () => (
  <PhasePlaceholder title="Orders" phase={5} summary="Order blotter with status, fills, fees and slippage."
    will={["Working and historical orders with fill details", "Cancel working orders"]}
    ready={[DB("orders (unique client order ids for idempotent submission)")]} />
);
export const TradeHistoryPage = () => (
  <PhasePlaceholder title="Trade History" phase={5} summary="Completed round-trips with P&L after costs."
    will={["Every closed trade with entry/exit, fees, slippage and exit reason", "Filter by strategy and date; export"]}
    ready={[DB("paper_trades, backtest_trades")]} />
);
export const AnalyticsPage = () => (
  <PhasePlaceholder title="Analytics" phase={4} summary="Performance analytics computed from real backtests and paper trades."
    will={["Win rate, profit factor, expectancy, maximum drawdown, Sharpe", "Equity curves and strategy comparison side by side"]}
    ready={[DB("backtest_runs (metrics and equity curve stored per run)")]} />
);
export const RiskManagementPage = () => (
  <PhasePlaceholder title="Risk Management" phase={8}
    summary="Global limits enforced by the backend - never only by this screen."
    will={[
      "Max risk per trade, daily loss lock, open positions, trades per day, position size, drawdown, session filter, cooldown",
      "Position sizing, risk/reward, duplicate-signal prevention and an emergency stop",
    ]}
    ready={[DB("risk_settings with conservative defaults (1% risk/trade, 3 positions) and database CHECK constraints"), "Kill-switch and live-trading-armed flags are part of the schema and default to off"]} />
);
export const NotificationsPage = () => (
  <PhasePlaceholder title="Notifications" phase={6} summary="Telegram alerts, including Approve / Reject buttons for semi-automatic mode."
    will={["New signal, buy/sell, approved/rejected, filled, stop-loss/target hit, daily P&L, disconnects, risk limits", "Every Telegram callback is validated before it can approve a trade"]}
    ready={[DB("notifications"), "Encrypted storage for the Telegram bot token (API Configuration)"]} />
);
