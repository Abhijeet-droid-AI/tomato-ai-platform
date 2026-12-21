import { Activity, LayoutDashboard } from "lucide-react";
import Link from "next/link";

import { cn } from "@/lib/utils";

/**
 * Only pages that exist are linked. Milestone 7 adds the remaining sections
 * (Teams, Keys, Budgets, Routing, Providers, Prompts, Evaluations, Traces,
 * Cache, Guardrails, Playground, Refund Agent, Settings) as they are built.
 */
const nav = [
  { href: "/", label: "Overview", icon: LayoutDashboard, available: true },
  { href: "/status", label: "Service status", icon: Activity, available: true },
] as const;

export function Sidebar() {
  return (
    <aside className="flex flex-col border-b bg-card lg:border-b-0 lg:border-r">
      <div className="flex items-center gap-3 px-5 py-5">
        <div
          aria-hidden
          className="flex h-9 w-9 items-center justify-center rounded-md bg-primary text-sm font-semibold text-primary-foreground"
        >
          TN
        </div>
        <div className="leading-tight">
          <div className="text-sm font-semibold">Tomato Nexus</div>
          <div className="text-[11px] text-muted-foreground">Unified Intelligence</div>
        </div>
      </div>
      <nav className="flex gap-1 overflow-x-auto px-3 pb-3 lg:flex-col lg:overflow-visible">
        {nav.map((item) => (
          <Link
            key={item.href}
            href={item.href}
            className={cn(
              "flex items-center gap-2 rounded-md px-3 py-2 text-sm text-muted-foreground transition-colors",
              "hover:bg-muted hover:text-foreground",
            )}
          >
            <item.icon className="h-4 w-4" aria-hidden />
            {item.label}
          </Link>
        ))}
      </nav>
      <div className="mt-auto hidden border-t px-5 py-4 text-[11px] leading-relaxed text-muted-foreground lg:block">
        Milestone 1 · foundation
        <br />
        Dashboards and admin workflows arrive in later milestones.
      </div>
    </aside>
  );
}
