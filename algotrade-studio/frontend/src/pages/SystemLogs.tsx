import { useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { EmptyState, ErrorState, PageHeader } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Select } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useAppLogs, useAuditLogs } from "@/hooks/queries";
import { fmtDateTime } from "@/lib/format";
import { cn } from "@/lib/utils";

const ACTIONS = ["auth.login", "auth.logout", "auth.register", "credentials.save", "credentials.verify", "credentials.delete"];
const PAGE = 25;

function Audit() {
  const [offset, setOffset] = useState(0);
  const [action, setAction] = useState("");
  const logs = useAuditLogs({ limit: PAGE, offset, action: action || undefined });
  const total = logs.data?.total ?? 0;

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <label className="text-xs text-muted-foreground" htmlFor="audit-action">Action</label>
        <Select id="audit-action" value={action} onChange={(e) => { setAction(e.target.value); setOffset(0); }}>
          <option value="">All actions</option>
          {ACTIONS.map((a) => <option key={a}>{a}</option>)}
        </Select>
        <span className="ml-auto text-xs text-muted-foreground">
          {total ? `${offset + 1}–${Math.min(offset + PAGE, total)} of ${total}` : "0 entries"}
        </span>
        <Button variant="outline" size="icon" aria-label="Previous page" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}><ChevronLeft /></Button>
        <Button variant="outline" size="icon" aria-label="Next page" disabled={offset + PAGE >= total} onClick={() => setOffset(offset + PAGE)}><ChevronRight /></Button>
      </div>
      <Card>
        {logs.isPending ? (
          <Skeleton className="m-3 h-48" />
        ) : logs.isError ? (
          <ErrorState error={logs.error} retry={() => void logs.refetch()} />
        ) : logs.data.items.length === 0 ? (
          <EmptyState title="No audit entries">Sign-ins, credential changes and other sensitive actions are recorded here.</EmptyState>
        ) : (
          <Table>
            <TableHeader>
              <TableRow><TableHead>Time</TableHead><TableHead>User</TableHead><TableHead>Action</TableHead><TableHead>Outcome</TableHead><TableHead>Target</TableHead><TableHead>IP</TableHead><TableHead>Details</TableHead></TableRow>
            </TableHeader>
            <TableBody>
              {logs.data.items.map((e) => (
                <TableRow key={e.id}>
                  <TableCell className="tabular whitespace-nowrap">{fmtDateTime(e.created_at)}</TableCell>
                  <TableCell>{e.username ?? "—"}</TableCell>
                  <TableCell><code className="text-xs">{e.action}</code></TableCell>
                  <TableCell><Badge variant={e.outcome === "success" ? "gain" : "loss"}>{e.outcome}</Badge></TableCell>
                  <TableCell className="text-muted-foreground">{e.entity_type ? `${e.entity_type}${e.entity_id ? `:${e.entity_id}` : ""}` : "—"}</TableCell>
                  <TableCell className="text-muted-foreground">{e.ip_address ?? "—"}</TableCell>
                  <TableCell className="max-w-64 truncate text-xs text-muted-foreground" title={e.details ? JSON.stringify(e.details) : undefined}>{e.details ? JSON.stringify(e.details) : "—"}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Card>
    </div>
  );
}

const LEVEL_COLOR: Record<string, string> = { ERROR: "text-loss", CRITICAL: "text-loss", WARNING: "text-warning", INFO: "text-info", DEBUG: "text-muted-foreground" };

function AppLog() {
  const [level, setLevel] = useState("INFO");
  const logs = useAppLogs(level);
  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center gap-2">
        <label className="text-xs text-muted-foreground" htmlFor="log-level">Minimum level</label>
        <Select id="log-level" value={level} onChange={(e) => setLevel(e.target.value)}>
          {["INFO", "WARNING", "ERROR"].map((l) => <option key={l}>{l}</option>)}
        </Select>
        <span className="ml-auto text-xs text-muted-foreground">Auto-refreshes every 10 s · secrets are redacted</span>
      </div>
      <Card className="max-h-[60vh] overflow-auto p-3 font-mono text-xs leading-relaxed">
        {logs.isPending ? <Skeleton className="h-48" /> : logs.isError ? <ErrorState error={logs.error} retry={() => void logs.refetch()} /> : logs.data.items.length === 0 ? (
          <EmptyState title="No log lines at this level" />
        ) : (
          logs.data.items.map((l) => (
            <div key={l.id} className="flex gap-2 whitespace-pre-wrap">
              <span className="shrink-0 text-muted-foreground">{fmtDateTime(l.ts)}</span>
              <span className={cn("w-16 shrink-0", LEVEL_COLOR[l.level])}>{l.level}</span>
              <span className="min-w-0 break-words">{l.message}</span>
            </div>
          ))
        )}
      </Card>
    </div>
  );
}

export default function SystemLogsPage() {
  return (
    <>
      <PageHeader title="System Logs" description="Security audit trail and recent application log lines (administrator only)." />
      <Tabs defaultValue="audit">
        <TabsList>
          <TabsTrigger value="audit">Audit trail</TabsTrigger>
          <TabsTrigger value="app">Application log</TabsTrigger>
        </TabsList>
        <TabsContent value="audit"><Audit /></TabsContent>
        <TabsContent value="app"><AppLog /></TabsContent>
      </Tabs>
    </>
  );
}
