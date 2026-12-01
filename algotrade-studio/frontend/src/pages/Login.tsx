import { useState, type FormEvent } from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { LineChart, ShieldCheck } from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input, Label } from "@/components/ui/input";
import { api, ApiError } from "@/lib/api";
import type { AuthStatus, TokenResponse } from "@/lib/types";
import { useAuth } from "@/stores/auth";

/** Mirrors the server's rule (12+ chars, 3 of 4 character classes). The server is authoritative. */
export function passwordProblem(password: string): string | null {
  if (password.length < 12) return "Use at least 12 characters.";
  const classes = [/[a-z]/, /[A-Z]/, /\d/, /[^A-Za-z0-9]/].filter((r) => r.test(password)).length;
  if (classes < 3) return "Mix at least three of: lowercase, uppercase, digits, symbols.";
  return null;
}

export default function LoginPage() {
  const token = useAuth((s) => s.token);
  const setSession = useAuth((s) => s.setSession);
  const navigate = useNavigate();
  const location = useLocation();
  const from = (location.state as { from?: string } | null)?.from ?? "/";

  const status = useQuery({
    queryKey: ["auth-status"],
    queryFn: () => api<AuthStatus>("/api/auth/status", { auth: false }),
    retry: false,
  });
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (token) return <Navigate to={from} replace />;
  const setup = status.data?.setup_required === true;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    if (setup) {
      const problem = passwordProblem(password);
      if (problem) return setError(problem);
      if (password !== confirm) return setError("Passwords do not match.");
    }
    setBusy(true);
    try {
      const response = await api<TokenResponse>(setup ? "/api/auth/register" : "/api/auth/login", {
        method: "POST",
        auth: false,
        body: { username, password },
      });
      setSession(response);
      navigate(from, { replace: true });
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.code === "rate_limited" || err.code === "account_locked"
            ? `${err.message}${err.retryAfter ? ` (try again in ${err.retryAfter}s)` : ""}`
            : err.message
          : "Unexpected error",
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-full items-center justify-center p-4">
      <Card className="w-full max-w-sm p-6">
        <div className="mb-5 flex items-center gap-2">
          <span className="flex size-9 items-center justify-center rounded-md bg-primary/15 text-primary">
            <LineChart className="size-5" />
          </span>
          <div>
            <h1 className="text-base font-semibold">AlgoTrade Studio</h1>
            <p className="text-xs text-muted-foreground">{setup ? "Create your local account" : "Sign in"}</p>
          </div>
        </div>

        {status.isError ? (
          <Alert variant="destructive">
            <AlertDescription>
              {status.error instanceof ApiError ? status.error.message : "Cannot reach the backend."} Start it with{" "}
              <code className="text-foreground">scripts/dev</code> and reload.
            </AlertDescription>
          </Alert>
        ) : (
          <form onSubmit={(e) => void submit(e)} className="flex flex-col gap-3">
            {setup && (
              <Alert variant="info">
                <ShieldCheck />
                <AlertDescription>
                  First run: this account administers this installation. Further sign-ups are closed unless you enable them on the server.
                </AlertDescription>
              </Alert>
            )}
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="username">Username</Label>
              <Input id="username" autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} required minLength={setup ? 3 : 1} maxLength={64} autoFocus />
            </div>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="password">Password</Label>
              <Input id="password" type="password" autoComplete={setup ? "new-password" : "current-password"} value={password} onChange={(e) => setPassword(e.target.value)} required />
              {setup && <p className="text-[11px] text-muted-foreground">At least 12 characters, mixing three of: lower, upper, digits, symbols.</p>}
            </div>
            {setup && (
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="confirm">Confirm password</Label>
                <Input id="confirm" type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} required />
              </div>
            )}
            {error && (
              <Alert variant="destructive">
                <AlertDescription className="text-foreground">{error}</AlertDescription>
              </Alert>
            )}
            <Button type="submit" loading={busy || status.isPending} disabled={status.isPending}>
              {setup ? "Create account" : "Sign in"}
            </Button>
          </form>
        )}
      </Card>
    </div>
  );
}
