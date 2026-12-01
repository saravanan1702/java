import { Link } from "react-router-dom";
import { ExternalLink, Info } from "lucide-react";
import { StatusDot, type Tone } from "@/components/StatusDot";
import { EmptyState, PageHeader, StatCard } from "@/components/states";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { useCredentials, useMarketSession, useMarkets, useSystemStatus } from "@/hooks/queries";
import { DASH, fmtDateTime, fmtInt, relativeTime, sessionLabel } from "@/lib/format";
import { useRealtime, useTopics } from "@/stores/realtime";

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-3 py-1 text-sm">
      <span className="text-muted-foreground">{label}</span>
      <span className="text-right">{children}</span>
    </div>
  );
}

function Status({ tone, children }: { tone: Tone; children: React.ReactNode }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <StatusDot tone={tone} />
      {children}
    </span>
  );
}

const PENDING = "Fills in once paper trading exists (Phase 5)";

export default function OverviewPage() {
  useTopics(["system.status", "stream.status"]);
  const polled = useSystemStatus();
  const pushed = useRealtime((s) => s.systemStatus);
  const streamPush = useRealtime((s) => s.streamStatus);
  const connection = useRealtime((s) => s.connection);
  const credentials = useCredentials();
  const session = useMarketSession();
  const markets = useMarkets();

  const system = pushed ?? polled.data;
  const stream = streamPush ?? system?.stream;
  const mode = system?.providers[0]?.mode ?? "paper";
  const cred = credentials.data?.find((c) => c.provider === "alpaca" && c.mode === mode);

  return (
    <>
      <PageHeader
        title="Overview"
        description="Portfolio metrics, system health and market connectivity. System status updates live over the WebSocket."
      />

      <Alert variant="info" className="mb-4">
        <Info />
        <AlertDescription className="text-foreground">
          Trading metrics are empty because no strategies, backtests or paper trades exist yet — they fill in from Phase 4–5.{" "}
          <span className="text-muted-foreground">Nothing on this page is simulated: a dash means “no real data yet”.</span>
        </AlertDescription>
      </Alert>

      <section aria-label="Performance" className="mb-6 grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
        <StatCard label="Account balance" value={DASH} tone="muted" caption={PENDING} />
        <StatCard label="Available buying power" value={DASH} tone="muted" caption={PENDING} />
        <StatCard label="Today's P&L" value={DASH} tone="muted" caption="No trades today" />
        <StatCard label="Total P&L" value={DASH} tone="muted" caption="No closed trades" />
        <StatCard label="Win rate" value={DASH} tone="muted" caption="Needs closed trades" />
        <StatCard label="Profit factor" value={DASH} tone="muted" caption="Needs closed trades" />
        <StatCard label="Maximum drawdown" value={DASH} tone="muted" caption="Needs an equity curve" />
        <StatCard label="Active strategies" value={DASH} tone="muted" caption="Strategy Library: Phase 2" />
        <StatCard label="Open positions" value={DASH} tone="muted" caption={PENDING} />
      </section>

      <div className="grid gap-4 lg:grid-cols-2 xl:grid-cols-3">
        <Card>
          <CardHeader>
            <CardTitle>Market connection</CardTitle>
            <CardDescription>Data provider and live stream</CardDescription>
          </CardHeader>
          <CardContent>
            {credentials.isPending ? (
              <Skeleton className="h-24" />
            ) : (
              <>
                <Row label="Provider">
                  <span>Alpaca · {mode} credentials</span>
                </Row>
                <Row label="Credentials">
                  {!cred ? (
                    <Status tone="warn">Not saved</Status>
                  ) : cred.last_verify_status === "ok" ? (
                    <Status tone="ok">Verified {relativeTime(cred.last_verified_at)}</Status>
                  ) : cred.last_verify_status ? (
                    <Status tone="bad">Verification {cred.last_verify_status}</Status>
                  ) : (
                    <Status tone="warn">Saved, not verified</Status>
                  )}
                </Row>
                <Row label="Live stream">
                  <Status tone={stream?.state === "connected" ? "ok" : stream?.state === "auth_failed" || stream?.state === "error" ? "bad" : stream?.state === "reconnecting" ? "warn" : "idle"}>
                    {stream?.state ?? "stopped"}
                  </Status>
                </Row>
                {stream && stream.state !== "stopped" && (
                  <>
                    <Row label="Symbols">{stream.symbols.length ? stream.symbols.join(", ") : DASH}</Row>
                    <Row label="Messages">{fmtInt(stream.messages_received)}</Row>
                    <Row label="Last message">{relativeTime(stream.last_message_at)}</Row>
                    <Row label="Reconnects">{fmtInt(stream.reconnect_count)}</Row>
                  </>
                )}
                {stream?.last_error && <p className="mt-2 rounded-md bg-loss/10 p-2 text-xs text-foreground">{stream.last_error}</p>}
                {!cred && (
                  <Button size="sm" className="mt-3" asChild>
                    <Link to="/api-configuration">Connect Alpaca</Link>
                  </Button>
                )}
                {cred?.last_verify_message && cred.last_verify_status !== "ok" && (
                  <p className="mt-2 text-xs text-muted-foreground">{cred.last_verify_message}</p>
                )}
              </>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Market session</CardTitle>
            <CardDescription>US equities (NYSE / Nasdaq)</CardDescription>
          </CardHeader>
          <CardContent>
            {session.isPending ? (
              <Skeleton className="h-24" />
            ) : session.data ? (
              <>
                <Row label="Now">
                  <Status tone={session.data.local.session === "regular" ? "ok" : session.data.local.session === "closed" ? "idle" : "info"}>
                    {sessionLabel(session.data.local.session)}
                  </Status>
                </Row>
                <Row label="Next regular open">{fmtDateTime(session.data.local.next_regular_open)}</Row>
                {session.data.local.is_early_close && <Row label="Today">Early close (13:00 ET)</Row>}
                <Row label="Broker clock">
                  {session.data.broker_clock ? (
                    <Status tone={session.data.broker_clock.is_open ? "ok" : "idle"}>{session.data.broker_clock.is_open ? "Open" : "Closed"} (Alpaca)</Status>
                  ) : (
                    <span className="text-muted-foreground">Unavailable</span>
                  )}
                </Row>
                <p className="mt-2 text-xs text-muted-foreground">
                  {session.data.broker_clock
                    ? "Holidays and early closes confirmed by the broker."
                    : "From a local NYSE calendar (approximate; ad-hoc closures unknown). Connect Alpaca for the authoritative clock."}
                </p>
              </>
            ) : null}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>System</CardTitle>
            <CardDescription>Backend health</CardDescription>
          </CardHeader>
          <CardContent>
            {!system ? (
              <Skeleton className="h-24" />
            ) : (
              <>
                <Row label="Backend">
                  <Status tone="ok">v{system.version} · {system.environment}</Status>
                </Row>
                <Row label="Database">
                  <Status tone={system.database.ok ? "ok" : "bad"}>
                    {system.database.backend} · {system.database.latency_ms} ms
                  </Status>
                </Row>
                <Row label="Schema revision">{system.database.schema_revision ?? DASH}</Row>
                <Row label="Cache">
                  <Status tone={system.cache.ok ? "ok" : "bad"}>{system.cache.backend}</Status>
                </Row>
                <Row label="Realtime">
                  <Status tone={connection === "open" ? "ok" : "warn"}>{connection} · {system.websocket_clients} client(s)</Status>
                </Row>
              </>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Safety</CardTitle>
            <CardDescription>Execution safeguards</CardDescription>
          </CardHeader>
          <CardContent>
            <Row label="Live trading">
              <Status tone={system?.safety.live_trading_enabled ? "bad" : "ok"}>{system ? (system.safety.live_trading_enabled ? "ENABLED" : "Disabled at server") : DASH}</Status>
            </Row>
            <Row label="Order execution">
              <span className="text-muted-foreground">{system?.safety.order_execution ?? DASH}</span>
            </Row>
          </CardContent>
        </Card>

        <Card className="lg:col-span-2 xl:col-span-2">
          <CardHeader>
            <CardTitle>Recent trading signals</CardTitle>
          </CardHeader>
          <CardContent>
            <EmptyState title="No signals yet">
              Signals are produced by strategies (Phase 2) and routed through alert / semi-automatic / automatic modes (Phase 5). None exist, and none are made up.
            </EmptyState>
          </CardContent>
        </Card>

        <Card className="lg:col-span-2 xl:col-span-3">
          <CardHeader>
            <CardTitle>Supported markets</CardTitle>
            <CardDescription>What the connected providers can and cannot serve</CardDescription>
          </CardHeader>
          <CardContent className="grid gap-3 md:grid-cols-2">
            {markets.data?.map((m) => (
              <div key={m.code} className="rounded-md border p-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium">{m.name}</span>
                  <Badge variant={m.status === "supported" ? "gain" : "warning"}>{m.status === "supported" ? "Supported" : "Needs external provider"}</Badge>
                </div>
                <p className="mt-1 text-xs leading-relaxed text-muted-foreground">{m.message}</p>
              </div>
            ))}
            {markets.isPending && <Skeleton className="h-20" />}
            <div className="md:col-span-2">
              <Button variant="link" size="sm" className="px-0" asChild>
                <Link to="/api-configuration">
                  Provider capabilities <ExternalLink />
                </Link>
              </Button>
            </div>
          </CardContent>
        </Card>
      </div>
    </>
  );
}
