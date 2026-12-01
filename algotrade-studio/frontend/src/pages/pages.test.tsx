import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { ErrorState, StatCard, explainError } from "@/components/states";
import { NAV } from "@/components/layout/nav";
import { ApiError } from "@/lib/api";
import { passwordProblem } from "@/pages/Login";
import { PhasePlaceholder } from "@/pages/Placeholder";
import * as Phase from "@/pages/phases";

describe("passwordProblem (mirrors the server rule)", () => {
  it("rejects short and low-variety passwords", () => {
    expect(passwordProblem("Short1!")).toMatch(/12 characters/);
    expect(passwordProblem("alllowercaseletters")).toMatch(/three of/);
    expect(passwordProblem("1234567890123456")).toMatch(/three of/);
  });
  it("accepts a strong one", () => {
    expect(passwordProblem("Correct-Horse-9-Battery")).toBeNull();
  });
});

describe("explainError", () => {
  it("tells the user what to do for each provider failure", () => {
    expect(explainError(new ApiError(503, "provider_not_configured", "x")).title).toMatch(/Connect a market data provider/);
    expect(explainError(new ApiError(502, "provider_auth_failed", "bad key")).body).toMatch(/Re-enter/);
    expect(explainError(new ApiError(502, "provider_permission_denied", "plan says no")).body).toBe("plan says no");
    expect(explainError(new ApiError(0, "network_error", "down")).title).toMatch(/Cannot reach/);
    expect(explainError(new ApiError(429, "rate_limited", "slow", undefined, 9)).body).toMatch(/9s/);
    expect(explainError(new ApiError(404, "symbol_not_found", "nope")).title).toMatch(/not found/i);
  });
  it("falls back gracefully for unknown errors", () => {
    expect(explainError(new Error("boom")).body).toBe("boom");
    expect(explainError("weird").title).toMatch(/went wrong/);
    expect(explainError(new ApiError(500, "something_new", "Odd")).body).toMatch(/something_new/);
  });
});

describe("components", () => {
  it("ErrorState for an unconfigured provider links to API Configuration", () => {
    render(
      <MemoryRouter>
        <ErrorState error={new ApiError(503, "provider_not_configured", "none")} />
      </MemoryRouter>,
    );
    expect(screen.getByRole("link", { name: /API Configuration/i })).toHaveAttribute("href", "/api-configuration");
  });

  it("StatCard never invents a value: it renders exactly what it is given", () => {
    render(<StatCard label="Win rate" value="—" caption="Needs closed trades" />);
    expect(screen.getByText("Win rate")).toBeInTheDocument();
    expect(screen.getByText("—")).toBeInTheDocument();
  });

  it("a placeholder page has no controls and states its phase", () => {
    render(<PhasePlaceholder title="Backtesting" phase={4} summary="s" will={["a", "b"]} ready={["c"]} />);
    expect(screen.getByText(/Planned · Phase 4/)).toBeInTheDocument();
    expect(screen.queryAllByRole("button")).toHaveLength(0); // no decorative buttons
  });

  it("every not-yet-built page in the navigation has a matching placeholder", () => {
    const planned = NAV.filter((n) => n.phase !== undefined);
    const placeholders = [
      Phase.StrategyLibraryPage, Phase.StrategyBuilderPage, Phase.BacktestingPage, Phase.PaperTradingPage,
      Phase.AutomatedTradingPage, Phase.OpenPositionsPage, Phase.OrdersPage, Phase.TradeHistoryPage,
      Phase.AnalyticsPage, Phase.RiskManagementPage, Phase.NotificationsPage,
    ];
    expect(planned).toHaveLength(placeholders.length);
    for (const Page of placeholders) {
      const { unmount } = render(<Page />);
      expect(screen.getByText(/Planned · Phase \d/)).toBeInTheDocument();
      expect(screen.queryAllByRole("button")).toHaveLength(0);
      unmount();
    }
  });

  it("the navigation covers all 16 required pages exactly once", () => {
    expect(NAV).toHaveLength(16);
    expect(new Set(NAV.map((n) => n.path)).size).toBe(16);
    expect(NAV.map((n) => n.label).sort()).toEqual(
      ["Analytics", "API Configuration", "Automated Trading", "Backtesting", "Live Market", "Notifications", "Open Positions", "Orders", "Overview", "Paper Trading", "Risk Management", "Settings", "Strategy Builder", "Strategy Library", "System Logs", "Trade History"].sort(),
    );
  });
});
