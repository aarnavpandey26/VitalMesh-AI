import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  AlertTriangle,
  ArrowRight,
  Building2,
  CheckCircle2,
  DollarSign,
  HelpCircle,
  Info,
  Layers,
  PackageCheck,
  Search,
  Send,
  ShieldAlert,
  Snowflake,
} from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { ModalShell } from "@/components/shared/ModalShell";
import { StatCard } from "@/components/shared/StatCard";
import { EmptyState, ErrorBanner, PageLoadingSkeleton } from "@/components/shared/StateViews";
import { CriticalityBadge } from "@/components/shared/StatusBadges";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useAuth } from "@/context/AuthContext";
import { useCopilot } from "@/context/CopilotContext";
import { api } from "@/lib/api";
import { formatCurrency, formatNumber, formatShortDate } from "@/lib/utils";
import type { ExpiryRescueItem, ExpiryRescueResponse } from "@/types/api";

type RiskFilter = "ALL" | "CRITICAL" | "HIGH" | "MODERATE" | "LOW";

function riskBadgeVariant(tier: string): "critical" | "warning" | "teal" | "secondary" {
  switch (tier) {
    case "CRITICAL":
      return "critical";
    case "HIGH":
      return "warning";
    case "MODERATE":
      return "teal";
    default:
      return "secondary";
  }
}

function scoreBarColor(score: number): string {
  if (score >= 72) return "bg-red-600 dark:bg-red-500";
  if (score >= 50) return "bg-amber-500";
  if (score >= 28) return "bg-teal-600 dark:bg-teal-500";
  return "bg-slate-400";
}

export function ExpiryRescuePage() {
  const { session, hasPermission } = useAuth();
  const { explainRecommendation } = useCopilot();
  const navigate = useNavigate();
  const canWriteTransfers = hasPermission("transfers:write");

  const [data, setData] = useState<ExpiryRescueResponse | null>(null);
  const [windowDays, setWindowDays] = useState("90");
  const [riskFilter, setRiskFilter] = useState<RiskFilter>("ALL");
  const [searchInput, setSearchInput] = useState("");
  const [appliedSearch, setAppliedSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // One-click Rescue Modal state
  const [selectedBatch, setSelectedBatch] = useState<ExpiryRescueItem | null>(null);
  const [rescueQty, setRescueQty] = useState<number>(0);
  const [rescueReason, setRescueReason] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [successNotice, setSuccessNotice] = useState<{
    code: string;
    route: string;
    label: string;
  } | null>(null);

  // Debounce search query cleanly
  useEffect(() => {
    const timer = setTimeout(() => setAppliedSearch(searchInput), 250);
    return () => clearTimeout(timer);
  }, [searchInput]);

  const loadData = useCallback(async () => {
    if (!session) return;
    setLoading(true);
    setError(null);
    try {
      const res = await api.getExpiryRescue(session.access_token, {
        windowDays: Number(windowDays),
        risk: riskFilter === "ALL" ? undefined : riskFilter,
        search: appliedSearch || undefined,
      });
      setData(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load expiry rescue intelligence.");
    } finally {
      setLoading(false);
    }
  }, [session, windowDays, riskFilter, appliedSearch]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const openRescueModal = (item: ExpiryRescueItem) => {
    if (!item.recommended_recipient) return;
    const rec = item.recommended_recipient;
    setSelectedBatch(item);
    setRescueQty(rec.recommended_transfer_qty);
    const targetLabel =
      rec.recipient_type === "INTERNAL_DEPARTMENT"
        ? `${rec.target_department_name} (${rec.target_department_code})`
        : `${rec.target_hospital_name} (${rec.target_hospital_code})`;
    setRescueReason(
      `Predictive expiry rescue for batch ${item.batch_number} (${item.days_until_expiry}d left, ${item.predicted_unused_at_expiry} predicted unused units) to ${targetLabel}.`
    );
    setSubmitError(null);
  };

  const handleConfirmRescue = async () => {
    if (!session || !selectedBatch || !selectedBatch.recommended_recipient) return;
    const rec = selectedBatch.recommended_recipient;
    if (rescueQty <= 0) {
      setSubmitError("Transfer quantity must be greater than 0.");
      return;
    }

    setSubmitting(true);
    setSubmitError(null);
    try {
      if (rec.recipient_type === "INTERNAL_DEPARTMENT" && rec.target_department_id) {
        const created = await api.createInternalTransfer(session.access_token, {
          medicine_id: selectedBatch.medicine_id,
          source_department_id: selectedBatch.department_id,
          destination_department_id: rec.target_department_id,
          batch_id: selectedBatch.batch_id,
          quantity_requested: rescueQty,
          reason: rescueReason.trim(),
        });
        setSuccessNotice({
          code: created.transfer_code,
          route: "/internal-transfers",
          label: `Internal rescue request ${created.transfer_code} created for ${rescueQty} units to ${rec.target_department_name}. Pending approval in Internal Transfers.`,
        });
      } else {
        const created = await api.proposeOutboundExpiryRescue(session.access_token, {
          destination_hospital_id: rec.target_hospital_id,
          medicine_id: selectedBatch.medicine_id,
          batch_id: selectedBatch.batch_id,
          quantity_requested: rescueQty,
          reason: rescueReason.trim(),
        });
        setSuccessNotice({
          code: created.transfer_code,
          route: "/transfers",
          label: `External expiry rescue proposal ${created.transfer_code} created for ${rescueQty} units to ${rec.target_hospital_name}. Pending approval in Transfer Requests.`,
        });
      }
      setSelectedBatch(null);
      await loadData();
    } catch (err) {
      setSubmitError(
        err instanceof Error ? err.message : "Failed to submit expiry rescue request."
      );
    } finally {
      setSubmitting(false);
    }
  };

  if (loading && !data) return <PageLoadingSkeleton />;
  if (error) return <ErrorBanner message={error} onRetry={() => void loadData()} />;
  if (!data) return null;

  const riskFilters: { key: RiskFilter; label: string; count: number }[] = [
    { key: "ALL", label: "All Risks", count: data.batches_at_risk },
    { key: "CRITICAL", label: "Critical", count: data.risk_counts.CRITICAL ?? 0 },
    { key: "HIGH", label: "High", count: data.risk_counts.HIGH ?? 0 },
    { key: "MODERATE", label: "Moderate", count: data.risk_counts.MODERATE ?? 0 },
    { key: "LOW", label: "Low", count: data.risk_counts.LOW ?? 0 },
  ];

  const maxModalQty = selectedBatch?.recommended_recipient
    ? Math.max(
        1,
        Math.min(
          selectedBatch.unreserved_quantity,
          selectedBatch.donor_safety_stock_cap > 0
            ? selectedBatch.donor_safety_stock_cap
            : selectedBatch.unreserved_quantity,
          selectedBatch.recommended_recipient.recipient_absorption_capacity
        )
      )
    : 1;

  return (
    <div className="space-y-5">
      {/* Header */}
      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-foreground">
            Expiry Rescue
          </h1>
          <p className="mt-0.5 text-sm text-muted-foreground">
            Identify batches at risk of expiring unused at{" "}
            <span className="font-medium text-foreground">{data.hospital_name}</span> and transfer
            them to departments or partner hospitals that can use them in time.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Select value={windowDays} onValueChange={setWindowDays}>
            <SelectTrigger className="w-[165px]" aria-label="Expiry lookahead window">
              <SelectValue placeholder="Lookahead window" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="30">Next 30 Days</SelectItem>
              <SelectItem value="60">Next 60 Days</SelectItem>
              <SelectItem value="90">Next 90 Days</SelectItem>
              <SelectItem value="180">Next 180 Days</SelectItem>
            </SelectContent>
          </Select>
        </div>
      </div>

      {/* Success Banner after one-click rescue */}
      {successNotice && (
        <div className="flex flex-col justify-between gap-3 rounded-lg border border-teal-200 bg-teal-50/70 px-4 py-3 text-xs text-teal-950 dark:border-teal-800 dark:bg-teal-950/30 dark:text-teal-100 sm:flex-row sm:items-center">
          <div className="flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 shrink-0 text-teal-600 dark:text-teal-400" />
            <span>{successNotice.label}</span>
          </div>
          <div className="flex items-center gap-2">
            <Button
              size="sm"
              variant="outline"
              onClick={() => navigate(successNotice.route)}
              className="h-7 gap-1 text-xs"
            >
              View Transfer <ArrowRight className="h-3 w-3" />
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => setSuccessNotice(null)}
              className="h-7 text-xs"
            >
              Dismiss
            </Button>
          </div>
        </div>
      )}

      {/* KPI Row — explicitly separating Predicted Wastage vs. Actual Wastage */}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Predicted Units at Risk"
          value={formatNumber(data.total_predicted_units_at_risk)}
          sublabel={`${formatCurrency(data.total_predicted_value_at_risk_usd)} predicted future wastage`}
          icon={AlertTriangle}
          tone="warning"
        />
        <StatCard
          label="Actual Expired Wastage"
          value={formatNumber(data.total_actual_expired_units)}
          sublabel={`${formatCurrency(data.total_actual_wastage_value_usd)} across ${data.expired_batches} expired lot(s)`}
          icon={ShieldAlert}
          tone={data.total_actual_expired_units > 0 ? "critical" : "default"}
        />
        <StatCard
          label="Recoverable Units"
          value={formatNumber(data.total_recoverable_units)}
          sublabel={`${formatNumber(data.internal_recoverable_units)} internal · ${formatNumber(data.external_recoverable_units)} external`}
          icon={PackageCheck}
          tone="teal"
        />
        <StatCard
          label="Total Value Exposure"
          value={formatCurrency(data.total_value_at_risk_usd)}
          sublabel={`${data.batches_at_risk} lots flagged (${data.expiring_30d_batches} expiring ≤ 30d)`}
          icon={DollarSign}
          tone="default"
        />
      </div>

      {/* Charts Row: Expiry Timeline + Department-Wise Breakdown */}
      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">Expiry Timeline ({windowDays}-Day Horizon)</CardTitle>
            <CardDescription className="text-xs">
              Predicted unused units vs. actual expired stock and safe recoverable volume by expiry
              window
            </CardDescription>
          </CardHeader>
          <CardContent className="h-[260px] pt-2">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart
                data={data.expiry_timeline}
                margin={{ top: 8, right: 12, left: 0, bottom: 4 }}
              >
                <CartesianGrid strokeDasharray="3 3" className="stroke-border" />
                <XAxis dataKey="label" tick={{ fontSize: 11 }} />
                <YAxis tick={{ fontSize: 11 }} />
                <Tooltip
                  contentStyle={{
                    fontSize: "12px",
                    borderRadius: "8px",
                    border: "1px solid var(--border)",
                    backgroundColor: "var(--card)",
                  }}
                />
                <Legend wrapperStyle={{ fontSize: "11px" }} />
                <Bar
                  dataKey="actual_expired_units"
                  name="Actual Expired"
                  fill="#dc2626"
                  radius={[3, 3, 0, 0]}
                />
                <Bar
                  dataKey="predicted_unused_units"
                  name="Predicted Unused"
                  fill="#f59e0b"
                  radius={[3, 3, 0, 0]}
                />
                <Bar
                  dataKey="recoverable_units"
                  name="Recoverable"
                  fill="#0d9488"
                  radius={[3, 3, 0, 0]}
                />
              </BarChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">Department-Wise Expiry Breakdown</CardTitle>
            <CardDescription className="text-xs">
              Predicted wastage, actual expired lots, and rescue capacity across all 6 departments
            </CardDescription>
          </CardHeader>
          <CardContent className="px-0 pb-2">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Department</TableHead>
                  <TableHead className="text-right">Lots</TableHead>
                  <TableHead className="text-right">Predicted Risk</TableHead>
                  <TableHead className="text-right">Actual Exp.</TableHead>
                  <TableHead className="text-right">Recoverable</TableHead>
                  <TableHead className="text-right">Value at Risk</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {data.department_breakdown.map((d) => (
                  <TableRow key={d.department_id}>
                    <TableCell className="py-2">
                      <span className="font-medium text-foreground">{d.department_name}</span>
                      <span className="ml-1.5 font-mono text-[10px] text-muted-foreground">
                        {d.department_code}
                      </span>
                    </TableCell>
                    <TableCell className="py-2 text-right font-mono text-xs tabular-nums">
                      {d.batches_flagged}
                    </TableCell>
                    <TableCell className="py-2 text-right font-mono text-xs tabular-nums text-amber-700 dark:text-amber-400">
                      {formatNumber(d.predicted_unused_units)}
                    </TableCell>
                    <TableCell className="py-2 text-right font-mono text-xs tabular-nums text-red-700 dark:text-red-400">
                      {formatNumber(d.actual_expired_units)}
                    </TableCell>
                    <TableCell className="py-2 text-right font-mono text-xs font-medium tabular-nums text-teal-700 dark:text-teal-400">
                      {formatNumber(d.recoverable_units)}
                    </TableCell>
                    <TableCell className="py-2 text-right font-mono text-xs tabular-nums">
                      {formatCurrency(d.predicted_value_at_risk_usd + d.actual_wastage_value_usd)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      </div>

      {/* Batch-Level Risk Table with Search & Risk Tier Filters */}
      <Card>
        <CardHeader className="space-y-3 pb-3">
          <div className="flex flex-col justify-between gap-2 md:flex-row md:items-center">
            <div>
              <CardTitle className="text-sm">
                Batch-Level Expiry Intelligence ({data.items.length})
              </CardTitle>
              <CardDescription className="text-xs">
                FEFO competition simulates earlier-expiring lots consuming demand first. Rescue
                Score (0–100) combines urgency (40), wastage impact (35), and feasible recovery
                (25).
              </CardDescription>
            </div>
            <div className="relative w-full md:w-64">
              <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-muted-foreground" />
              <Input
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                placeholder="Search medicine, batch, dept..."
                className="h-8 pl-8 text-xs"
                aria-label="Search expiring batches"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {riskFilters.map((rf) => {
              const active = riskFilter === rf.key;
              return (
                <button
                  key={rf.key}
                  type="button"
                  onClick={() => setRiskFilter(rf.key)}
                  className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs font-medium transition-colors ${
                    active
                      ? "border-teal-600 bg-teal-600 text-white dark:border-teal-500 dark:bg-teal-600"
                      : "border-border bg-background text-muted-foreground hover:bg-muted/60 hover:text-foreground"
                  }`}
                >
                  <span>{rf.label}</span>
                  <span
                    className={`rounded px-1 py-0.5 font-mono text-[10px] ${
                      active ? "bg-white/20 text-white" : "bg-muted text-foreground"
                    }`}
                  >
                    {rf.count}
                  </span>
                </button>
              );
            })}
          </div>
        </CardHeader>

        <CardContent className="px-0 pb-2">
          {data.items.length === 0 ? (
            <EmptyState
              icon={CheckCircle2}
              title="No matching batches found"
              description="Adjust the risk filter, search query, or lookahead window to inspect other batches."
            />
          ) : (
            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Batch &amp; Medicine</TableHead>
                    <TableHead>Dept &amp; Expiry</TableHead>
                    <TableHead className="text-right">FEFO Simulation</TableHead>
                    <TableHead className="text-right">Wastage Exposure</TableHead>
                    <TableHead>Rescue Score</TableHead>
                    <TableHead>Recommended Recipient &amp; Rationale</TableHead>
                    <TableHead className="text-right">Action</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.items.map((item) => {
                    const rec = item.recommended_recipient;
                    const isActual = item.wastage_type === "ACTUAL_WASTAGE";
                    return (
                      <TableRow key={item.batch_id}>
                        {/* Batch & Medicine */}
                        <TableCell className="align-top">
                          <div className="flex items-center gap-1.5">
                            <span className="font-medium text-foreground">
                              {item.medicine_name}
                            </span>
                            {item.cold_chain_required && (
                              <span
                                title={item.storage_requirement}
                                className="inline-flex items-center text-sky-600 dark:text-sky-400"
                              >
                                <Snowflake className="h-3.5 w-3.5" />
                              </span>
                            )}
                          </div>
                          <p className="text-[11px] text-muted-foreground">
                            {item.strength} · {item.dosage_form}
                          </p>
                          <div className="mt-1 flex flex-wrap items-center gap-1.5">
                            <span className="font-mono text-[11px] text-muted-foreground">
                              {item.batch_number}
                            </span>
                            <CriticalityBadge criticality={item.criticality} />
                            <Badge variant={riskBadgeVariant(item.risk_tier)}>
                              {item.risk_tier}
                            </Badge>
                          </div>
                        </TableCell>

                        {/* Dept & Expiry */}
                        <TableCell className="align-top text-xs">
                          <Badge variant="outline">{item.department_code}</Badge>
                          <p className="mt-1 font-mono tabular-nums text-foreground">
                            {formatShortDate(item.expiry_date)}
                          </p>
                          <p
                            className={`text-[11px] font-medium ${
                              isActual
                                ? "text-red-600 dark:text-red-400"
                                : item.days_until_expiry <= 15
                                  ? "text-amber-700 dark:text-amber-400"
                                  : "text-muted-foreground"
                            }`}
                          >
                            {isActual
                              ? `Expired ${Math.abs(item.days_until_expiry)}d ago`
                              : `${item.days_until_expiry}d remaining`}
                          </p>
                          <span
                            className={`mt-0.5 inline-block rounded px-1.5 py-0.5 text-[10px] font-medium ${
                              isActual
                                ? "bg-red-100 text-red-800 dark:bg-red-950/60 dark:text-red-300"
                                : item.wastage_type === "PREDICTED_WASTAGE"
                                  ? "bg-amber-100 text-amber-800 dark:bg-amber-950/60 dark:text-amber-300"
                                  : "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300"
                            }`}
                          >
                            {isActual
                              ? "Actual Wastage"
                              : item.wastage_type === "PREDICTED_WASTAGE"
                                ? "Predicted Wastage"
                                : "FEFO Absorbed"}
                          </span>
                        </TableCell>

                        {/* FEFO Simulation */}
                        <TableCell className="align-top text-right font-mono text-xs tabular-nums">
                          <p className="font-semibold text-foreground">
                            {formatNumber(item.remaining_quantity)} u on hand
                          </p>
                          {item.reserved_quantity > 0 && (
                            <p className="text-[10px] text-amber-600 dark:text-amber-400">
                              {formatNumber(item.reserved_quantity)} reserved
                            </p>
                          )}
                          <p className="text-[11px] text-muted-foreground">
                            Est. use: {formatNumber(item.forecast_consumption_before_expiry)} u
                          </p>
                          {item.earlier_competing_batches_count > 0 && (
                            <p className="mt-0.5 inline-flex items-center justify-end gap-1 text-[10px] text-sky-700 dark:text-sky-400">
                              <Layers className="h-3 w-3" />
                              {item.earlier_competing_batches_count} earlier lot(s) (
                              {formatNumber(item.earlier_competing_units)} u)
                            </p>
                          )}
                        </TableCell>

                        {/* Wastage Exposure */}
                        <TableCell className="align-top text-right font-mono text-xs tabular-nums">
                          {isActual ? (
                            <>
                              <p className="font-semibold text-red-700 dark:text-red-400">
                                {formatNumber(item.actual_expired_units)} u expired
                              </p>
                              <p className="text-[11px] text-red-600 dark:text-red-400">
                                {formatCurrency(item.actual_wastage_value_usd)}
                              </p>
                            </>
                          ) : (
                            <>
                              <p className="font-semibold text-foreground">
                                {formatNumber(item.predicted_unused_at_expiry)} u unused
                              </p>
                              <p className="text-[11px] text-muted-foreground">
                                {formatCurrency(item.predicted_wastage_value_usd)}
                              </p>
                            </>
                          )}
                          {item.recoverable_units > 0 && (
                            <p className="mt-0.5 text-[10px] font-medium text-teal-700 dark:text-teal-400">
                              Recoverable: {formatNumber(item.recoverable_units)} u
                            </p>
                          )}
                        </TableCell>

                        {/* Rescue Score (0-100) */}
                        <TableCell className="align-top">
                          <div className="w-28 space-y-1">
                            <div className="flex items-center justify-between font-mono text-xs">
                              <span className="font-semibold text-foreground">
                                {item.rescue_score}
                              </span>
                              <span className="text-[10px] text-muted-foreground">/ 100</span>
                            </div>
                            <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
                              <div
                                className={`h-full rounded-full ${scoreBarColor(item.rescue_score)}`}
                                style={{ width: `${item.rescue_score}%` }}
                              />
                            </div>
                            <p className="text-[10px] text-muted-foreground">
                              U:{item.score_breakdown.urgency ?? 0} · W:
                              {item.score_breakdown.wastage_impact ?? 0} · R:
                              {item.score_breakdown.rescue_potential ?? 0}
                            </p>
                          </div>
                        </TableCell>

                        {/* Recommended Recipient & Rationale */}
                        <TableCell className="max-w-[290px] align-top text-xs">
                          {rec ? (
                            <div className="space-y-1">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <Badge
                                  variant={
                                    rec.recipient_type === "INTERNAL_DEPARTMENT"
                                      ? "teal"
                                      : "secondary"
                                  }
                                >
                                  {rec.recipient_type === "INTERNAL_DEPARTMENT"
                                    ? `Internal · ${rec.target_department_code}`
                                    : `External · ${rec.target_hospital_code}`}
                                </Badge>
                                <span className="font-mono font-semibold text-foreground">
                                  {formatNumber(rec.recommended_transfer_qty)} u
                                </span>
                                <span className="text-[10px] text-muted-foreground">
                                  ({rec.transit_time_label})
                                </span>
                              </div>
                              <p className="text-[11px] leading-snug text-muted-foreground">
                                {rec.selection_reason}
                              </p>
                            </div>
                          ) : (
                            <div className="flex items-start gap-1.5 text-[11px] text-muted-foreground">
                              <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                              <span>{item.recommended_action}</span>
                            </div>
                          )}
                        </TableCell>

                        {/* One-Click Action */}
                        <TableCell className="align-top text-right">
                          <div className="flex flex-col items-end gap-1.5">
                            {item.rescue_feasible && rec ? (
                              <Button
                                size="sm"
                                onClick={() => openRescueModal(item)}
                                disabled={!canWriteTransfers}
                                title={
                                  canWriteTransfers
                                    ? "Open prefilled transfer request"
                                    : "Your role has read-only access"
                                }
                                className="h-8 gap-1.5 bg-teal-600 text-xs text-white hover:bg-teal-700"
                              >
                                <Send className="h-3.5 w-3.5" />
                                Rescue Medicine
                              </Button>
                            ) : (
                              <span className="text-[11px] text-muted-foreground">
                                {isActual ? "Quarantine" : "No transfer"}
                              </span>
                            )}
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() =>
                                void explainRecommendation(
                                  `Why is batch ${item.batch_number} (${item.medicine_name}) recommended for ${item.recommended_action}?`,
                                  {
                                    recommendation_type: "expiry",
                                    medicine_id: item.medicine_id,
                                    medicine_name: item.medicine_name,
                                    batch_id: item.batch_id,
                                  }
                                )
                              }
                              className="h-6 gap-1 px-1.5 text-[10px] text-muted-foreground hover:text-foreground"
                            >
                              <HelpCircle className="h-3 w-3" />
                              Why this recommendation?
                            </Button>
                          </div>
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </div>
          )}
        </CardContent>
      </Card>

      {/* One-Click Prefilled Rescue Modal */}
      {selectedBatch && selectedBatch.recommended_recipient && (
        <ModalShell
          open={true}
          onClose={() => !submitting && setSelectedBatch(null)}
          title={
            selectedBatch.recommended_recipient.recipient_type === "INTERNAL_DEPARTMENT"
              ? "Confirm Internal Expiry Rescue Request"
              : "Propose External Hospital Expiry Rescue"
          }
          description="Prefilled from FEFO expiry intelligence. Submitting creates a human-reviewed transfer request without double-allocating reserved stock."
        >
          <div className="space-y-4 text-xs">
            <div className="rounded-md border border-border bg-muted/40 p-3 space-y-1.5">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-foreground">
                  {selectedBatch.medicine_name} ({selectedBatch.strength})
                </span>
                <Badge variant="outline">{selectedBatch.batch_number}</Badge>
              </div>
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-muted-foreground">
                <span>
                  Donor: <strong className="text-foreground">{selectedBatch.department_name}</strong>
                </span>
                <span>
                  Expiry:{" "}
                  <strong className="text-foreground">
                    {formatShortDate(selectedBatch.expiry_date)} ({selectedBatch.days_until_expiry}d)
                  </strong>
                </span>
                <span>
                  Donor Safe Cap:{" "}
                  <strong className="text-foreground">
                    {formatNumber(selectedBatch.donor_safety_stock_cap)} u
                  </strong>
                </span>
              </div>
            </div>

            <div className="rounded-md border border-teal-200 bg-teal-50/50 p-3 dark:border-teal-800 dark:bg-teal-950/20 space-y-1">
              <div className="flex items-center gap-1.5 font-medium text-teal-900 dark:text-teal-200">
                <Building2 className="h-3.5 w-3.5" />
                <span>
                  Recipient:{" "}
                  {selectedBatch.recommended_recipient.recipient_type === "INTERNAL_DEPARTMENT"
                    ? `${selectedBatch.recommended_recipient.target_department_name} (${selectedBatch.recommended_recipient.target_department_code}) — Intra-Hospital`
                    : `${selectedBatch.recommended_recipient.target_hospital_name} (${selectedBatch.recommended_recipient.target_hospital_code}) — Inter-Hospital`}
                </span>
              </div>
              <p className="text-[11px] text-teal-800/90 dark:text-teal-300/90">
                {selectedBatch.recommended_recipient.selection_reason}
              </p>
            </div>

            <div className="space-y-1.5">
              <label className="font-medium text-foreground" htmlFor="rescue-qty-input">
                Transfer Quantity (max safe: {formatNumber(maxModalQty)} units)
              </label>
              <Input
                id="rescue-qty-input"
                type="number"
                min={1}
                max={maxModalQty}
                value={rescueQty}
                onChange={(e) => setRescueQty(Math.max(1, Number(e.target.value) || 1))}
                className="h-9 font-mono text-xs"
              />
            </div>

            <div className="space-y-1.5">
              <label className="font-medium text-foreground" htmlFor="rescue-reason-input">
                Clinical / Operational Justification
              </label>
              <Input
                id="rescue-reason-input"
                value={rescueReason}
                onChange={(e) => setRescueReason(e.target.value)}
                className="h-9 text-xs"
              />
            </div>

            {submitError && (
              <div className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700 dark:border-red-900 dark:bg-red-950/40 dark:text-red-300">
                {submitError}
              </div>
            )}

            <div className="flex justify-end gap-2 pt-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => setSelectedBatch(null)}
                disabled={submitting}
              >
                Cancel
              </Button>
              <Button
                size="sm"
                onClick={() => void handleConfirmRescue()}
                disabled={submitting || rescueQty <= 0 || rescueReason.trim().length < 5}
                className="gap-1.5 bg-teal-600 text-white hover:bg-teal-700"
              >
                <Send className="h-3.5 w-3.5" />
                {submitting ? "Submitting..." : "Submit Rescue Request"}
              </Button>
            </div>
          </div>
        </ModalShell>
      )}
    </div>
  );
}
