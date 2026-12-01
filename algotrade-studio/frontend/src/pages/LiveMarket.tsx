import { useEffect, useMemo, useState, type FormEvent } from "react";
import { RefreshCw } from "lucide-react";
import { CandleChart } from "@/components/charts/CandleChart";
import { StatusDot } from "@/components/StatusDot";
import { EmptyState, ErrorState, PageHeader } from "@/components/states";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label, Select } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useBars, useInstrument, useInstrumentSearch } from "@/hooks/queries";
import { ApiError } from "@/lib/api";
import { RANGES, TIMEFRAMES, rangeStart } from "@/lib/chart";
import { DASH, fmtCompact, fmtInt, fmtPrice, fmtTime } from "@/lib/format";
import { useRealtime, useTopics } from "@/stores/realtime";

function useNow(intervalMs: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(id);
  }, [intervalMs]);
  return now;
}

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const id = setTimeout(() => setV(value), ms);
    return () => clearTimeout(id);
  }, [value, ms]);
  return v;
}

const SYMBOL_RE = /^[A-Za-z0-9][A-Za-z0-9.-]{0,11}$/;

export default function LiveMarketPage() {
  const [symbol, setSymbol] = useState("SPY");
  const [draft, setDraft] = useState("SPY");
  const [timeframe, setTimeframe] = useState("5Min");
  const [rangeDays, setRangeDays] = useState(5);
  const [feed, setFeed] = useState("iex");
  const [nonce, setNonce] = useState(0);

  const ranges = RANGES[timeframe] ?? [];
  const params = useMemo(
    () => ({ symbol, timeframe, feed, start: rangeStart(rangeDays) }),
    // `nonce` re-anchors "now" when the user presses Refresh
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [symbol, timeframe, feed, rangeDays, nonce],
  );
  const bars = useBars(params);
  const instrument = useInstrument(symbol);
  const suggestions = useInstrumentSearch(useDebounced(draft.trim(), 250));

  // live data
  useTopics([`quote:${symbol}`, `trade:${symbol}`]);
  const quote = useRealtime((s) => s.quotes[symbol]);
  const trade = useRealtime((s) => s.trades[symbol]);
  const topicError = useRealtime((s) => s.topicErrors[`quote:${symbol}`]);
  const stream = useRealtime((s) => s.streamStatus ?? s.systemStatus?.stream ?? null);
  const now = useNow(1000);

  const changeTimeframe = (tf: string) => {
    setTimeframe(tf);
    setRangeDays((RANGES[tf] ?? [])[0]?.days ?? 5);
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const next = draft.trim().toUpperCase();
    if (SYMBOL_RE.test(next)) setSymbol(next);
  };

  const series = bars.data;
  const quoteAge = quote ? Math.max(0, Math.round((now - quote.receivedAt) / 1000)) : null;
  const validationIssues = series?.validation.issues.filter((i) => i.severity !== "info").slice(0, 8) ?? [];

  return (
    <>
      <PageHeader
        title="Live Market"
        description="Real historical bars and streaming quotes from your connected provider. If the provider is not connected or the market is closed, this page says so instead of showing placeholder data."
        actions={
          <Button variant="secondary" size="sm" onClick={() => { setNonce((n) => n + 1); void bars.refetch(); }} loading={bars.isFetching && !bars.isPending}>
            <RefreshCw /> Refresh
          </Button>
        }
      />

      <form onSubmit={submit} className="mb-4 flex flex-wrap items-end gap-3">
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="symbol">Symbol</Label>
          <Input id="symbol" list="symbol-suggestions" value={draft} onChange={(e) => setDraft(e.target.value.toUpperCase())} className="w-36 uppercase" maxLength={12} autoComplete="off" spellCheck={false} />
          <datalist id="symbol-suggestions">
            {suggestions.data?.map((i) => (
              <option key={i.symbol} value={i.symbol}>{i.name ?? ""}</option>
            ))}
          </datalist>
        </div>
        <Button type="submit" variant="secondary" disabled={!SYMBOL_RE.test(draft.trim())}>Load</Button>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="timeframe">Timeframe</Label>
          <Select id="timeframe" value={timeframe} onChange={(e) => changeTimeframe(e.target.value)}>
            {TIMEFRAMES.map((tf) => <option key={tf}>{tf}</option>)}
          </Select>
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="range">Range</Label>
          <Select id="range" value={rangeDays} onChange={(e) => setRangeDays(Number(e.target.value))}>
            {ranges.map((r) => <option key={r.days} value={r.days}>{r.label}</option>)}
          </Select>
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="feed">Feed</Label>
          <Select id="feed" value={feed} onChange={(e) => setFeed(e.target.value)}>
            <option value="iex">IEX (free)</option>
            <option value="sip">SIP (paid plan)</option>
          </Select>
        </div>
      </form>

      <div className="grid gap-4 xl:grid-cols-[1fr_320px]">
        <div className="flex min-w-0 flex-col gap-4">
          <Card>
            <CardHeader className="flex-row flex-wrap items-center justify-between gap-2">
              <div>
                <CardTitle className="flex flex-wrap items-center gap-2 text-base">
                  {symbol}
                  {instrument.data && (
                    <>
                      <span className="text-sm font-normal text-muted-foreground">{instrument.data.name}</span>
                      <Badge variant="outline">{instrument.data.exchange}</Badge>
                      {!instrument.data.tradable && <Badge variant="warning">Not tradable</Badge>}
                    </>
                  )}
                </CardTitle>
                <CardDescription>
                  {timeframe} bars · times in US Eastern{series && ` · ${series.bars.length} bars`}
                </CardDescription>
              </div>
              {series && (
                <div className="flex flex-wrap gap-1.5">
                  <Badge variant="secondary">{series.provider}</Badge>
                  <Badge variant="secondary">feed: {series.feed}</Badge>
                  <Badge variant="secondary">{series.adjustment} prices</Badge>
                  {series.cached && <Badge variant="outline">cached</Badge>}
                  {series.persisted > 0 && <Badge variant="outline">{series.persisted} stored</Badge>}
                </div>
              )}
            </CardHeader>
            <CardContent>
              {bars.isPending ? (
                <Skeleton className="h-[420px]" />
              ) : bars.isError ? (
                <ErrorState error={bars.error} retry={() => void bars.refetch()} className="h-[420px]" />
              ) : series && series.bars.length === 0 ? (
                <EmptyState title="No bars returned" className="h-[420px]">
                  The provider returned no data for this range. The market may have been closed, the symbol may not trade on the {series.feed.toUpperCase()} feed, or the range may be too recent for your plan.
                </EmptyState>
              ) : series ? (
                <>
                  {series.truncated && (
                    <Alert variant="warning" className="mb-3">
                      <AlertDescription className="text-foreground">
                        The result hit the bar limit, so only the <b>earliest</b> part of this range is shown. Choose a shorter range or a larger timeframe.
                      </AlertDescription>
                    </Alert>
                  )}
                  <CandleChart bars={series.bars} timeframe={timeframe} livePrice={trade?.price ?? null} />
                </>
              ) : null}
            </CardContent>
          </Card>

          {series && (
            <Card>
              <CardHeader>
                <CardTitle>Data quality</CardTitle>
                <CardDescription>Every response is validated before it is shown or stored.</CardDescription>
              </CardHeader>
              <CardContent>
                <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-3 lg:grid-cols-6">
                  {[
                    ["Received", fmtInt(series.validation.received)],
                    ["Accepted", fmtInt(series.validation.accepted)],
                    ["Rejected", fmtInt(series.validation.dropped)],
                    ["Duplicates", fmtInt(series.validation.duplicates_removed)],
                    ["Intraday gaps", fmtInt(series.validation.gap_count)],
                    ["Suspect jumps", fmtInt(series.validation.suspect_outliers)],
                  ].map(([k, v]) => (
                    <div key={k}>
                      <dt className="text-xs text-muted-foreground">{k}</dt>
                      <dd className="tabular font-medium">{v}</dd>
                    </div>
                  ))}
                </dl>
                {series.validation.gap_count > 0 && (
                  <p className="mt-3 text-xs text-muted-foreground">
                    Gaps are normal for thinly traded symbols: providers only publish bars for intervals that had trades.
                  </p>
                )}
                {validationIssues.length > 0 && (
                  <ul className="mt-3 flex flex-col gap-1 text-xs">
                    {validationIssues.map((i, idx) => (
                      <li key={idx} className="flex gap-2">
                        <Badge variant={i.severity === "error" ? "loss" : "warning"}>{i.code}</Badge>
                        <span className="text-muted-foreground">{i.detail}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </CardContent>
            </Card>
          )}
        </div>

        <Card className="h-fit">
          <CardHeader>
            <CardTitle>Live quote</CardTitle>
            <CardDescription className="flex items-center gap-1.5">
              <StatusDot tone={stream?.state === "connected" ? "ok" : stream?.state === "auth_failed" || stream?.state === "error" ? "bad" : stream?.state === "reconnecting" ? "warn" : "idle"} pulse={stream?.state === "connected"} />
              Stream: {stream?.state ?? "stopped"}
            </CardDescription>
          </CardHeader>
          <CardContent>
            {topicError ? (
              <ErrorState error={new ApiError(0, topicError.code, topicError.message)} />
            ) : !quote ? (
              <EmptyState title="Waiting for the first quote…">
                Quotes arrive only while the market trades. Outside market hours nothing is shown here, and nothing is invented.
              </EmptyState>
            ) : (
              <div>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <div className="text-xs text-muted-foreground">Bid</div>
                    <div className="tabular text-lg font-semibold text-gain">{fmtPrice(quote.bid)}</div>
                    <div className="tabular text-xs text-muted-foreground">× {fmtCompact(quote.bid_size)}</div>
                  </div>
                  <div className="text-right">
                    <div className="text-xs text-muted-foreground">Ask</div>
                    <div className="tabular text-lg font-semibold text-loss">{fmtPrice(quote.ask)}</div>
                    <div className="tabular text-xs text-muted-foreground">× {fmtCompact(quote.ask_size)}</div>
                  </div>
                </div>
                <dl className="mt-3 grid grid-cols-2 gap-y-1.5 border-t pt-3 text-sm">
                  <dt className="text-muted-foreground">Mid</dt>
                  <dd className="tabular text-right">{fmtPrice(quote.mid)}</dd>
                  <dt className="text-muted-foreground">Spread</dt>
                  <dd className="tabular text-right">{fmtPrice(quote.spread)}</dd>
                  <dt className="text-muted-foreground">Last trade</dt>
                  <dd className="tabular text-right">{trade ? `${fmtPrice(trade.price)} × ${fmtInt(trade.size)}` : DASH}</dd>
                  <dt className="text-muted-foreground">Quote time</dt>
                  <dd className="tabular text-right">{fmtTime(quote.ts)} ET</dd>
                </dl>
                <p className={`mt-3 text-xs ${quoteAge !== null && quoteAge > 15 ? "text-warning" : "text-muted-foreground"}`}>
                  Updated {quoteAge}s ago{quoteAge !== null && quoteAge > 15 ? " — quiet or stale" : ""}
                </p>
              </div>
            )}
            {stream?.last_error && !topicError && <p className="mt-3 rounded-md bg-loss/10 p-2 text-xs">{stream.last_error}</p>}
            {feed === "iex" && (
              <p className="mt-3 border-t pt-3 text-[11px] leading-relaxed text-muted-foreground">
                IEX is a single exchange: its quotes and volume are a subset of the consolidated market and can differ from other charts.
              </p>
            )}
          </CardContent>
        </Card>
      </div>
    </>
  );
}
