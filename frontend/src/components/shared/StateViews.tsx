import type { LucideIcon } from "lucide-react";
import { AlertTriangle, Inbox, Lock, RefreshCw } from "lucide-react";

import { RoleBadge } from "@/components/shared/StatusBadges";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";

export function PageLoadingSkeleton() {
  return (
    <div role="status" aria-label="Loading page content" className="space-y-5">
      <div className="space-y-1.5">
        <Skeleton className="h-5 w-48" />
        <Skeleton className="h-3.5 w-80" />
      </div>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {[1, 2, 3, 4].map((i) => (
          <Card key={i}>
            <CardContent className="space-y-2.5 p-4">
              <Skeleton className="h-3.5 w-24" />
              <Skeleton className="h-6 w-28" />
              <Skeleton className="h-3 w-36" />
            </CardContent>
          </Card>
        ))}
      </div>
      <Card>
        <CardContent className="space-y-3 p-5">
          <Skeleton className="h-4 w-44" />
          <Skeleton className="h-52 w-full" />
        </CardContent>
      </Card>
    </div>
  );
}

export function EmptyState({
  title,
  description,
  icon: Icon = Inbox,
  actionLabel,
  onAction,
}: {
  title: string;
  description: string;
  icon?: LucideIcon;
  actionLabel?: string;
  onAction?: () => void;
}) {
  return (
    <div className="flex flex-col items-center justify-center px-6 py-12 text-center">
      <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-lg border border-border bg-muted text-muted-foreground">
        <Icon className="h-4 w-4" />
      </div>
      <p className="text-sm font-semibold text-foreground">{title}</p>
      <p className="mt-1 max-w-sm text-xs text-muted-foreground">{description}</p>
      {actionLabel && onAction && (
        <Button variant="outline" size="sm" className="mt-4" onClick={onAction}>
          {actionLabel}
        </Button>
      )}
    </div>
  );
}

export function ErrorBanner({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <Card
      role="alert"
      className="border-rose-200 bg-rose-50/70 dark:border-rose-900/70 dark:bg-rose-950/40"
    >
      <CardContent className="flex flex-col items-start justify-between gap-4 p-4 sm:flex-row sm:items-center">
        <div className="flex items-start gap-3">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600 dark:text-rose-400" />
          <div>
            <p className="text-xs font-semibold text-rose-900 dark:text-rose-200">
              Unable to load live backend data
            </p>
            <p className="text-xs text-rose-700 dark:text-rose-300/90">{message}</p>
          </div>
        </div>
        {onRetry && (
          <Button variant="outline" size="sm" onClick={onRetry}>
            <RefreshCw className="h-3.5 w-3.5" />
            Retry
          </Button>
        )}
      </CardContent>
    </Card>
  );
}

export function RoleRestrictedState({
  title,
  requiredPermission,
  currentRole,
  serverDetail,
}: {
  title: string;
  requiredPermission: string;
  currentRole: string;
  serverDetail?: string;
}) {
  return (
    <Card className="border-amber-200 bg-amber-50/40 dark:border-amber-900/70 dark:bg-amber-950/30">
      <CardContent className="flex flex-col items-center justify-center px-6 py-10 text-center">
        <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-lg border border-amber-200 bg-amber-100/70 text-amber-800 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-300">
          <Lock className="h-4 w-4" />
        </div>
        <h3 className="text-sm font-semibold text-foreground">{title}</h3>
        <p className="mt-1 max-w-md text-xs text-muted-foreground">
          {serverDetail ||
            `Your active account does not have the '${requiredPermission}' permission required by the VitalMesh API.`}
        </p>
        <div className="mt-3.5 flex flex-wrap items-center justify-center gap-2 text-xs text-muted-foreground">
          <span>Active Role:</span>
          <RoleBadge role={currentRole} />
          <span className="text-border">|</span>
          <span className="font-mono text-[11px]">Required: {requiredPermission}</span>
        </div>
        <p className="mt-3 text-[11px] text-muted-foreground">
          Switch to a Hospital Admin, Pharmacy Director, or Network Admin account in the top bar
          hospital switcher to access this view.
        </p>
      </CardContent>
    </Card>
  );
}
