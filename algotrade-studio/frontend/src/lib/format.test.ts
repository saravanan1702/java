import { describe, expect, it } from "vitest";
import { DASH, fmtCompact, fmtDateTime, fmtInt, fmtPct, fmtPrice, relativeTime, sessionLabel } from "@/lib/format";

describe("number formatting", () => {
  it("shows a dash instead of NaN/null/undefined (never a fake zero)", () => {
    for (const bad of [null, undefined, Number.NaN, Number.POSITIVE_INFINITY]) {
      expect(fmtPrice(bad)).toBe(DASH);
      expect(fmtInt(bad)).toBe(DASH);
      expect(fmtPct(bad)).toBe(DASH);
      expect(fmtCompact(bad)).toBe(DASH);
    }
  });
  it("keeps 2 decimals normally and 4 for sub-dollar prices", () => {
    expect(fmtPrice(1234.5)).toBe("1,234.50");
    expect(fmtPrice(0)).toBe("0.00");
    expect(fmtPrice(0.1234567)).toBe("0.1235");
    expect(fmtPrice(-0.5)).toBe("-0.5000");
  });
  it("formats integers, percents and compact sizes", () => {
    expect(fmtInt(1234567)).toBe("1,234,567");
    expect(fmtPct(12.345)).toBe("12.35%");
    expect(fmtPct(5, 0)).toBe("5%");
    expect(fmtCompact(1_500_000)).toBe("1.5M");
  });
});

describe("dates", () => {
  it("renders in US Eastern time, honouring daylight saving", () => {
    // 14:30Z is 09:30 EST in January and 10:30 EDT in July.
    expect(fmtDateTime("2025-01-02T14:30:00Z")).toContain("09:30:00");
    expect(fmtDateTime("2025-07-14T14:30:00Z")).toContain("10:30:00");
    expect(fmtDateTime("2025-01-02T14:30:00Z")).toMatch(/EST/);
    expect(fmtDateTime("2025-07-14T14:30:00Z")).toMatch(/EDT/);
  });
  it("tolerates missing or invalid input", () => {
    expect(fmtDateTime(null)).toBe(DASH);
    expect(fmtDateTime("not a date")).toBe(DASH);
  });
  it("describes relative times in both directions", () => {
    const now = Date.UTC(2025, 0, 2, 12, 0, 0);
    expect(relativeTime(now - 5_000, now)).toBe("5s ago");
    expect(relativeTime(now - 5 * 60_000, now)).toBe("5m ago");
    expect(relativeTime(now - 3 * 3_600_000, now)).toBe("3h ago");
    expect(relativeTime(now - 2 * 86_400_000, now)).toBe("2d ago");
    expect(relativeTime(now + 90_000, now)).toBe("in 2m");
    expect(relativeTime(null, now)).toBe(DASH);
  });
  it("labels market sessions", () => {
    expect(sessionLabel("regular")).toBe("Market open");
    expect(sessionLabel("closed")).toBe("Market closed");
    expect(sessionLabel("weird")).toBe("weird");
  });
});
