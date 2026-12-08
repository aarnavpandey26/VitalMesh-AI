import { useCallback, useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";

import {
  EmptyState,
  ErrorBanner,
  PageLoadingSkeleton,
  RoleRestrictedState,
} from "@/components/shared/StateViews";
import { OperationStatusBadge, RoleBadge } from "@/components/shared/StatusBadges";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useAuth } from "@/context/AuthContext";
import { ApiError, api } from "@/lib/api";
import { formatDateTime } from "@/lib/utils";
import type { AuditLog } from "@/types/api";

export function AuditLogsPage() {
  const { session } = useAuth();
  const [logs, setLogs] = useState<AuditLog[]>([]);
  const [showAllHospitals, setShowAllHospitals] = useState(false);
  const [loading, setLoading] = useState(true);
  const [forbiddenDetail, setForbiddenDetail] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    if (!session) return;
    setLoading(true);
    setError(null);
    setForbiddenDetail(null);
    try {
      const list = await api.getAuditLogs(
        session.access_token,
        session.can_switch_hospitals && showAllHospitals
      );
      setLogs(list);
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) {
        setForbiddenDetail(err.detail);
        setLogs([]);
      } else {
        setError(err instanceof Error ? err.message : "Failed to load audit logs.");
      }
    } finally {
      setLoading(false);
    }
  }, [session, showAllHospitals]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  if (loading && logs.length === 0 && !forbiddenDetail) return <PageLoadingSkeleton />;

  return (
    <div className="space-y-5">
      <div className="flex flex-col justify-between gap-2 sm:flex-row sm:items-center">
        <div>
          <h1 className="text-lg font-semibold tracking-tight text-foreground">
            Governance Audit Logs
          </h1>
          <p className="text-xs text-muted-foreground">
            Immutable session, RBAC authorization, and supply governance trail persisted in SQLite.
          </p>
        </div>
        {!forbiddenDetail && (
          <div className="flex items-center gap-2">
            {session?.can_switch_hospitals && (
              <Button
                variant={showAllHospitals ? "default" : "outline"}
                size="sm"
                onClick={() => setShowAllHospitals((prev) => !prev)}
              >
                {showAllHospitals ? "All 6 Hospitals" : "Network-Wide Logs"}
              </Button>
            )}
            <Button variant="outline" size="sm" onClick={() => void loadData()}>
              <RefreshCw className="h-3.5 w-3.5" />
              Refresh
            </Button>
          </div>
        )}
      </div>

      {forbiddenDetail && session ? (
        <RoleRestrictedState
          title="Audit Logs Restricted to Administrators"
          requiredPermission="audit:read"
          currentRole={session.user.role}
          serverDetail={forbiddenDetail}
        />
      ) : error ? (
        <ErrorBanner message={error} onRetry={() => void loadData()} />
      ) : (
        <Card>
          <CardHeader>
            <CardTitle>Recent Audit Events ({logs.length})</CardTitle>
            <CardDescription>
              Live demo account switches, RBAC denials, and hospital-scope enforcement
            </CardDescription>
          </CardHeader>
          <CardContent className="px-0 pb-2">
            {logs.length === 0 ? (
              <EmptyState
                title="No audit events recorded"
                description="Audit events will appear as accounts switch or perform protected operations."
              />
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Timestamp</TableHead>
                    <TableHead>Hospital</TableHead>
                    <TableHead>Actor &amp; Role</TableHead>
                    <TableHead>Action</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Details</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {logs.map((entry) => (
                    <TableRow key={entry.id}>
                      <TableCell className="whitespace-nowrap font-mono text-[11px] text-muted-foreground tabular-nums">
                        {formatDateTime(entry.created_at)}
                      </TableCell>
                      <TableCell>
                        <Badge variant="outline">{entry.hospital_code ?? "NETWORK"}</Badge>
                      </TableCell>
                      <TableCell>
                        <p className="text-xs font-medium text-foreground">{entry.actor_email}</p>
                        <div className="mt-0.5">
                          <RoleBadge role={entry.actor_role} />
                        </div>
                      </TableCell>
                      <TableCell>
                        <span className="font-mono text-[11px] font-semibold text-foreground">
                          {entry.action}
                        </span>
                        <p className="font-mono text-[10px] text-muted-foreground">
                          {entry.resource_type} · {entry.resource_id}
                        </p>
                      </TableCell>
                      <TableCell>
                        <OperationStatusBadge status={entry.status} />
                      </TableCell>
                      <TableCell className="max-w-md text-xs text-muted-foreground">
                        {entry.details}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  );
}
