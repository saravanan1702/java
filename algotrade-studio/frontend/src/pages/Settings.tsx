import { PageHeader } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { useSystemStatus } from "@/hooks/queries";
import { DASH, fmtDateTime } from "@/lib/format";
import { useAuth } from "@/stores/auth";

function Row({ k, children }: { k: string; children: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-4 border-b py-2 text-sm last:border-0">
      <span className="text-muted-foreground">{k}</span>
      <span className="text-right">{children}</span>
    </div>
  );
}

export default function SettingsPage() {
  const status = useSystemStatus();
  const user = useAuth((s) => s.user);
  const expiresAt = useAuth((s) => s.expiresAt);
  const s = status.data;
  const provider = s?.providers[0];

  return (
    <>
      <PageHeader title="Settings" description="Runtime configuration as reported by the server. These values are set in the server's .env file and are read-only here, so a compromised browser session cannot change safety limits." />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader><CardTitle>Account</CardTitle></CardHeader>
          <CardContent>
            <Row k="Username">{user?.username ?? DASH}</Row>
            <Row k="Role">{user?.is_admin ? <Badge>Administrator</Badge> : <Badge variant="secondary">User</Badge>}</Row>
            <Row k="Session expires">{expiresAt ? fmtDateTime(new Date(expiresAt).toISOString()) : DASH}</Row>
            <Row k="Last sign-in">{fmtDateTime(user?.last_login_at)}</Row>
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Server</CardTitle><CardDescription>Read-only</CardDescription></CardHeader>
          <CardContent>
            {!s ? <Skeleton className="h-32" /> : (
              <>
                <Row k="Version">{s.version}</Row>
                <Row k="Environment">{s.environment}</Row>
                <Row k="Database">{s.database.backend} (schema {s.database.schema_revision ?? DASH})</Row>
                <Row k="Cache">{s.cache.backend}</Row>
                <Row k="Market data credentials">{provider ? `${provider.display_name} · ${provider.mode}` : DASH}</Row>
                <Row k="Live trading">{s.safety.live_trading_enabled ? <Badge variant="loss">Enabled</Badge> : <Badge variant="gain">Disabled</Badge>}</Row>
              </>
            )}
          </CardContent>
        </Card>
        <Card className="lg:col-span-2">
          <CardHeader><CardTitle>Security model</CardTitle></CardHeader>
          <CardContent className="text-sm leading-relaxed text-muted-foreground">
            <ul className="list-disc space-y-1.5 pl-5">
              <li>Broker and Telegram secrets are encrypted in the database and never returned by any API; the browser only sees a masked hint.</li>
              <li>Sign-in tokens live in this tab&apos;s session storage and expire; closing the tab signs you out.</li>
              <li>Risk limits and the live-trading switch are enforced by the backend. Changing them requires editing the server configuration.</li>
              <li>The server only answers requests addressed to localhost and only accepts browser origins you configured.</li>
            </ul>
          </CardContent>
        </Card>
      </div>
    </>
  );
}
