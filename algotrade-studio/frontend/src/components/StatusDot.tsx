import { cn } from "@/lib/utils";

export type Tone = "ok" | "warn" | "bad" | "idle" | "info";

const toneClass: Record<Tone, string> = {
  ok: "bg-gain",
  warn: "bg-warning",
  bad: "bg-loss",
  idle: "bg-muted-foreground/50",
  info: "bg-info",
};

/** Colour is never the only signal: callers always render the state as text beside it. */
export function StatusDot({ tone, pulse = false, className }: { tone: Tone; pulse?: boolean; className?: string }) {
  return (
    <span className={cn("relative inline-flex size-2 shrink-0", className)} aria-hidden>
      {pulse && <span className={cn("absolute inline-flex size-full animate-ping rounded-full opacity-60", toneClass[tone])} />}
      <span className={cn("relative inline-flex size-2 rounded-full", toneClass[tone])} />
    </span>
  );
}
