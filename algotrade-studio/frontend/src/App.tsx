import { Component, lazy, Suspense, type ErrorInfo, type ReactNode } from "react";
import { createBrowserRouter, Link, RouterProvider } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Toaster } from "@/components/ui/sonner";
import { AppShell } from "@/components/layout/AppShell";
import { EmptyState } from "@/components/states";
import LoginPage from "@/pages/Login";
import OverviewPage from "@/pages/Overview";
import * as Phase from "@/pages/phases";

// The chart library is the heaviest dependency: load it only when Live Market is opened.
const LiveMarketPage = lazy(() => import("@/pages/LiveMarket"));
const ApiConfigurationPage = lazy(() => import("@/pages/ApiConfiguration"));
const SystemLogsPage = lazy(() => import("@/pages/SystemLogs"));
const SettingsPage = lazy(() => import("@/pages/Settings"));

const queryClient = new QueryClient({
  defaultOptions: { queries: { refetchOnWindowFocus: false, staleTime: 10_000 } },
});

class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) {
    return { error };
  }
  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("UI crashed", error, info.componentStack);
  }
  render() {
    if (!this.state.error) return this.props.children;
    return (
      <EmptyState title="This page crashed" className="min-h-64" action={<Button onClick={() => window.location.reload()}>Reload</Button>}>
        {this.state.error.message}
      </EmptyState>
    );
  }
}

const page = (node: ReactNode) => (
  <ErrorBoundary>
    <Suspense fallback={<Skeleton className="h-64" />}>{node}</Suspense>
  </ErrorBoundary>
);

const router = createBrowserRouter([
  { path: "/login", element: <LoginPage /> },
  {
    path: "/",
    element: <AppShell />,
    children: [
      { index: true, element: page(<OverviewPage />) },
      { path: "live-market", element: page(<LiveMarketPage />) },
      { path: "strategy-library", element: page(<Phase.StrategyLibraryPage />) },
      { path: "strategy-builder", element: page(<Phase.StrategyBuilderPage />) },
      { path: "backtesting", element: page(<Phase.BacktestingPage />) },
      { path: "paper-trading", element: page(<Phase.PaperTradingPage />) },
      { path: "automated-trading", element: page(<Phase.AutomatedTradingPage />) },
      { path: "open-positions", element: page(<Phase.OpenPositionsPage />) },
      { path: "orders", element: page(<Phase.OrdersPage />) },
      { path: "trade-history", element: page(<Phase.TradeHistoryPage />) },
      { path: "analytics", element: page(<Phase.AnalyticsPage />) },
      { path: "risk-management", element: page(<Phase.RiskManagementPage />) },
      { path: "notifications", element: page(<Phase.NotificationsPage />) },
      { path: "api-configuration", element: page(<ApiConfigurationPage />) },
      { path: "system-logs", element: page(<SystemLogsPage />) },
      { path: "settings", element: page(<SettingsPage />) },
      {
        path: "*",
        element: (
          <EmptyState title="Page not found" action={<Button asChild><Link to="/">Back to Overview</Link></Button>}>
            That address does not exist.
          </EmptyState>
        ),
      },
    ],
  },
]);

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
      <Toaster />
    </QueryClientProvider>
  );
}
