import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { RealtimeClient, type ConnectionState } from "@/lib/ws";

/** Minimal controllable WebSocket double. */
class FakeSocket {
  static instances: FakeSocket[] = [];
  static OPEN = 1;
  readyState = 1;
  sent: Record<string, unknown>[] = [];
  closedWith: number | null = null;
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: string }) => void) | null = null;
  onclose: ((e: { code: number }) => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(public url: string) {
    FakeSocket.instances.push(this);
  }
  send(data: string) {
    this.sent.push(JSON.parse(data));
  }
  close(code = 1000) {
    this.closedWith = code;
    this.readyState = 3;
  }
  // test helpers
  open() { this.onopen?.(); }
  receive(msg: object) { this.onmessage?.({ data: JSON.stringify(msg) }); }
  serverClose(code: number) { this.readyState = 3; this.onclose?.({ code }); }
}

const last = () => FakeSocket.instances[FakeSocket.instances.length - 1]!;

function make(overrides: Partial<ConstructorParameters<typeof RealtimeClient>[0]> = {}) {
  const states: ConnectionState[] = [];
  const events: [string, unknown][] = [];
  const errors: [string | undefined, string][] = [];
  const client = new RealtimeClient({
    url: "ws://localhost/ws",
    getToken: () => "secret-token",
    WebSocketImpl: FakeSocket as unknown as typeof WebSocket,
    random: () => 0.5, // jitter factor exactly 1.0
    minBackoffMs: 1000,
    maxBackoffMs: 8000,
    heartbeatMs: 25_000,
    staleAfterMs: 70_000,
    handlers: {
      onState: (s) => states.push(s),
      onEvent: (t, d) => events.push([t, d]),
      onTopicError: (t, c) => errors.push([t, c]),
    },
    ...overrides,
  });
  return { client, states, events, errors };
}

beforeEach(() => {
  FakeSocket.instances = [];
  vi.useFakeTimers();
});
afterEach(() => vi.useRealTimers());

describe("RealtimeClient", () => {
  it("authenticates with the first message and keeps the token out of the URL", () => {
    const { client, states } = make();
    client.start();
    expect(last().url).toBe("ws://localhost/ws");
    expect(last().url).not.toContain("secret-token");
    last().open();
    expect(last().sent).toEqual([{ type: "auth", token: "secret-token" }]);
    last().receive({ type: "ready" });
    expect(states).toEqual(["connecting", "open"]);
  });

  it("does not send subscriptions before the server says ready, then flushes them", () => {
    const { client } = make();
    client.subscribe("system.status");
    client.start();
    last().open();
    expect(last().sent.map((m) => m.type)).toEqual(["auth"]);
    last().receive({ type: "ready" });
    expect(last().sent[1]).toEqual({ type: "subscribe", topics: ["system.status"] });
  });

  it("reference-counts topics: one network subscribe/unsubscribe for many watchers", () => {
    const { client } = make();
    client.start();
    last().open();
    last().receive({ type: "ready" });
    const a = client.subscribe("quote:AAPL");
    const b = client.subscribe("quote:AAPL");
    expect(last().sent.filter((m) => m.type === "subscribe")).toHaveLength(1);
    a();
    expect(last().sent.some((m) => m.type === "unsubscribe")).toBe(false);
    b();
    expect(last().sent.filter((m) => m.type === "unsubscribe")).toEqual([{ type: "unsubscribe", topics: ["quote:AAPL"] }]);
    b(); // releasing twice is harmless
    expect(last().sent.filter((m) => m.type === "unsubscribe")).toHaveLength(1);
  });

  it("dispatches events and topic errors to the handlers", () => {
    const { client, events, errors } = make();
    client.start();
    last().open();
    last().receive({ type: "ready" });
    last().receive({ type: "event", topic: "quote:AAPL", data: { bid: 1 } });
    last().receive({ type: "error", topic: "quote:AAPL", code: "provider_not_configured", message: "x" });
    last().receive({ type: "pong" });
    expect(events).toEqual([["quote:AAPL", { bid: 1 }]]);
    expect(errors).toEqual([["quote:AAPL", "provider_not_configured"]]);
  });

  it("ignores malformed frames", () => {
    const { client, events } = make();
    client.start();
    last().open();
    last().onmessage?.({ data: "not json" });
    expect(events).toEqual([]);
  });

  it("reconnects with exponential backoff and resubscribes everything", () => {
    const { client, states } = make();
    client.subscribe("system.status");
    client.subscribe("quote:AAPL");
    client.start();
    last().open();
    last().receive({ type: "ready" });
    const first = last();

    first.serverClose(1006); // network drop
    expect(states.at(-1)).toBe("reconnecting");
    vi.advanceTimersByTime(999);
    expect(FakeSocket.instances).toHaveLength(1);
    vi.advanceTimersByTime(1); // 1s backoff
    expect(FakeSocket.instances).toHaveLength(2);

    last().serverClose(1006); // fails again before ready -> backoff doubles
    vi.advanceTimersByTime(1999);
    expect(FakeSocket.instances).toHaveLength(2);
    vi.advanceTimersByTime(1);
    expect(FakeSocket.instances).toHaveLength(3);

    last().open();
    last().receive({ type: "ready" });
    expect(last().sent.at(-1)).toEqual({ type: "subscribe", topics: ["system.status", "quote:AAPL"] });
    expect(states.at(-1)).toBe("open");

    last().serverClose(1006); // backoff resets after a successful connection
    vi.advanceTimersByTime(1000);
    expect(FakeSocket.instances).toHaveLength(4);
  });

  it("caps the backoff", () => {
    const { client } = make();
    client.start();
    for (let i = 0; i < 8; i++) {
      last().serverClose(1006);
      vi.advanceTimersByTime(8000);
    }
    const before = FakeSocket.instances.length;
    last().serverClose(1006);
    vi.advanceTimersByTime(7999);
    expect(FakeSocket.instances).toHaveLength(before);
    vi.advanceTimersByTime(1);
    expect(FakeSocket.instances).toHaveLength(before + 1);
  });

  it.each([4401, 4403])("stops (no reconnect loop) when the server rejects the session with %i", (code) => {
    const { client, states } = make();
    client.start();
    last().open();
    last().serverClose(code);
    expect(states.at(-1)).toBe("unauthorized");
    vi.advanceTimersByTime(60_000);
    expect(FakeSocket.instances).toHaveLength(1);
  });

  it("does not connect without a token", () => {
    const { client, states } = make({ getToken: () => null });
    client.start();
    expect(FakeSocket.instances).toHaveLength(0);
    expect(states.at(-1)).toBe("unauthorized");
  });

  it("stop() closes the socket and cancels any pending reconnect", () => {
    const { client, states } = make();
    client.start();
    last().open();
    last().receive({ type: "ready" });
    last().serverClose(1006);
    client.stop();
    vi.advanceTimersByTime(60_000);
    expect(FakeSocket.instances).toHaveLength(1);
    expect(states.at(-1)).toBe("idle");
  });

  it("sends heartbeats while connected", () => {
    const { client } = make();
    client.start();
    last().open();
    last().receive({ type: "ready" });
    vi.advanceTimersByTime(25_000);
    expect(last().sent.at(-1)).toEqual({ type: "ping" });
  });

  it("recycles a connection that has gone silent", () => {
    const { client } = make();
    client.start();
    last().open();
    last().receive({ type: "ready" });
    const socket = last();
    vi.advanceTimersByTime(75_000); // no frames for > 70s
    expect(socket.closedWith).toBe(4000);
  });

  it("ignores close events from a socket it already replaced", () => {
    const { client } = make();
    client.start();
    const old = last();
    old.serverClose(1006);
    vi.advanceTimersByTime(1000);
    const replacement = last();
    old.serverClose(1006); // late duplicate event from the dead socket
    vi.advanceTimersByTime(60_000);
    expect(FakeSocket.instances).toEqual([old, replacement]);
  });
});
