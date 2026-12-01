import { NavLink } from "react-router-dom";
import { LineChart } from "lucide-react";
import { GROUPS, NAV } from "@/components/layout/nav";
import { cn } from "@/lib/utils";

export function Sidebar({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <nav aria-label="Main" className="flex h-full flex-col gap-4 overflow-y-auto p-3">
      <div className="flex items-center gap-2 px-2 py-1">
        <span className="flex size-7 items-center justify-center rounded-md bg-primary/15 text-primary">
          <LineChart className="size-4" />
        </span>
        <div className="leading-tight">
          <div className="text-sm font-semibold">AlgoTrade Studio</div>
          <div className="text-[10px] tracking-wide text-muted-foreground uppercase">Local · Paper-first</div>
        </div>
      </div>
      {GROUPS.map((group) => (
        <div key={group}>
          <div className="px-2 pb-1 text-[10px] font-semibold tracking-wider text-muted-foreground uppercase">{group}</div>
          <ul className="flex flex-col gap-0.5">
            {NAV.filter((n) => n.group === group).map((item) => (
              <li key={item.path}>
                <NavLink
                  to={item.path}
                  end={item.path === "/"}
                  onClick={onNavigate}
                  className={({ isActive }) =>
                    cn(
                      "flex items-center gap-2.5 rounded-md px-2 py-1.5 text-[13px] transition-colors",
                      isActive ? "bg-accent text-foreground" : "text-muted-foreground hover:bg-accent/50 hover:text-foreground",
                    )
                  }
                >
                  <item.icon className="size-4 shrink-0" aria-hidden />
                  <span className="flex-1 truncate">{item.label}</span>
                  {item.phase && (
                    <span className="rounded border px-1 text-[10px] text-muted-foreground" title={`Becomes functional in Phase ${item.phase}`}>
                      P{item.phase}
                    </span>
                  )}
                </NavLink>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </nav>
  );
}
