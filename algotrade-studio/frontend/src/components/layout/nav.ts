import {
  Activity, BarChart3, Bell, Bot, Briefcase, FlaskConical, History, KeyRound, LayoutDashboard, Library,
  ListOrdered, ScrollText, Settings, ShieldAlert, Wrench, Wallet, type LucideIcon,
} from "lucide-react";

export interface NavItem {
  path: string;
  label: string;
  icon: LucideIcon;
  group: "Trading" | "Strategies" | "Execution" | "Insights" | "System";
  /** Phase in which the page becomes functional. Undefined = working now. */
  phase?: number;
}

export const NAV: NavItem[] = [
  { path: "/", label: "Overview", icon: LayoutDashboard, group: "Trading" },
  { path: "/live-market", label: "Live Market", icon: Activity, group: "Trading" },
  { path: "/open-positions", label: "Open Positions", icon: Briefcase, group: "Trading", phase: 5 },
  { path: "/orders", label: "Orders", icon: ListOrdered, group: "Trading", phase: 5 },
  { path: "/trade-history", label: "Trade History", icon: History, group: "Trading", phase: 5 },
  { path: "/strategy-library", label: "Strategy Library", icon: Library, group: "Strategies", phase: 2 },
  { path: "/strategy-builder", label: "Strategy Builder", icon: Wrench, group: "Strategies", phase: 3 },
  { path: "/backtesting", label: "Backtesting", icon: FlaskConical, group: "Strategies", phase: 4 },
  { path: "/paper-trading", label: "Paper Trading", icon: Wallet, group: "Execution", phase: 5 },
  { path: "/automated-trading", label: "Automated Trading", icon: Bot, group: "Execution", phase: 5 },
  { path: "/risk-management", label: "Risk Management", icon: ShieldAlert, group: "Execution", phase: 8 },
  { path: "/analytics", label: "Analytics", icon: BarChart3, group: "Insights", phase: 4 },
  { path: "/notifications", label: "Notifications", icon: Bell, group: "Insights", phase: 6 },
  { path: "/api-configuration", label: "API Configuration", icon: KeyRound, group: "System" },
  { path: "/system-logs", label: "System Logs", icon: ScrollText, group: "System" },
  { path: "/settings", label: "Settings", icon: Settings, group: "System" },
];

export const GROUPS = ["Trading", "Strategies", "Execution", "Insights", "System"] as const;

export function navFor(pathname: string): NavItem | undefined {
  return NAV.find((n) => (n.path === "/" ? pathname === "/" : pathname.startsWith(n.path)));
}
