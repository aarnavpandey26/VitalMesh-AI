import { useCallback, useEffect, useState } from "react";
import { ArrowRight, CheckCircle2 } from "lucide-react";
import { Link } from "react-router-dom";

import { StatCard } from "@/components/shared/StatCard";
import { EmptyState, ErrorBanner, PageLoadingSkeleton } from "@/components/shared/StateViews";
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
import { api } from "@/lib/api";
import { formatCurrency, formatNumber } from "@/lib/utils";
import type { DashboardOverview } from "@/types/api";

export function OverviewPage() {
  const { session } = useAuth();
  const [data, setData] = useState<DashboardOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadOverview = useCallback(async () => {
    if (!session) return;
    setLoading(true);
    setError(null);
    try {
      const overview = await api.getDashboardOverview(session.access_token);
      setData(overview);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load overview summary.");
    } finally {
      setLoading(false);
    }
  }, [session]);

  useEffect(() => {
    void loadOverview();
  }, [loadOverview]);

  if (loading && !data) return <PageLoadingSkeleton />;
  if (error) return <ErrorBanner message={error} onRetry={() => void loadOverview()} />;
  if (!data) {
    return (
      <EmptyState
        title="No overview data available"
        description="No hospital supply records were returned for the selected facility."
        actionLabel="Reload"
        onAction={() => void loadOverview()}
      />
    );
  }

  const { hospital, kpis, department_health, top_priority_actions, data_freshness } = data;

  return (
    <div className="space-y-6">
      {/* Clean clinical header */}
      <div className="flex flex-col justify-between gap-2 sm:flex-row sm:items-end">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-foreground">
            {hospital.name}
          </h1>
          <p className="mt-0.5 text-sm text-muted-foreground">
            {hospital.code} &middot; {hospital.city}, {hospital.state} &middot; Daily medicine
            supply summary
          </p>
        </div>

        {data_freshness && (
          <p
            className="text-xs text-muted-foreground"
            title={
              data_freshness.incomplete_records_warning ??
              `Last inventory sync: ${data_freshness.last_inventory_update_at ?? "N/A"}`
            }
          >
            Status:{" "}
            <span className="font-medium text-foreground">
              {data_freshness.freshness_status === "FRESH"
                ? "Up to date"
                : data_freshness.freshness_status === "AGING"
                  ? "Aging data"
                  : "Needs update"}
            </span>
            {data_freshness.hours_since_update !== null && (
              <span> ({data_freshness.hours_since_update}h ago)</span>
            )}
            {data_freshness.incomplete_records_warning && (
              <span className="ml-2 text-amber-700 dark:text-amber-300">
                &middot; {data_freshness.incomplete_records_count} incomplete records
              </span>
            )}
          </p>
        )}
      </div>

      {/* Four essential summary metrics */}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Total Inventory Value"
          value={formatCurrency(kpis.total_inventory_value_usd)}
          sublabel={`${formatNumber(kpis.total_inventory_units)} units across ${kpis.active_batches} batches`}
          tone="teal"
        />
        <StatCard
          label="Predicted Shortages"
          value={kpis.predicted_shortages}
          sublabel={`${kpis.critical_shortages} critical priority`}
          tone={kpis.critical_shortages > 0 ? "critical" : "warning"}
        />
        <StatCard
          label="Expiry Risks (≤ 30 Days)"
          value={kpis.expiry_risk_batches}
          sublabel={`${formatCurrency(kpis.expiry_risk_value_usd)} at risk · ${kpis.expired_batches} expired`}
          tone={kpis.expiry_risk_batches > 0 ? "warning" : "default"}
        />
        <StatCard
          label="Pending Requests"
          value={kpis.pending_requests}
          sublabel={`${kpis.pending_transfers} transfers · ${kpis.open_purchase_orders} open orders`}
          tone="default"
        />
      </div>

      {/* Urgent Issues & Recommended Actions */}
      <Card>
        <CardHeader className="pb-3">
          <CardTitle>Urgent Issues &amp; Recommended Actions</CardTitle>
          <CardDescription>
            Highest-priority supply actions ranked by clinical impact and urgency
          </CardDescription>
        </CardHeader>
        <CardContent className="px-0 pb-2">
          {top_priority_actions.length === 0 ? (
            <EmptyState
              icon={CheckCircle2}
              title="No urgent actions required"
              description="All department stock levels, expiry windows, and pending requests are within target."
            />
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Priority</TableHead>
                  <TableHead>Area</TableHead>
                  <TableHead>Issue &amp; Details</TableHead>
                  <TableHead className="text-right">Status</TableHead>
                  <TableHead className="text-right">Next Step</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {top_priority_actions.map((action) => (
                  <TableRow key={action.id}>
                    <TableCell>
                      <Badge
                        variant={
                          action.severity === "CRITICAL"
                            ? "critical"
                            : action.severity === "HIGH"
                              ? "warning"
                              : "info"
                        }
                      >
                        {action.severity === "CRITICAL"
                          ? "Critical"
                          : action.severity === "HIGH"
                            ? "High"
                            : "Medium"}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-muted-foreground">{action.category}</TableCell>
                    <TableCell>
                      <p className="font-medium text-foreground">{action.title}</p>
                      <p className="text-xs text-muted-foreground">{action.subtitle}</p>
                    </TableCell>
                    <TableCell className="text-right font-mono text-sm tabular-nums">
                      {action.metric_label}
                    </TableCell>
                    <TableCell className="text-right">
                      <Button variant="outline" size="sm" asChild>
                        <Link to={action.target_route}>
                          {action.action_label}
                          <ArrowRight className="h-3.5 w-3.5" />
                        </Link>
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      {/* Readable Department Health Table */}
      <Card>
        <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-3">
          <div>
            <CardTitle>Department Stock Health</CardTitle>
            <CardDescription>
              Summary across all {department_health.length} hospital departments. Detailed charts
              are available in{" "}
              <Link to="/analytics" className="font-medium text-primary underline">
                Impact &amp; Simulator
              </Link>
              .
            </CardDescription>
          </div>
          <Button variant="outline" size="sm" asChild>
            <Link to="/departments">
              View Departments
              <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </Button>
        </CardHeader>
        <CardContent className="px-0 pb-2">
          {department_health.length === 0 ? (
            <EmptyState
              title="No departments configured"
              description="Department health metrics are not yet available."
            />
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Department</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead className="text-right">Health Score</TableHead>
                  <TableHead className="text-right">Batches at Risk</TableHead>
                  <TableHead className="text-right">30-Day Usage</TableHead>
                  <TableHead>Score Factors</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {department_health.map((dept) => {
                  const statusVariant =
                    dept.health_status === "OPTIMAL"
                      ? "success"
                      : dept.health_status === "WATCH"
                        ? "warning"
                        : "critical";
                  const statusLabel =
                    dept.health_status === "OPTIMAL"
                      ? "Healthy"
                      : dept.health_status === "WATCH"
                        ? "Watch"
                        : "At Risk";

                  return (
                    <TableRow key={dept.department_id}>
                      <TableCell>
                        <p className="font-medium text-foreground">{dept.department_name}</p>
                        <p className="text-xs text-muted-foreground">{dept.department_code}</p>
                      </TableCell>
                      <TableCell>
                        <Badge variant={statusVariant}>{statusLabel}</Badge>
                      </TableCell>
                      <TableCell className="text-right font-mono font-semibold tabular-nums">
                        {dept.health_score} / 100
                      </TableCell>
                      <TableCell className="text-right font-mono tabular-nums">
                        {dept.at_risk_batches} / {dept.active_batches}
                      </TableCell>
                      <TableCell className="text-right font-mono tabular-nums">
                        {formatNumber(dept.units_consumed_30d)} units
                      </TableCell>
                      <TableCell className="text-xs text-muted-foreground">
                        {dept.score_explanation || "Balanced stock and expiry profile"}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
