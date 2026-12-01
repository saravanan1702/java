import { describe, expect, it } from "vitest";
import { RANGES, TIMEFRAMES, rangeStart, toCandles, toVolume } from "@/lib/chart";
import type { Bar } from "@/lib/types";

const bar = (ts: string, o = 10, c = 11, v = 100): Bar => ({ ts, open: o, high: Math.max(o, c) + 1, low: Math.min(o, c) - 1, close: c, volume: v, trade_count: null, vwap: null });

describe("toCandles", () => {
  it("converts ISO timestamps to epoch seconds", () => {
    const [first] = toCandles([bar("2025-01-02T14:30:00Z")]);
    expect(first?.time).toBe(Date.UTC(2025, 0, 2, 14, 30) / 1000);
  });
  it("drops duplicate and out-of-order points (the chart library throws on them)", () => {
    const out = toCandles([bar("2025-01-02T14:31:00Z"), bar("2025-01-02T14:31:00Z"), bar("2025-01-02T14:30:00Z"), bar("2025-01-02T14:32:00Z")]);
    expect(out.map((c) => c.time)).toEqual([Date.UTC(2025, 0, 2, 14, 31) / 1000, Date.UTC(2025, 0, 2, 14, 32) / 1000]);
  });
  it("drops unparseable timestamps", () => {
    expect(toCandles([bar("garbage")])).toEqual([]);
  });
  it("handles an empty series", () => {
    expect(toCandles([])).toEqual([]);
  });
});

describe("toVolume", () => {
  it("colours by candle direction", () => {
    const [up, down] = toVolume([bar("2025-01-02T14:30:00Z", 10, 12), bar("2025-01-02T14:31:00Z", 12, 10)], "UP", "DOWN");
    expect(up?.color).toBe("UP");
    expect(down?.color).toBe("DOWN");
  });
});

describe("ranges", () => {
  it("every timeframe has at least one selectable range", () => {
    for (const tf of TIMEFRAMES) expect(RANGES[tf]?.length).toBeGreaterThan(0);
  });
  it("default ranges stay well under the backend's 10,000-bar default limit", () => {
    const barsPerDay: Record<string, number> = { "1Min": 960, "5Min": 192, "15Min": 64, "1Hour": 16, "1Day": 1 };
    for (const tf of TIMEFRAMES) {
      for (const r of RANGES[tf] ?? []) {
        // Approximation: ~70% of calendar days are trading days; extended hours counted.
        expect(r.days * 0.7 * (barsPerDay[tf] ?? 1)).toBeLessThan(10_000);
      }
    }
  });
  it("computes the start of a range from 'now'", () => {
    expect(rangeStart(5, new Date("2025-01-10T00:00:00Z"))).toBe("2025-01-05T00:00:00.000Z");
  });
});
