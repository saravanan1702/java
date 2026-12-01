import { create } from "zustand";
import type { TokenResponse, User } from "@/lib/types";

// Token lives in sessionStorage (cleared when the tab closes), never localStorage, and is
// only ever sent to our own backend. Every call is wrapped: storage can be unavailable.
const KEY = "algotrade.session";

interface Stored {
  token: string;
  user: User;
  expiresAt: number;
}

function load(): Stored | null {
  try {
    const raw = sessionStorage.getItem(KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Stored;
    if (!parsed.token || parsed.expiresAt <= Date.now()) {
      sessionStorage.removeItem(KEY);
      return null;
    }
    return parsed;
  } catch {
    return null;
  }
}

function save(value: Stored | null) {
  try {
    if (value) sessionStorage.setItem(KEY, JSON.stringify(value));
    else sessionStorage.removeItem(KEY);
  } catch {
    /* storage unavailable: session lasts until reload */
  }
}

interface AuthState {
  token: string | null;
  user: User | null;
  expiresAt: number | null;
  setSession: (response: TokenResponse) => void;
  clear: () => void;
}

const initial = load();

export const useAuth = create<AuthState>((set) => ({
  token: initial?.token ?? null,
  user: initial?.user ?? null,
  expiresAt: initial?.expiresAt ?? null,
  setSession: (response) => {
    const expiresAt = Date.now() + response.expires_in * 1000;
    save({ token: response.access_token, user: response.user, expiresAt });
    set({ token: response.access_token, user: response.user, expiresAt });
  },
  clear: () => {
    save(null);
    set({ token: null, user: null, expiresAt: null });
  },
}));
