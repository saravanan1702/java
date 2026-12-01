import { useEffect } from "react";
import { create } from "zustand";
import { RealtimeClient, defaultWsUrl, type ConnectionState } from "@/lib/ws";
import { useAuth } from "@/stores/auth";
import type { LiveQuote, LiveTrade, StreamStatus, SystemStatus } from "@/lib/types";

interface RealtimeState {
  connection: ConnectionState;
  systemStatus: SystemStatus | null;
  streamStatus: StreamStatus | null;
  quotes: Record<string, LiveQuote>;
  trades: Record<string, LiveTrade>;
  topicErrors: Record<string, { code: string; message: string }>;
}

export const useRealtime = create<RealtimeState>(() => ({
  connection: "idle",
  systemStatus: null,
  streamStatus: null,
  quotes: {},
  trades: {},
  topicErrors: {},
}));

let client: RealtimeClient | null = null;

function ensureClient(): RealtimeClient {
  if (client) return client;
  client = new RealtimeClient({
    url: defaultWsUrl(),
    getToken: () => useAuth.getState().token,
    handlers: {
      onState: (connection) => {
        useRealtime.setState({ connection });
        if (connection === "unauthorized") useAuth.getState().clear();
      },
      onEvent: (topic, data) => {
        const receivedAt = Date.now();
        if (topic === "system.status") useRealtime.setState({ systemStatus: data as unknown as SystemStatus });
        else if (topic === "stream.status") useRealtime.setState({ streamStatus: data as unknown as StreamStatus });
        else if (topic.startsWith("quote:")) {
          const quote = { ...(data as unknown as LiveQuote), receivedAt };
          useRealtime.setState((s) => ({ quotes: { ...s.quotes, [quote.symbol]: quote } }));
        } else if (topic.startsWith("trade:")) {
          const trade = { ...(data as unknown as LiveTrade), receivedAt };
          useRealtime.setState((s) => ({ trades: { ...s.trades, [trade.symbol]: trade } }));
        }
      },
      onTopicError: (topic, code, message) => {
        if (topic) useRealtime.setState((s) => ({ topicErrors: { ...s.topicErrors, [topic]: { code, message } } }));
      },
    },
  });
  return client;
}

/** Connects while the user is signed in; disconnects on sign-out. Mount once in the app shell. */
export function useRealtimeLifecycle(): void {
  const token = useAuth((s) => s.token);
  useEffect(() => {
    if (!token) return;
    const c = ensureClient();
    c.start();
    return () => {
      c.stop();
      client = null;
      useRealtime.setState({ connection: "idle", systemStatus: null, streamStatus: null, quotes: {}, trades: {}, topicErrors: {} });
    };
  }, [token]);
}

/** Subscribe to topics for the lifetime of the calling component. */
export function useTopics(topics: string[]): void {
  const key = topics.join("|");
  useEffect(() => {
    if (!key) return;
    const c = ensureClient();
    useRealtime.setState((s) => {
      const errors = { ...s.topicErrors };
      for (const t of key.split("|")) delete errors[t];
      return { topicErrors: errors };
    });
    const releases = key.split("|").map((t) => c.subscribe(t));
    return () => releases.forEach((release) => release());
  }, [key]);
}
