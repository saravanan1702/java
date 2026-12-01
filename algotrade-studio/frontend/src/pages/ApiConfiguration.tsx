import { useState, type FormEvent } from "react";
import { AlertTriangle, CheckCircle2, ShieldCheck, Trash2, XCircle } from "lucide-react";
import { EmptyState, PageHeader } from "@/components/states";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input, Label } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useCredentials, useDeleteCredential, useProviders, useSaveCredential, useVerifyCredential } from "@/hooks/queries";
import { relativeTime } from "@/lib/format";
import type { Credential, CredentialMode, VerifyResult } from "@/lib/types";

interface CardProps {
  provider: string;
  mode: CredentialMode;
  title: string;
  description: string;
  keyLabel: string;
  secretLabel?: string; // undefined => no secret half (Telegram)
  keyPlaceholder?: string;
  stored: Credential | undefined;
  caution?: string;
  canVerify: boolean;
  active?: boolean;
}

function StatusBadge({ stored }: { stored: Credential | undefined }) {
  if (!stored) return <Badge variant="outline">Not saved</Badge>;
  switch (stored.last_verify_status) {
    case "ok": return <Badge variant="gain">Verified</Badge>;
    case "partial": return <Badge variant="warning">Partly working</Badge>;
    case "failed":
    case "error": return <Badge variant="loss">Verification failed</Badge>;
    default: return <Badge variant="warning">Saved · unverified</Badge>;
  }
}

function CredentialCard(p: CardProps) {
  const save = useSaveCredential();
  const remove = useDeleteCredential();
  const verify = useVerifyCredential();
  const [apiKey, setApiKey] = useState("");
  const [secret, setSecret] = useState("");
  const [label, setLabel] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [result, setResult] = useState<VerifyResult | null>(null);
  const id = `${p.provider}-${p.mode}`;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate(
      { provider: p.provider, mode: p.mode, api_key: apiKey, api_secret: p.secretLabel ? secret : undefined, label },
      { onSuccess: () => { setApiKey(""); setSecret(""); setLabel(""); setResult(null); } },
    );
  };

  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-2">
        <div>
          <CardTitle className="flex items-center gap-2">
            {p.title}
            {p.active && <Badge variant="info">in use for market data</Badge>}
          </CardTitle>
          <CardDescription>{p.description}</CardDescription>
        </div>
        <StatusBadge stored={p.stored} />
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {p.caution && (
          <Alert variant="warning">
            <AlertTriangle />
            <AlertDescription className="text-foreground">{p.caution}</AlertDescription>
          </Alert>
        )}

        {p.stored && (
          <div className="rounded-md border bg-muted/40 p-3 text-sm">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span>
                <span className="text-muted-foreground">Saved key </span>
                <code className="tabular">{p.stored.key_hint}</code>
                {p.stored.label && <span className="text-muted-foreground"> · {p.stored.label}</span>}
              </span>
              <span className="text-xs text-muted-foreground">
                {p.stored.last_verified_at ? `Checked ${relativeTime(p.stored.last_verified_at)}` : "Never verified"}
              </span>
            </div>
            {p.stored.last_verify_message && p.stored.last_verify_status !== "ok" && (
              <p className="mt-2 text-xs text-muted-foreground">{p.stored.last_verify_message}</p>
            )}
            <p className="mt-2 flex items-center gap-1.5 text-[11px] text-muted-foreground">
              <ShieldCheck className="size-3.5" /> Stored encrypted on the server. It is never sent back to the browser.
            </p>
            {p.stored.warnings.map((w) => (
              <p key={w} className="mt-2 text-xs text-warning">{w}</p>
            ))}
          </div>
        )}

        <form onSubmit={submit} className="grid gap-3 sm:grid-cols-2" autoComplete="off">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor={`${id}-key`}>{p.keyLabel}</Label>
            <Input id={`${id}-key`} type="password" autoComplete="off" spellCheck={false} placeholder={p.stored ? "Enter a new value to replace" : p.keyPlaceholder} value={apiKey} onChange={(e) => setApiKey(e.target.value)} required minLength={8} maxLength={200} />
          </div>
          {p.secretLabel && (
            <div className="flex flex-col gap-1.5">
              <Label htmlFor={`${id}-secret`}>{p.secretLabel}</Label>
              <Input id={`${id}-secret`} type="password" autoComplete="off" spellCheck={false} value={secret} onChange={(e) => setSecret(e.target.value)} required minLength={8} maxLength={200} />
            </div>
          )}
          <div className="flex flex-col gap-1.5">
            <Label htmlFor={`${id}-label`}>Label (optional)</Label>
            <Input id={`${id}-label`} value={label} onChange={(e) => setLabel(e.target.value)} maxLength={80} />
          </div>
          <div className="flex flex-wrap items-end gap-2 sm:col-span-2">
            <Button type="submit" loading={save.isPending}>{p.stored ? "Replace credentials" : "Save credentials"}</Button>
            {p.canVerify && (
              <Button
                type="button" variant="secondary" disabled={!p.stored} loading={verify.isPending}
                onClick={() => verify.mutate({ provider: p.provider, mode: p.mode }, { onSuccess: setResult })}
              >
                Verify with provider
              </Button>
            )}
            {p.stored && (
              <Button type="button" variant="ghost" className="ml-auto text-loss hover:text-loss" onClick={() => setConfirmDelete(true)}>
                <Trash2 /> Delete
              </Button>
            )}
          </div>
        </form>

        {result && <VerifyPanel result={result} mode={p.mode} />}
      </CardContent>

      <Dialog open={confirmDelete} onOpenChange={setConfirmDelete}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle className="font-semibold">Delete {p.title} credentials?</DialogTitle>
            <DialogDescription className="text-sm text-muted-foreground">
              The encrypted key is removed from the database. Any live stream using it is stopped. You can add it again at any time.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setConfirmDelete(false)}>Cancel</Button>
            <Button variant="destructive" loading={remove.isPending} onClick={() => remove.mutate({ provider: p.provider, mode: p.mode }, { onSuccess: () => { setConfirmDelete(false); setResult(null); } })}>
              Delete credentials
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Card>
  );
}

/** The outcome is stated in words ("Passed"/"Failed"), never by icon colour alone. */
function Check({ ok, label, detail }: { ok: boolean; label: string; detail?: string | null }) {
  return (
    <li className="flex items-start gap-2">
      {ok ? <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-gain" aria-hidden /> : <XCircle className="mt-0.5 size-4 shrink-0 text-loss" aria-hidden />}
      <span className="flex-1">
        {label}
        {detail && <span className="text-muted-foreground"> — {detail}</span>}
      </span>
      <Badge variant={ok ? "gain" : "loss"}>{ok ? "Passed" : "Failed"}</Badge>
    </li>
  );
}

function VerifyPanel({ result, mode }: { result: VerifyResult; mode: CredentialMode }) {
  const info = result.info;
  return (
    <div className="rounded-md border p-3 text-sm" role="status">
      <p className="mb-2 text-xs font-medium text-muted-foreground uppercase">Verification result ({mode})</p>
      {info ? (
        <ul className="flex flex-col gap-1.5">
          <Check ok={info.account_ok} label="Trading / account API" detail={info.account_ok ? `status ${info.account_status ?? "unknown"}` : undefined} />
          <Check ok={info.data_ok} label={`Market-data API (${info.data_feed ?? "default"} feed)`} />
          {info.trading_blocked && <li className="text-warning">The broker reports trading is blocked on this account.</li>}
        </ul>
      ) : (
        <p>{result.message}</p>
      )}
      {info?.messages.map((m) => (
        <p key={m} className="mt-2 text-xs text-muted-foreground">{m}</p>
      ))}
    </div>
  );
}

export default function ApiConfigurationPage() {
  const credentials = useCredentials();
  const providers = useProviders();
  const find = (provider: string, mode: CredentialMode) => credentials.data?.find((c) => c.provider === provider && c.mode === mode);
  const alpaca = providers.data?.providers.find((p) => p.key === "alpaca");
  const activeMode = alpaca?.active_mode ?? "paper";

  return (
    <>
      <PageHeader
        title="API Configuration"
        description="Connect market-data and broker credentials. Keys are encrypted before they reach the database and are never shown again, logged, or exposed to browser code."
      />

      {credentials.isPending ? (
        <Skeleton className="h-64" />
      ) : (
        <div className="grid gap-4 xl:grid-cols-2">
          <CredentialCard
            provider="alpaca" mode="paper" title="Alpaca · Paper"
            description="Paper-trading account. Used for market data and (from Phase 5) simulated orders."
            keyLabel="API key ID" secretLabel="API secret key" keyPlaceholder="PK…"
            stored={find("alpaca", "paper")} canVerify active={activeMode === "paper"}
          />
          <CredentialCard
            provider="alpaca" mode="live" title="Alpaca · Live"
            description="Real-money account. Kept strictly separate from paper credentials."
            keyLabel="API key ID" secretLabel="API secret key" keyPlaceholder="AK…"
            stored={find("alpaca", "live")} canVerify active={activeMode === "live"}
            caution="Nothing in this version places orders, and live trading is disabled at the server. Only add live keys if you want to verify them; prefer leaving this empty until the live-trading checklist (Phase 8/9) is complete."
          />
          <CredentialCard
            provider="telegram" mode="none" title="Telegram bot"
            description="Bot token for alerts and trade approvals. Stored now, used from Phase 6."
            keyLabel="Bot token" keyPlaceholder="123456:ABC…"
            stored={find("telegram", "none")} canVerify={false}
          />
        </div>
      )}

      <h2 className="mt-8 mb-3 text-sm font-semibold">Provider capabilities</h2>
      {providers.isPending ? (
        <Skeleton className="h-40" />
      ) : providers.isError || !alpaca ? (
        <EmptyState title="Capabilities unavailable">The provider list could not be loaded.</EmptyState>
      ) : (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card>
            <CardHeader>
              <CardTitle>{alpaca.capabilities.display_name}</CardTitle>
              <CardDescription>
                Markets: {alpaca.capabilities.markets.join(", ")} · Asset classes: {alpaca.capabilities.asset_classes.join(", ")} · Feeds: {alpaca.capabilities.data_feeds.join(", ")}
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-4 text-sm">
              <div>
                <h3 className="mb-1.5 text-xs font-medium text-muted-foreground uppercase">Depends on your plan</h3>
                <ul className="list-disc space-y-1 pl-5">{alpaca.capabilities.plan_dependent.map((x) => <li key={x}>{x}</li>)}</ul>
              </div>
              <div>
                <h3 className="mb-1.5 text-xs font-medium text-muted-foreground uppercase">Not supported</h3>
                <ul className="list-disc space-y-1 pl-5">{alpaca.capabilities.unsupported.map((x) => <li key={x}>{x}</li>)}</ul>
              </div>
              {alpaca.capabilities.notes.map((n) => (
                <p key={n} className="text-xs text-muted-foreground">{n}</p>
              ))}
            </CardContent>
          </Card>
          <div className="flex flex-col gap-4">
            {providers.data?.markets.map((m) => (
              <Alert key={m.code} variant={m.status === "supported" ? "success" : "warning"}>
                {m.status === "supported" ? <CheckCircle2 /> : <AlertTriangle />}
                <div>
                  <AlertTitle>{m.name}</AlertTitle>
                  <AlertDescription className="mt-1 text-muted-foreground">{m.message}</AlertDescription>
                </div>
              </Alert>
            ))}
          </div>
        </div>
      )}
    </>
  );
}
