/**
 * Realtime client for the backend /ws endpoint.
 *
 * Protocol (see backend/app/api/ws.py): the FIRST message must be {type:"auth", token}
 * (the token is never put in the URL). After {type:"ready"} the client (re)subscribes to its
 * topics. Reconnects automatically with exponential backoff + jitter, resubscribes, and
 * stops (state "unauthorized") if the server rejects the token or it expires.
 */

export type ConnectionState = "idle" | "connecting" | "open" | "reconnecting" | "unauthorized";

export interface RealtimeHandlers {
  onState: (state: ConnectionState) => void;
  onEvent: (topic: string, data: Record<string, unknown>) => void;
  onTopicError: (topic: string | undefined, code: string, message: string) => void;
}

export interface RealtimeOptions {
  url: string;
  getToken: () => string | null;
  handlers: RealtimeHandlers;
  WebSocketImpl?: typeof WebSocket;
  random?: () => number;
  minBackoffMs?: number;
  maxBackoffMs?: number;
  heartbeatMs?: number;
  staleAfterMs?: number;
}

const UNAUTHORIZED_CODES = new Set([4401, 4403]);

export class RealtimeClient {
  private ws: WebSocket | null = null;
  private state: ConnectionState = "idle";
  private topics = new Map<string, number>(); // topic -> refcount
  private ready = false;
  private attempts = 0;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private heartbeat: ReturnType<typeof setInterval> | null = null;
  private lastMessageAt = 0;
  private stopped = true;

  private readonly WS: typeof WebSocket;
  private readonly random: () => number;
  private readonly minBackoff: number;
  private readonly maxBackoff: number;
  private readonly heartbeatMs: number;
  private readonly staleAfterMs: number;

  constructor(private readonly opts: RealtimeOptions) {
    this.WS = opts.WebSocketImpl ?? WebSocket;
    this.random = opts.random ?? Math.random;
    this.minBackoff = opts.minBackoffMs ?? 1000;
    this.maxBackoff = opts.maxBackoffMs ?? 30_000;
    this.heartbeatMs = opts.heartbeatMs ?? 25_000;
    this.staleAfterMs = opts.staleAfterMs ?? 70_000;
  }

  get connection(): ConnectionState {
    return this.state;
  }

  start(): void {
    if (!this.stopped) return;
    this.stopped = false;
    this.attempts = 0;
    this.connect();
  }

  stop(): void {
    this.stopped = true;
    this.clearTimers();
    this.ready = false;
    const ws = this.ws;
    this.ws = null;
    ws?.close(1000);
    this.setState("idle");
  }

  /** Reference-counted: several components can watch the same topic. */
  subscribe(topic: string): () => void {
    const count = this.topics.get(topic) ?? 0;
    this.topics.set(topic, count + 1);
    if (count === 0) this.send({ type: "subscribe", topics: [topic] });
    let released = false;
    return () => {
      if (released) return;
      released = true;
      this.release(topic);
    };
  }

  private release(topic: string): void {
    const count = this.topics.get(topic) ?? 0;
    if (count <= 1) {
      this.topics.delete(topic);
      this.send({ type: "unsubscribe", topics: [topic] });
    } else {
      this.topics.set(topic, count - 1);
    }
  }

  // ---------------------------------------------------------------- internals
  private setState(next: ConnectionState): void {
    if (next === this.state) return;
    this.state = next;
    this.opts.handlers.onState(next);
  }

  private send(message: object): void {
    if (this.ready && this.ws && this.ws.readyState === this.WS.OPEN) {
      this.ws.send(JSON.stringify(message));
    } // otherwise it is sent when the connection becomes ready (topics are replayed)
  }

  private connect(): void {
    const token = this.opts.getToken();
    if (!token) {
      this.setState("unauthorized");
      return;
    }
    this.setState(this.attempts === 0 ? "connecting" : "reconnecting");
    this.ready = false;
    const ws = new this.WS(this.opts.url);
    this.ws = ws;
    ws.onopen = () => ws.send(JSON.stringify({ type: "auth", token }));
    ws.onmessage = (event) => this.onMessage(event.data);
    ws.onerror = () => {
      /* the close event that follows drives reconnection */
    };
    ws.onclose = (event) => this.onClose(ws, event.code);
  }

  private onMessage(raw: unknown): void {
    this.lastMessageAt = Date.now();
    let message: { type?: string; topic?: string; data?: Record<string, unknown>; code?: string; message?: string };
    try {
      message = JSON.parse(String(raw));
    } catch {
      return;
    }
    switch (message.type) {
      case "ready":
        this.ready = true;
        this.attempts = 0;
        this.setState("open");
        this.startHeartbeat();
        if (this.topics.size > 0) this.send({ type: "subscribe", topics: [...this.topics.keys()] });
        break;
      case "event":
        if (message.topic && message.data) this.opts.handlers.onEvent(message.topic, message.data);
        break;
      case "error":
        this.opts.handlers.onTopicError(message.topic, message.code ?? "error", message.message ?? "");
        break;
      default:
        break; // pong / subscribed / unsubscribed
    }
  }

  private onClose(ws: WebSocket, code: number): void {
    if (ws !== this.ws) return; // a superseded socket
    this.ws = null;
    this.ready = false;
    this.clearTimers();
    if (this.stopped) return;
    if (UNAUTHORIZED_CODES.has(code)) {
      this.stopped = true;
      this.setState("unauthorized");
      return;
    }
    this.setState("reconnecting");
    this.attempts += 1;
    const base = Math.min(this.maxBackoff, this.minBackoff * 2 ** (this.attempts - 1));
    const delay = base * (0.8 + this.random() * 0.4); // +/-20% jitter so clients don't reconnect in lockstep
    this.reconnectTimer = setTimeout(() => this.connect(), delay);
  }

  private startHeartbeat(): void {
    if (this.heartbeat) clearInterval(this.heartbeat);
    this.heartbeat = setInterval(() => {
      if (Date.now() - this.lastMessageAt > this.staleAfterMs) {
        this.ws?.close(4000); // silent connection: force a reconnect
        return;
      }
      this.send({ type: "ping" });
    }, this.heartbeatMs);
  }

  private clearTimers(): void {
    if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
    if (this.heartbeat) clearInterval(this.heartbeat);
    this.reconnectTimer = null;
    this.heartbeat = null;
  }
}

export function defaultWsUrl(): string {
  const scheme = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${scheme}//${window.location.host}/ws`;
}
