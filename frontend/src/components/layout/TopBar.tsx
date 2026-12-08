import { useState } from "react";
import { Globe, Menu, Moon, PanelLeftClose, PanelLeftOpen, RotateCcw, Sun } from "lucide-react";

import { GlobalSearch } from "@/components/layout/GlobalSearch";
import { NotificationCentre } from "@/components/layout/NotificationCentre";
import { RoleBadge } from "@/components/shared/StatusBadges";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { useAuth } from "@/context/AuthContext";
import { useTheme } from "@/context/ThemeContext";
import { api } from "@/lib/api";
import { formatRoleLabel } from "@/lib/utils";

interface TopBarProps {
  collapsed: boolean;
  onToggleCollapse: () => void;
  onOpenMobile: () => void;
}

export function TopBar({ collapsed, onToggleCollapse, onOpenMobile }: TopBarProps) {
  const {
    demoAccounts,
    session,
    assignedHospitals,
    assignedDepartment,
    isSwitching,
    hasPermission,
    switchAccount,
    switchNetworkHospital,
  } = useAuth();
  const { theme, toggleTheme } = useTheme();
  const [resetting, setResetting] = useState(false);

  const canResetDemo = Boolean(session?.is_demo_session && hasPermission("audit:read"));

  const handleResetDemo = async () => {
    if (!session || resetting) return;
    const confirmed = window.confirm(
      "Reset Simulated Demo Data? This restores the deterministic 6-hospital demo dataset (only simulated demo records are affected)."
    );
    if (!confirmed) return;
    setResetting(true);
    try {
      await api.resetDemoData(session.access_token);
      window.location.reload();
    } catch {
      setResetting(false);
    }
  };

  return (
    <header className="sticky top-0 z-30 flex h-14 items-center justify-between gap-3 border-b border-border bg-card px-4 lg:px-6">
      <div className="flex min-w-0 flex-1 items-center gap-2.5">
        {/* Mobile menu button */}
        <button
          type="button"
          onClick={onOpenMobile}
          aria-label="Open navigation menu"
          className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-input bg-card text-muted-foreground hover:bg-muted hover:text-foreground lg:hidden"
        >
          <Menu className="h-4 w-4" />
        </button>

        {/* Desktop sidebar collapse toggle */}
        <button
          type="button"
          onClick={onToggleCollapse}
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          className="hidden h-8 w-8 shrink-0 items-center justify-center rounded-md border border-input bg-card text-muted-foreground hover:bg-muted hover:text-foreground lg:flex"
        >
          {collapsed ? (
            <PanelLeftOpen className="h-4 w-4" />
          ) : (
            <PanelLeftClose className="h-4 w-4" />
          )}
        </button>

        {/* Live backend Global Search */}
        <GlobalSearch />
      </div>

      <div className="flex shrink-0 items-center gap-2">
        {/* Active hospital / department scope (dropdown ONLY if user has >1 assigned hospital) */}
        {session && assignedHospitals.length > 1 ? (
          <div className="hidden items-center gap-1.5 xl:flex">
            <Globe className="h-3.5 w-3.5 text-primary" />
            <Select
              value={String(session.active_hospital.id)}
              onValueChange={(val) => void switchNetworkHospital(Number(val))}
              disabled={isSwitching}
            >
              <SelectTrigger className="w-[180px]" aria-label="Assigned hospital scope">
                <SelectValue placeholder="Hospital scope" />
              </SelectTrigger>
              <SelectContent>
                <SelectGroup>
                  <SelectLabel>Assigned Hospitals</SelectLabel>
                  {assignedHospitals.map((h) => (
                    <SelectItem key={h.id} value={String(h.id)}>
                      {h.code} · {h.city}
                    </SelectItem>
                  ))}
                </SelectGroup>
              </SelectContent>
            </Select>
          </div>
        ) : session ? (
          <div
            className="hidden items-center gap-1.5 rounded-md border border-border bg-muted/40 px-2.5 py-1 text-xs text-foreground xl:flex"
            title={`Assigned hospital: ${session.active_hospital.name}`}
          >
            <span className="font-mono font-semibold text-primary">
              {session.active_hospital.code}
            </span>
            <span className="text-muted-foreground">·</span>
            <span>{assignedDepartment ? assignedDepartment.code : "All Depts"}</span>
          </div>
        ) : null}

        {/* Demo Mode Account Switcher (isolated to demo sessions) */}
        {session && demoAccounts.length > 0 && (
          <div className="flex items-center gap-2">
            {session.is_demo_session && (
              <span className="hidden rounded border border-amber-500/40 bg-amber-500/10 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-amber-700 dark:text-amber-300 sm:inline-block">
                Demo Mode
              </span>
            )}
            <Select
              value={String(session.user.id)}
              onValueChange={(val) => void switchAccount(Number(val))}
              disabled={isSwitching}
            >
              <SelectTrigger
                className="w-[190px] sm:w-[255px]"
                aria-label="Hospital account switcher"
              >
                <SelectValue placeholder="Select hospital account" />
              </SelectTrigger>
              <SelectContent>
                <SelectGroup>
                  <SelectLabel>Demo Accounts (Simulated)</SelectLabel>
                  {demoAccounts.map((acct) => (
                    <SelectItem key={acct.id} value={String(acct.id)}>
                      <span className="font-medium">{acct.hospital?.code ?? "UNASSIGNED"}</span>
                      <span className="mx-1 text-muted-foreground">·</span>
                      <span>{acct.full_name}</span>
                      <span className="ml-1 text-muted-foreground">
                        ({formatRoleLabel(acct.role)}
                        {acct.assigned_department ? ` · ${acct.assigned_department.code}` : ""})
                      </span>
                    </SelectItem>
                  ))}
                </SelectGroup>
              </SelectContent>
            </Select>
            <div className="hidden md:block">
              <RoleBadge role={session.user.role} />
            </div>
          </div>
        )}

        {/* Authorized Simulated Demo Reset (Admins only) */}
        {canResetDemo && (
          <button
            type="button"
            onClick={() => void handleResetDemo()}
            disabled={resetting}
            aria-label="Reset simulated demo data"
            title="Reset simulated demo data to deterministic baseline (Admin only)"
            className="hidden h-8 items-center gap-1.5 rounded-md border border-input bg-card px-2.5 text-[11px] font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-50 lg:inline-flex"
          >
            <RotateCcw className={`h-3.5 w-3.5 ${resetting ? "animate-spin" : ""}`} />
            <span>{resetting ? "Resetting..." : "Reset Demo"}</span>
          </button>
        )}

        {/* Notification Centre */}
        <NotificationCentre />

        {/* Dark / Light Mode Toggle */}
        <button
          type="button"
          onClick={toggleTheme}
          aria-label={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
          title={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
          className="flex h-8 w-8 items-center justify-center rounded-md border border-input bg-card text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
        >
          {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
        </button>
      </div>
    </header>
  );
}
