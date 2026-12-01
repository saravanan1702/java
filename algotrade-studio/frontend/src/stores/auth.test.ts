import { beforeEach, describe, expect, it, vi } from "vitest";

const response = { access_token: "abc", token_type: "bearer" as const, expires_in: 3600, user: { id: 1, username: "trader", is_admin: true, last_login_at: null } };

beforeEach(() => {
  sessionStorage.clear();
  vi.resetModules();
});

describe("auth store", () => {
  it("persists the session in sessionStorage only (never localStorage)", async () => {
    const { useAuth } = await import("@/stores/auth");
    useAuth.getState().setSession(response);
    expect(JSON.parse(sessionStorage.getItem("algotrade.session")!).token).toBe("abc");
    expect(localStorage.getItem("algotrade.session")).toBeNull();
    expect(useAuth.getState().user?.username).toBe("trader");
  });

  it("restores a valid session on load and clears on sign-out", async () => {
    sessionStorage.setItem("algotrade.session", JSON.stringify({ token: "abc", user: response.user, expiresAt: Date.now() + 60_000 }));
    const { useAuth } = await import("@/stores/auth");
    expect(useAuth.getState().token).toBe("abc");
    useAuth.getState().clear();
    expect(useAuth.getState().token).toBeNull();
    expect(sessionStorage.getItem("algotrade.session")).toBeNull();
  });

  it("ignores and removes an expired stored session", async () => {
    sessionStorage.setItem("algotrade.session", JSON.stringify({ token: "old", user: response.user, expiresAt: Date.now() - 1 }));
    const { useAuth } = await import("@/stores/auth");
    expect(useAuth.getState().token).toBeNull();
    expect(sessionStorage.getItem("algotrade.session")).toBeNull();
  });

  it("survives corrupted storage and unavailable storage", async () => {
    sessionStorage.setItem("algotrade.session", "{not json");
    const { useAuth } = await import("@/stores/auth");
    expect(useAuth.getState().token).toBeNull();
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("quota / private mode");
    });
    expect(() => useAuth.getState().setSession(response)).not.toThrow();
    expect(useAuth.getState().token).toBe("abc"); // still works for this page load
  });
});
