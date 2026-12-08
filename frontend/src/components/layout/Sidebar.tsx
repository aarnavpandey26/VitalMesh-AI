import {
  Activity,
  ArrowLeftRight,
  BarChart3,
  Building2,
  ClipboardList,
  Clock,
  LayoutDashboard,
  Lock,
  Network,
  Package,
  Repeat,
  Shuffle,
  TrendingDown,
  X,
} from "lucide-react";
import { NavLink } from "react-router-dom";

import { useAuth } from "@/context/AuthContext";
import { cn } from "@/lib/utils";

interface NavItem {
  to: string;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
  permission?: string;
}

const NAV_SECTIONS: { heading: string; items: NavItem[] }[] = [
  {
    heading: "Workspace",
    items: [
      { to: "/", label: "Overview", icon: LayoutDashboard, permission: "inventory:read" },
    ],
  },
  {
    heading: "Hospital Stock",
    items: [
      { to: "/inventory", label: "My Inventory", icon: Package, permission: "inventory:read" },
      { to: "/departments", label: "Departments", icon: Building2, permission: "hospital:read" },
      {
        to: "/internal-transfers",
        label: "Internal Transfers",
        icon: Shuffle,
        permission: "inventory:read",
      },
    ],
  },
  {
    heading: "Planning & Risk",
    items: [
      {
        to: "/forecasts",
        label: "Stockout Forecasts",
        icon: TrendingDown,
        permission: "inventory:read",
      },
      { to: "/expiry-rescue", label: "Expiry Rescue", icon: Clock, permission: "inventory:read" },
      { to: "/procurement", label: "Procurement", icon: ClipboardList, permission: "suppliers:read" },
    ],
  },
  {
    heading: "Hospital Network",
    items: [
      { to: "/network", label: "Hospital Network", icon: Network, permission: "hospital:read" },
      {
        to: "/exchange",
        label: "Medicine Exchange",
        icon: Repeat,
        permission: "inventory:read",
      },
      {
        to: "/transfers",
        label: "Transfer Requests",
        icon: ArrowLeftRight,
        permission: "transfers:read",
      },
    ],
  },
  {
    heading: "Reports",
    items: [
      {
        to: "/analytics",
        label: "Impact & Simulator",
        icon: BarChart3,
        permission: "inventory:read",
      },
    ],
  },
];

interface SidebarProps {
  collapsed: boolean;
  mobileOpen: boolean;
  onCloseMobile: () => void;
}

export function Sidebar({ collapsed, mobileOpen, onCloseMobile }: SidebarProps) {
  const { session, hasPermission } = useAuth();

  const renderContent = (isCompact: boolean) => (
    <div className="flex h-full flex-col bg-card">
      {/* Brand header */}
      <div
        className={cn(
          "flex h-14 shrink-0 items-center border-b border-border",
          isCompact ? "justify-center px-2" : "justify-between px-4"
        )}
      >
        <div className="flex items-center gap-2.5 overflow-hidden">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-primary text-primary-foreground">
            <Activity className="h-4 w-4" />
          </div>
          {!isCompact && (
            <div className="min-w-0 leading-tight">
              <p className="truncate text-sm font-semibold tracking-tight text-foreground">
                VitalMesh AI
              </p>
              <p className="truncate text-[10px] font-medium text-muted-foreground">
                Clinical Supply Intelligence
              </p>
            </div>
          )}
        </div>
        {mobileOpen && (
          <button
            type="button"
            onClick={onCloseMobile}
            aria-label="Close navigation menu"
            className="flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground lg:hidden"
          >
            <X className="h-4 w-4" />
          </button>
        )}
      </div>

      {/* Navigation groups */}
      <nav className="flex-1 space-y-4 overflow-y-auto px-2.5 py-3.5">
        {NAV_SECTIONS.map((section) => (
          <div key={section.heading}>
            {!isCompact ? (
              <p className="mb-1.5 px-2.5 text-xs font-semibold tracking-wide text-muted-foreground">
                {section.heading}
              </p>
            ) : (
              <div className="mx-auto my-2 h-px w-6 bg-border" />
            )}
            <div className="space-y-0.5">
              {section.items.map((item) => {
                const Icon = item.icon;
                const allowed = !item.permission || hasPermission(item.permission);
                if (!allowed) return null;
                return (
                  <NavLink
                    key={item.to}
                    to={item.to}
                    end={item.to === "/"}
                    onClick={onCloseMobile}
                    title={isCompact ? item.label : undefined}
                      className={({ isActive }) =>
                        cn(
                          "flex items-center rounded-md text-sm font-medium transition-colors",
                          isCompact ? "justify-center p-2" : "justify-between px-2.5 py-2",
                          isActive
                            ? "bg-accent text-accent-foreground"
                            : "text-muted-foreground hover:bg-muted/70 hover:text-foreground"
                        )
                      }
                  >
                    <span className="flex items-center gap-2.5 truncate">
                      <Icon className="h-4 w-4 shrink-0" />
                      {!isCompact && <span className="truncate">{item.label}</span>}
                    </span>
                    {!isCompact && !allowed && (
                      <Lock
                        className="h-3 w-3 shrink-0 text-muted-foreground/70"
                        aria-label="Role restricted"
                      />
                    )}
                  </NavLink>
                );
              })}
            </div>
          </div>
        ))}
      </nav>

      {/* Active facility footer */}
      {session && (
        <div
          className={cn(
            "shrink-0 border-t border-border bg-muted/40",
            isCompact ? "flex justify-center p-2.5" : "p-3.5"
          )}
        >
          {isCompact ? (
            <div
              title={`${session.active_hospital.name} (${session.active_hospital.code})`}
              className="flex h-8 w-8 items-center justify-center rounded-md border border-border bg-card font-mono text-[10px] font-semibold text-primary"
            >
              {session.active_hospital.code.replace("HOSP-", "H")}
            </div>
          ) : (
            <div className="min-w-0">
              <div className="flex items-center justify-between gap-1.5">
                <span className="font-mono text-[10px] font-semibold text-primary">
                  {session.active_hospital.code}
                </span>
                <span className="text-[10px] text-muted-foreground">
                  {session.active_hospital.bed_capacity} beds
                </span>
              </div>
              <p className="mt-0.5 truncate text-xs font-medium text-foreground">
                {session.active_hospital.name}
              </p>
              <p className="truncate text-[11px] text-muted-foreground">
                {session.active_hospital.city}, {session.active_hospital.state}
              </p>
              <p className="mt-1 truncate text-[11px] font-medium text-foreground">
                Scope:{" "}
                {session.assigned_department
                  ? `${session.assigned_department.name} (${session.assigned_department.code})`
                  : "All Departments"}
              </p>
            </div>
          )}
        </div>
      )}
    </div>
  );

  return (
    <>
      {/* Desktop collapsible sidebar */}
      <aside
        className={cn(
          "hidden shrink-0 border-r border-border transition-[width] duration-150 lg:block",
          collapsed ? "w-[64px]" : "w-[240px]"
        )}
      >
        <div className="sticky top-0 h-screen">{renderContent(collapsed)}</div>
      </aside>

      {/* Mobile slide-over drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div
            className="fixed inset-0 bg-slate-950/50"
            onClick={onCloseMobile}
            aria-hidden="true"
          />
          <aside className="relative z-10 h-full w-[256px] border-r border-border shadow-xl">
            {renderContent(false)}
          </aside>
        </div>
      )}
    </>
  );
}
