import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, ApiError } from "@/lib/api";
import type {
  AppLogLine, AuditLogPage, BarSeries, Credential, CredentialMode, CredentialSpec, Instrument,
  MarketSessionResponse, MarketSupport, ProvidersOverview, SystemStatus, User, VerifyResult,
} from "@/lib/types";

const retryUnlessClientError = (count: number, error: unknown) =>
  !(error instanceof ApiError && error.status >= 400 && error.status < 500) && count < 2;

export const useSystemStatus = (enabled = true) =>
  useQuery({
    queryKey: ["system-status"],
    queryFn: ({ signal }) => api<SystemStatus>("/api/system/status", { signal }),
    refetchInterval: 15_000,
    enabled,
    retry: retryUnlessClientError,
  });

export const useMe = () => useQuery({ queryKey: ["me"], queryFn: () => api<User>("/api/auth/me") });

export const useProviders = () =>
  useQuery({ queryKey: ["providers"], queryFn: () => api<ProvidersOverview>("/api/market/providers") });

export const useMarkets = () =>
  useQuery({ queryKey: ["markets"], queryFn: () => api<MarketSupport[]>("/api/market/markets") });

export const useMarketSession = () =>
  useQuery({
    queryKey: ["market-session"],
    queryFn: () => api<MarketSessionResponse>("/api/market/session"),
    refetchInterval: 60_000,
  });

export const useCredentials = () =>
  useQuery({ queryKey: ["credentials"], queryFn: () => api<Credential[]>("/api/credentials") });

export const useCredentialSpecs = () =>
  useQuery({ queryKey: ["credential-specs"], queryFn: () => api<CredentialSpec[]>("/api/credentials/specs"), staleTime: Infinity });

export interface BarsParams {
  symbol: string;
  timeframe: string;
  start: string;
  feed: string;
}
export const useBars = (params: BarsParams | null) =>
  useQuery({
    queryKey: ["bars", params],
    queryFn: ({ signal }) =>
      api<BarSeries>("/api/market/bars", {
        signal,
        query: { symbol: params!.symbol, timeframe: params!.timeframe, start: params!.start, feed: params!.feed },
      }),
    enabled: params !== null,
    placeholderData: keepPreviousData,
    retry: retryUnlessClientError,
    staleTime: 30_000,
  });

export const useInstrument = (symbol: string | null) =>
  useQuery({
    queryKey: ["instrument", symbol],
    queryFn: () => api<Instrument>(`/api/market/instruments/${encodeURIComponent(symbol!)}`),
    enabled: !!symbol,
    staleTime: 3_600_000,
    retry: false,
  });

export const useInstrumentSearch = (q: string) =>
  useQuery({
    queryKey: ["instrument-search", q],
    queryFn: ({ signal }) => api<Instrument[]>("/api/market/instruments/search", { signal, query: { q, limit: 8 } }),
    enabled: q.trim().length >= 1,
    staleTime: 300_000,
    retry: false,
  });

export const useAuditLogs = (params: { limit: number; offset: number; action?: string }) =>
  useQuery({
    queryKey: ["audit-logs", params],
    queryFn: () => api<AuditLogPage>("/api/system/audit-logs", { query: params }),
    placeholderData: keepPreviousData,
  });

export const useAppLogs = (level: string) =>
  useQuery({
    queryKey: ["app-logs", level],
    queryFn: () => api<{ items: AppLogLine[] }>("/api/system/logs", { query: { level, limit: 300 } }),
    refetchInterval: 10_000,
  });

// ------------------------------------------------------------------------- mutations
function useCredentialInvalidation() {
  const qc = useQueryClient();
  return () => {
    void qc.invalidateQueries({ queryKey: ["credentials"] });
    void qc.invalidateQueries({ queryKey: ["providers"] });
    void qc.invalidateQueries({ queryKey: ["system-status"] });
    void qc.invalidateQueries({ queryKey: ["bars"] });
  };
}

export function useSaveCredential() {
  const invalidate = useCredentialInvalidation();
  return useMutation({
    mutationFn: (v: { provider: string; mode: CredentialMode; api_key: string; api_secret?: string; label?: string }) =>
      api<Credential>(`/api/credentials/${v.provider}/${v.mode}`, {
        method: "PUT",
        body: { api_key: v.api_key, api_secret: v.api_secret || undefined, label: v.label || undefined },
      }),
    onSuccess: (cred) => {
      invalidate();
      toast.success(`${cred.provider} ${cred.mode} credentials saved`, { description: "Stored encrypted. Verify them next." });
    },
    onError: (e: ApiError) => toast.error("Could not save credentials", { description: e.message }),
  });
}

export function useDeleteCredential() {
  const invalidate = useCredentialInvalidation();
  return useMutation({
    mutationFn: (v: { provider: string; mode: CredentialMode }) =>
      api<void>(`/api/credentials/${v.provider}/${v.mode}`, { method: "DELETE" }),
    onSuccess: (_d, v) => {
      invalidate();
      toast.success(`${v.provider} ${v.mode} credentials deleted`);
    },
    onError: (e: ApiError) => toast.error("Could not delete credentials", { description: e.message }),
  });
}

export function useVerifyCredential() {
  const invalidate = useCredentialInvalidation();
  return useMutation({
    mutationFn: (v: { provider: string; mode: CredentialMode }) =>
      api<VerifyResult>(`/api/credentials/${v.provider}/${v.mode}/verify`, { method: "POST" }),
    onSuccess: invalidate,
    onError: (e: ApiError) => toast.error("Verification request failed", { description: e.message }),
  });
}
