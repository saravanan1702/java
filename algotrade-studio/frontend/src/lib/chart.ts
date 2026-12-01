import type { UTCTimestamp } from "lightweight-charts";
import type { Bar } from "@/lib/types";

export interface CandlePoint {
  time: UTCTimestamp;
  open: number;
  high: number;
  low: number;
  close: number;
}
export interface VolumePoint {
  time: UTCTimestamp;
  value: number;
  color: string;
}

const toTime = (iso: string) => Math.floor(new Date(iso).getTime() / 1000) as UTCTimestamp;

/** Backend bars -> chart candles. Drops anything unparseable and enforces strictly
 *  increasing time (lightweight-charts throws on duplicates/out-of-order points). */
export function toCandles(bars: Bar[]): CandlePoint[] {
  const out: CandlePoint[] = [];
  let last = -Infinity;
  for (const b of bars) {
    const time = toTime(b.ts);
    if (!Number.isFinite(time) || time <= last) continue;
    out.push({ time, open: b.open, high: b.high, low: b.low, close: b.close });
    last = time;
  }
  return out;
}

export function toVolume(bars: Bar[], up: string, down: string): VolumePoint[] {
  const out: VolumePoint[] = [];
  let last = -Infinity;
  for (const b of bars) {
    const time = toTime(b.ts);
    if (!Number.isFinite(time) || time <= last) continue;
    out.push({ time, value: b.volume, color: b.close >= b.open ? up : down });
    last = time;
  }
  return out;
}

export const RANGES: Record<string, { label: string; days: number }[]> = {
  "1Min": [{ label: "1 day", days: 1 }, { label: "5 days", days: 5 }],
  "5Min": [{ label: "5 days", days: 5 }, { label: "1 month", days: 30 }, { label: "2 months", days: 60 }],
  "15Min": [{ label: "1 month", days: 30 }, { label: "3 months", days: 90 }, { label: "6 months", days: 180 }],
  "1Hour": [{ label: "3 months", days: 90 }, { label: "6 months", days: 180 }, { label: "1 year", days: 365 }],
  "1Day": [{ label: "6 months", days: 180 }, { label: "1 year", days: 365 }, { label: "5 years", days: 1825 }],
};
export const TIMEFRAMES = Object.keys(RANGES);

export function rangeStart(days: number, now = new Date()): string {
  return new Date(now.getTime() - days * 86_400_000).toISOString();
}
