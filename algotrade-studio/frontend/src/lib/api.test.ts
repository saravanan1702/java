import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, buildUrl } from "@/lib/api";
import { useAuth } from "@/stores/auth";

const json = (status: number, body: unknown, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", ...headers } });

const session = { access_token: "tok-123", token_type: "bearer" as const, expires_in: 3600, user: { id: 1, username: "u", is_admin: true, last_login_at: null } };

beforeEach(() => {
  sessionStorage.clear();
  useAuth.getState().clear();
});
afterEach(() => vi.restoreAllMocks());

describe("buildUrl", () => {
  it("skips empty values and encodes the rest", () => {
    expect(buildUrl("/api/x", { a: 1, b: "", c: undefined, d: null, e: "a b&c", f: false })).toBe("/api/x?a=1&e=a+b%26c&f=false");
    expect(buildUrl("/api/x")).toBe("/api/x");
    expect(buildUrl("/api/x", { a: undefined })).toBe("/api/x");
  });
});

describe("api()", () => {
  it("sends the bearer token and JSON body", async () => {
    useAuth.getState().setSession(session);
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(json(200, { ok: true }));
    await api("/api/credentials/alpaca/paper", { method: "PUT", body: { api_key: "k" } });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/credentials/alpaca/paper");
    expect(init.method).toBe("PUT");
    expect((init.headers as Record<string, string>).Authorization).toBe("Bearer tok-123");
    expect((init.headers as Record<string, string>)["Content-Type"]).toBe("application/json");
    expect(init.body).toBe('{"api_key":"k"}');
  });

  it("does not attach credentials to unauthenticated calls", async () => {
    useAuth.getState().setSession(session);
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(json(200, {}));
    await api("/api/auth/login", { method: "POST", body: {}, auth: false });
    expect(((fetchMock.mock.calls[0] as [string, RequestInit])[1].headers as Record<string, string>).Authorization).toBeUndefined();
  });

  it("maps the backend error envelope to ApiError", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(json(503, { error: { code: "provider_not_configured", message: "No credentials", details: [1] } }, { "Retry-After": "7" }));
    const err = await api("/api/market/bars").catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 503, code: "provider_not_configured", message: "No credentials", details: [1], retryAfter: 7 });
  });

  it("copes with non-JSON error bodies", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("<html>Bad gateway</html>", { status: 502 }));
    await expect(api("/api/x")).rejects.toMatchObject({ status: 502, code: "http_502" });
  });

  it("turns network failures into a helpful error", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("Failed to fetch"));
    await expect(api("/api/x")).rejects.toMatchObject({ status: 0, code: "network_error", message: expect.stringContaining("backend") });
  });

  it("propagates aborts untouched so React Query can cancel cleanly", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new DOMException("aborted", "AbortError"));
    await expect(api("/api/x")).rejects.toMatchObject({ name: "AbortError" });
  });

  it("returns undefined for 204", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(null, { status: 204 }));
    await expect(api("/api/auth/logout", { method: "POST" })).resolves.toBeUndefined();
  });

  it("signs the user out when the session is rejected", async () => {
    useAuth.getState().setSession(session);
    vi.spyOn(globalThis, "fetch").mockResolvedValue(json(401, { error: { code: "invalid_token", message: "expired" } }));
    await expect(api("/api/auth/me")).rejects.toBeInstanceOf(ApiError);
    expect(useAuth.getState().token).toBeNull();
    expect(sessionStorage.getItem("algotrade.session")).toBeNull();
  });

  it("does NOT sign out on a wrong password (401 invalid_credentials)", async () => {
    useAuth.getState().setSession(session);
    vi.spyOn(globalThis, "fetch").mockResolvedValue(json(401, { error: { code: "invalid_credentials", message: "bad" } }));
    await expect(api("/api/auth/login", { method: "POST", auth: false })).rejects.toBeInstanceOf(ApiError);
    expect(useAuth.getState().token).toBe("tok-123");
  });
});
