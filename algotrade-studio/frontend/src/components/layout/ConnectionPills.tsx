import { StatusDot, type Tone } from "@/components/StatusDot";
import { useCredentials, useSystemStatus } from "@/hooks/queries";
import { sessionLabel } from "@/lib/format";
import { useRealtime } from "@/stores/realtime";

interface Pill {
  label: string;
  value: string;
  tone: Tone;
  title: string;
}

export function useConnectionPills(): Pill[] {
  const status = useSystemStatus();
  const connection = useRealtime((s) => s.connection);
  const liveStatus = useRealtime((s) => s.systemStatus);
  const credentials = useCredentials();
  const system = liveStatus ?? status.data;

  const api: Pill = status.isError
    ? { label: "API", value: "Offline", tone: "bad", title: "The backend is not reachable" }
    : status.isPending
      ? { label: "API", value: "Checking", tone: "idle", title: "Contacting backend" }
      : system && !system.database.ok
        ? { label: "API", value: "DB error", tone: "bad", title: "Backend is up but the database check failed" }
        : { label: "API", value: "Online", tone: "ok", title: `Backend ${system?.version ?? ""} · database ${system?.database.backend ?? ""}` };

  const realtime: Pill =
    connection === "open"
      ? { label: "Realtime", value: "Live", tone: "ok", title: "WebSocket connected" }
      : connection === "unauthorized"
        ? { label: "Realtime", value: "Signed out", tone: "bad", title: "WebSocket rejected the session" }
        : connection === "idle"
          ? { label: "Realtime", value: "Off", tone: "idle", title: "WebSocket not started" }
          : { label: "Realtime", value: "Reconnecting", tone: "warn", title: "WebSocket reconnecting" };

  const mode = system?.providers[0]?.mode ?? "paper";
  const active = credentials.data?.find((c) => c.provider === "alpaca" && c.mode === mode);
  const data: Pill = !active
    ? { label: "Market data", value: "Not connected", tone: "warn", title: "No provider credentials saved for the active mode" }
    : active.last_verify_status === "ok"
      ? { label: "Market data", value: `Alpaca ${mode}`, tone: "ok", title: "Credentials verified" }
      : active.last_verify_status === "partial"
        ? { label: "Market data", value: "Partial", tone: "warn", title: active.last_verify_message ?? "Partially verified" }
        : active.last_verify_status
          ? { label: "Market data", value: "Verify failed", tone: "bad", title: active.last_verify_message ?? "Verification failed" }
          : { label: "Market data", value: "Unverified", tone: "warn", title: "Credentials saved but not verified yet" };
  return [api, realtime, data];
}

export function ConnectionPills() {
  const pills = useConnectionPills();
  const status = useSystemStatus();
  const liveStatus = useRealtime((s) => s.systemStatus);
  const session = (liveStatus ?? status.data)?.market_session;
  return (
    <div className="flex flex-wrap items-center gap-1.5 text-xs">
      {session && (
        <span
          className="flex items-center gap-1.5 rounded-md border px-2 py-1"
          title={`US equities · ${session.source}${session.approximate ? " (approximate)" : ""}`}
        >
          <StatusDot tone={session.session === "regular" ? "ok" : session.session === "closed" ? "idle" : "info"} />
          {sessionLabel(session.session)}
        </span>
      )}
      {pills.map((p) => (
        <span key={p.label} className="flex items-center gap-1.5 rounded-md border px-2 py-1" title={p.title}>
          <StatusDot tone={p.tone} pulse={p.tone === "ok" && p.label === "Realtime"} />
          <span className="hidden text-muted-foreground sm:inline">{p.label}</span>
          <span>{p.value}</span>
        </span>
      ))}
    </div>
  );
}
