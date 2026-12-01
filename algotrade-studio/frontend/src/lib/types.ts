// Mirrors the backend's JSON. Kept hand-written and small; the backend is the source of truth.

export interface User {
  id: number;
  username: string;
  is_admin: boolean;
  last_login_at: string | null;
}
export interface TokenResponse {
  access_token: string;
  token_type: "bearer";
  expires_in: number;
  user: User;
}
export interface AuthStatus {
  setup_required: boolean;
  registration_open: boolean;
}

export type CredentialMode = "paper" | "live" | "none";
export interface Credential {
  provider: string;
  mode: CredentialMode;
  label: string | null;
  key_hint: string;
  has_secret: boolean;
  last_verified_at: string | null;
  last_verify_status: "ok" | "partial" | "failed" | "error" | null;
  last_verify_message: string | null;
  updated_at: string;
  warnings: string[];
}
export interface CredentialSpec {
  provider: string;
  modes: CredentialMode[];
  requires_secret: boolean;
  description: string;
}
export interface VerifyResult {
  status: "ok" | "partial" | "failed" | "error";
  message: string | null;
  info: {
    provider: string;
    mode: "paper" | "live";
    account_ok: boolean;
    account_status: string | null;
    trading_blocked: boolean | null;
    account_blocked: boolean | null;
    data_ok: boolean;
    data_feed: string | null;
    messages: string[];
  } | null;
}

export interface ProviderCapabilities {
  key: string;
  display_name: string;
  markets: string[];
  asset_classes: string[];
  data_feeds: string[];
  default_feed: string | null;
  supports_historical_bars: boolean;
  supports_latest_quote: boolean;
  supports_streaming: boolean;
  supports_option_contracts: boolean;
  supports_paper_trading: boolean;
  plan_dependent: string[];
  unsupported: string[];
  notes: string[];
}
export interface MarketSupport {
  code: string;
  name: string;
  instruments: string[];
  status: "supported" | "requires_external_provider";
  providers: string[];
  message: string;
}
export interface ProvidersOverview {
  providers: {
    key: string;
    capabilities: ProviderCapabilities;
    active_mode: "paper" | "live";
    configured_modes: CredentialMode[];
    active_configured: boolean;
    verification: Record<string, { status: string | null; at: string | null; message: string | null }>;
  }[];
  markets: MarketSupport[];
}

export interface Bar {
  ts: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  trade_count: number | null;
  vwap: number | null;
}
export interface ValidationIssue {
  code: string;
  severity: "info" | "warning" | "error";
  ts: string | null;
  detail: string;
}
export interface ValidationReport {
  received: number;
  accepted: number;
  dropped: number;
  duplicates_removed: number;
  out_of_order: boolean;
  gap_count: number;
  largest_gap_seconds: number | null;
  suspect_outliers: number;
  issues: ValidationIssue[];
  issues_truncated: boolean;
}
export interface BarSeries {
  symbol: string;
  asset_class: string;
  timeframe: string;
  provider: string;
  feed: string;
  adjustment: string;
  is_sample: boolean;
  bars: Bar[];
  validation: ValidationReport;
  persisted: number;
  cached: boolean;
  truncated: boolean;
}
export interface Instrument {
  provider: string;
  symbol: string;
  asset_class: string;
  exchange: string | null;
  name: string | null;
  tradable: boolean;
  fractionable: boolean;
  shortable: boolean;
  lot_size: number;
}
export interface Quote {
  symbol: string;
  ts: string;
  bid_price: number;
  bid_size: number;
  ask_price: number;
  ask_size: number;
  provider: string;
  feed: string | null;
}

export type StreamState =
  | "stopped" | "idle" | "connecting" | "connected" | "reconnecting" | "auth_failed" | "error";
export interface StreamStatus {
  state: StreamState;
  provider: string | null;
  feed?: string | null;
  symbols: string[];
  connected_at?: string | null;
  last_message_at?: string | null;
  reconnect_count?: number;
  messages_received?: number;
  last_error?: string | null;
  subscribers?: Record<string, number>;
}
export interface SessionInfo {
  market: string;
  timestamp: string;
  session: "pre_market" | "regular" | "post_market" | "closed";
  is_trading_day: boolean;
  is_early_close: boolean;
  next_regular_open: string;
  source: string;
  approximate: boolean;
  notes: string[];
}
export interface MarketSessionResponse {
  local: SessionInfo;
  broker_clock: { is_open: boolean; next_open: string; next_close: string; source: string } | null;
  broker_clock_error: string | null;
}
export interface SystemStatus {
  version: string;
  environment: string;
  server_time: string;
  database: { ok: boolean; backend: string; latency_ms: number; schema_revision: string | null; error: string | null };
  cache: { backend: string; ok: boolean };
  providers: { key: string; display_name: string; configured: boolean; mode: string; markets: string[] }[];
  stream: StreamStatus;
  market_session: {
    market: string;
    session: SessionInfo["session"];
    is_trading_day: boolean;
    next_regular_open: string;
    source: string;
    approximate: boolean;
  };
  websocket_clients: number;
  safety: { live_trading_enabled: boolean; order_execution: string };
}

export interface AuditLogEntry {
  id: number;
  created_at: string;
  username: string | null;
  action: string;
  entity_type: string | null;
  entity_id: string | null;
  outcome: string;
  ip_address: string | null;
  details: Record<string, unknown> | null;
}
export interface AuditLogPage {
  total: number;
  items: AuditLogEntry[];
}
export interface AppLogLine {
  id: number;
  ts: string;
  level: string;
  logger: string;
  message: string;
}

export interface LiveQuote {
  symbol: string;
  ts: string;
  bid: number;
  bid_size: number;
  ask: number;
  ask_size: number;
  mid: number | null;
  spread: number | null;
  feed: string | null;
  receivedAt: number;
}
export interface LiveTrade {
  symbol: string;
  ts: string;
  price: number;
  size: number;
  receivedAt: number;
}
