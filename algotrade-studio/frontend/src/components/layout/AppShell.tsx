import { useEffect, useState } from "react";
import { Navigate, Outlet, useLocation } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { LogOut, Menu, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ConnectionPills } from "@/components/layout/ConnectionPills";
import { navFor } from "@/components/layout/nav";
import { Sidebar } from "@/components/layout/Sidebar";
import { api } from "@/lib/api";
import { useAuth } from "@/stores/auth";
import { useRealtimeLifecycle, useTopics } from "@/stores/realtime";

export function AppShell() {
  const token = useAuth((s) => s.token);
  const user = useAuth((s) => s.user);
  const clear = useAuth((s) => s.clear);
  const location = useLocation();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  useRealtimeLifecycle();
  // Always-on status feed: the header pills and every page read the same fresh values, instead of
  // a snapshot frozen at whichever page last subscribed.
  useTopics(["system.status", "stream.status"]);

  useEffect(() => setOpen(false), [location.pathname]);
  useEffect(() => {
    const item = navFor(location.pathname);
    document.title = `${item?.label ?? "AlgoTrade Studio"} · AlgoTrade Studio`;
  }, [location.pathname]);

  if (!token) return <Navigate to="/login" replace state={{ from: location.pathname }} />;

  const signOut = async () => {
    try {
      await api("/api/auth/logout", { method: "POST" });
    } catch {
      /* signing out locally regardless */
    }
    queryClient.clear();
    clear();
  };

  return (
    <div className="flex h-full">
      <aside className="hidden w-60 shrink-0 border-r bg-card lg:block">
        <Sidebar />
      </aside>

      {open && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <button aria-label="Close menu" className="absolute inset-0 bg-black/70" onClick={() => setOpen(false)} />
          <aside className="absolute inset-y-0 left-0 w-64 border-r bg-card">
            <Button variant="ghost" size="icon" className="absolute top-2 right-2" onClick={() => setOpen(false)} aria-label="Close menu">
              <X />
            </Button>
            <Sidebar onNavigate={() => setOpen(false)} />
          </aside>
        </div>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex flex-wrap items-center justify-between gap-2 border-b bg-card/60 px-3 py-2 backdrop-blur lg:px-6">
          <div className="flex items-center gap-2">
            <Button variant="ghost" size="icon" className="lg:hidden" onClick={() => setOpen(true)} aria-label="Open menu">
              <Menu />
            </Button>
            <ConnectionPills />
          </div>
          <div className="flex items-center gap-2 text-xs">
            <span className="text-muted-foreground">{user?.username}</span>
            <Button variant="ghost" size="sm" onClick={() => void signOut()}>
              <LogOut /> Sign out
            </Button>
          </div>
        </header>
        <main className="min-h-0 flex-1 overflow-auto p-3 lg:p-6">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
