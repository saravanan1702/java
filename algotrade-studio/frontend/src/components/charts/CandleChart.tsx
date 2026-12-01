import { useEffect, useMemo, useRef } from "react";
import {
  CandlestickSeries, ColorType, CrosshairMode, HistogramSeries, LineStyle, TickMarkType, createChart,
  type IChartApi, type IPriceLine, type ISeriesApi, type Time, type UTCTimestamp,
} from "lightweight-charts";
import { toCandles, toVolume } from "@/lib/chart";
import type { Bar } from "@/lib/types";

const GAIN = "#26c281";
const LOSS = "#ef5350";
const TZ = "America/New_York";

const fmt = (opts: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat("en-US", { timeZone: TZ, hour12: false, ...opts });
const dateTime = fmt({ month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit" });
const dateOnly = fmt({ year: "numeric", month: "short", day: "2-digit" });

interface Props {
  bars: Bar[];
  timeframe: string;
  /** Last traded price from the live stream; drawn as a dashed line, never merged into bars. */
  livePrice?: number | null;
  height?: number;
}

export function CandleChart({ bars, timeframe, livePrice, height = 420 }: Props) {
  const container = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const volumeRef = useRef<ISeriesApi<"Histogram"> | null>(null);
  const priceLine = useRef<IPriceLine | null>(null);
  const intraday = timeframe.endsWith("Min") || timeframe.endsWith("Hour");

  useEffect(() => {
    if (!container.current) return;
    const chart = createChart(container.current, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: "#8d97aa", fontSize: 12 },
      grid: { vertLines: { color: "#1a2130" }, horzLines: { color: "#1a2130" } },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderColor: "#232b3a" },
      timeScale: { borderColor: "#232b3a", timeVisible: true, secondsVisible: false },
      localization: {
        timeFormatter: (t: Time) => {
          const d = new Date((t as UTCTimestamp) * 1000);
          return `${intraday ? dateTime.format(d) : dateOnly.format(d)} ET`;
        },
      },
    });
    const candles = chart.addSeries(CandlestickSeries, {
      upColor: GAIN, downColor: LOSS, borderVisible: false, wickUpColor: GAIN, wickDownColor: LOSS,
    });
    const volume = chart.addSeries(HistogramSeries, { priceFormat: { type: "volume" }, priceScaleId: "" });
    volume.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    chartRef.current = chart;
    candleRef.current = candles;
    volumeRef.current = volume;
    return () => {
      chart.remove();
      chartRef.current = candleRef.current = volumeRef.current = null;
      priceLine.current = null;
    };
  }, [intraday]);

  useEffect(() => {
    chartRef.current?.applyOptions({
      timeScale: {
        tickMarkFormatter: (time: Time, type: TickMarkType) => {
          const d = new Date((time as UTCTimestamp) * 1000);
          if (type === TickMarkType.Time || type === TickMarkType.TimeWithSeconds) return fmt({ hour: "2-digit", minute: "2-digit" }).format(d);
          if (type === TickMarkType.Year) return fmt({ year: "numeric" }).format(d);
          if (type === TickMarkType.Month) return fmt({ month: "short" }).format(d);
          return fmt({ day: "2-digit", month: "short" }).format(d);
        },
      },
    });
  }, [intraday]);

  const candles = useMemo(() => toCandles(bars), [bars]);
  const volumes = useMemo(() => toVolume(bars, "#26c28155", "#ef535055"), [bars]);

  useEffect(() => {
    candleRef.current?.setData(candles);
    volumeRef.current?.setData(volumes);
    chartRef.current?.timeScale().fitContent();
  }, [candles, volumes, intraday]);

  useEffect(() => {
    const series = candleRef.current;
    if (!series) return;
    if (priceLine.current) {
      series.removePriceLine(priceLine.current);
      priceLine.current = null;
    }
    if (livePrice !== null && livePrice !== undefined && Number.isFinite(livePrice)) {
      priceLine.current = series.createPriceLine({
        price: livePrice, color: "#4c8dff", lineWidth: 1, lineStyle: LineStyle.Dashed, axisLabelVisible: true, title: "last",
      });
    }
  }, [livePrice, intraday]);

  return <div ref={container} style={{ height }} className="w-full" role="img" aria-label={`Candlestick chart, ${bars.length} bars, times in Eastern Time`} />;
}
