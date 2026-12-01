import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { AlertTriangle, Inbox, KeyRound, RefreshCw, WifiOff } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ApiError } from "@/lib/api";
import { cn } from "@/lib/utils";

export function EmptyState({ icon, title, children, action, className }: {
  icon?: ReactNode; title: string; children?: ReactNode; action?: ReactNode; className?: string;
}) {
  return (
    <div className={cn("flex flex-col items-center justify-center gap-2 px-6 py-10 text-center", className)}>
      <div className="text-muted-foreground">{icon ?? <Inbox className="size-8" />}</div>
      <p className="text-sm font-medium">{title}</p>
      {children && <div className="max-w-md text-xs leading-relaxed text-muted-foreground">{children}</div>}
      {action && <div className="mt-2">{action}</div>}
    </div>
  );
}

interface Explained {
  title: string;
  body: string;
  icon: ReactNode;
  action?: ReactNode;
}

/** Turns a backend error code into what happened and what to do about it. */
export function explainError(error: unknown, retry?: () => void): Explained {
  const retryButton = retry ? (
    <Button size="sm" variant="secondary" onClick={retry}>
      <RefreshCw /> Try again
    </Button>
  ) : undefined;
  const configure = (
    <Button size="sm" asChild>
      <Link to="/api-configuration">Open API Configuration</Link>
    </Button>
  );
  if (!(error instanceof ApiError)) {
    return { title: "Something went wrong", body: error instanceof Error ? error.message : "Unknown error", icon: <AlertTriangle className="size-8 text-warning" />, action: retryButton };
  }
  switch (error.code) {
    case "provider_not_configured":
      return { title: "Connect a market data provider", body: "No credentials are saved for the active provider and mode. No data is shown until real credentials are connected.", icon: <KeyRound className="size-8" />, action: configure };
    case "provider_auth_failed":
      return { title: "The provider rejected your credentials", body: `${error.message} Re-enter the keys and run Verify.`, icon: <KeyRound className="size-8 text-loss" />, action: configure };
    case "provider_permission_denied":
      return { title: "Your data plan does not allow this request", body: error.message, icon: <AlertTriangle className="size-8 text-warning" />, action: retryButton };
    case "provider_unavailable":
    case "network_error":
      return { title: "Cannot reach the data source", body: error.message, icon: <WifiOff className="size-8 text-warning" />, action: retryButton };
    case "provider_rate_limited":
    case "rate_limited":
      return { title: "Rate limited", body: `${error.message}${error.retryAfter ? ` Retry in ${error.retryAfter}s.` : ""}`, icon: <AlertTriangle className="size-8 text-warning" />, action: retryButton };
    case "symbol_not_found":
      return { title: "Symbol not found", body: error.message, icon: <Inbox className="size-8" /> };
    case "forbidden":
      return { title: "Administrator access required", body: error.message, icon: <AlertTriangle className="size-8 text-warning" /> };
    case "data_validation_failed":
      return { title: "The provider's data failed validation", body: "None of the returned bars were internally consistent, so nothing is shown rather than showing bad data.", icon: <AlertTriangle className="size-8 text-loss" />, action: retryButton };
    default:
      return { title: error.message, body: `Error code: ${error.code}`, icon: <AlertTriangle className="size-8 text-warning" />, action: retryButton };
  }
}

export function ErrorState({ error, retry, className }: { error: unknown; retry?: () => void; className?: string }) {
  const e = explainError(error, retry);
  return (
    <EmptyState icon={e.icon} title={e.title} action={e.action} className={className}>
      {e.body}
    </EmptyState>
  );
}

export function PageHeader({ title, description, actions }: { title: string; description?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
      <div>
        <h1 className="text-lg font-semibold tracking-tight">{title}</h1>
        {description && <p className="mt-0.5 max-w-3xl text-xs text-muted-foreground">{description}</p>}
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </div>
  );
}

export function StatCard({ label, value, caption, tone, loading }: {
  label: string; value: ReactNode; caption?: ReactNode; tone?: "gain" | "loss" | "muted"; loading?: boolean;
}) {
  return (
    <Card className="p-3">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className={cn("tabular mt-1 text-xl font-semibold", tone === "gain" && "text-gain", tone === "loss" && "text-loss", tone === "muted" && "text-muted-foreground")}>
        {loading ? <span className="inline-block h-6 w-20 animate-pulse rounded bg-accent/60" /> : value}
      </div>
      {caption && <div className="mt-0.5 text-[11px] leading-snug text-muted-foreground">{caption}</div>}
    </Card>
  );
}
