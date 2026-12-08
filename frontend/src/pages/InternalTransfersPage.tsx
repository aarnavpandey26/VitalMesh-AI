import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  Clock,
  GitFork,
  HelpCircle,
  History,
  Lock,
  Package,
  Plus,
  Send,
  ShieldCheck,
  Shuffle,
  Sparkles,
  Truck,
  XCircle,
} from "lucide-react";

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
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useAuth } from "@/context/AuthContext";
import { useCopilot } from "@/context/CopilotContext";
import { api } from "@/lib/api";
import { formatDateTime, formatNumber, formatShortDate } from "@/lib/utils";
import type {
  DepartmentSummary,
  ForecastImpactSnapshot,
  InternalTransferRecord,
  InternalTransfersDashboardResponse,
  InventoryBatch,
  MedicineCatalogItem,
  RedistributionRecommendation,
} from "@/types/api";

function WorkflowStatusBadge({ status }: { status: string }) {
  switch (status) {
    case "COMPLETED":
      return <Badge variant="success">Completed</Badge>;
    case "RECEIVED":
      return <Badge variant="teal">Received</Badge>;
    case "DISPATCHED":
      return <Badge variant="info">Dispatched</Badge>;
    case "APPROVED":
      return <Badge variant="warning">Approved · Reserved</Badge>;
    case "REJECTED":
      return <Badge variant="critical">Rejected</Badge>;
    default:
      return <Badge variant="outline">Requested</Badge>;
  }
}

export function InternalTransfersPage() {
  const { session, hasPermission } = useAuth();
  const { explainRecommendation } = useCopilot();
  const canWrite = hasPermission("inventory:write");

  const [data, setData] = useState<InternalTransfersDashboardResponse | null>(null);
  const [departments, setDepartments] = useState<DepartmentSummary[]>([]);
  const [medicines, setMedicines] = useState<MedicineCatalogItem[]>([]);
  const [batches, setBatches] = useState<InventoryBatch[]>([]);

  const [statusFilter, setStatusFilter] = useState("ALL");
  const [activeTab, setActiveTab] = useState("recommendations");
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [banner, setBanner] = useState<{
    message: string;
    impact?: ForecastImpactSnapshot;
  } | null>(null);

  // Manual request modal state
  const [manualOpen, setManualOpen] = useState(false);
  const [formMedId, setFormMedId] = useState("");
  const [formSourceDeptId, setFormSourceDeptId] = useState("");
  const [formDestDeptId, setFormDestDeptId] = useState("");
  const [formBatchId, setFormBatchId] = useState("");
  const [formQty, setFormQty] = useState("10");
  const [formReason, setFormReason] = useState("");
  const [formError, setFormError] = useState<string | null>(null);

  // Workflow action modals
  const [approveTarget, setApproveTarget] = useState<InternalTransferRecord | null>(null);
  const [approveQty, setApproveQty] = useState("");
  const [approveNote, setApproveNote] = useState("");

  const [rejectTarget, setRejectTarget] = useState<InternalTransferRecord | null>(null);
  const [rejectReason, setRejectReason] = useState("");

  const [receiveTarget, setReceiveTarget] = useState<InternalTransferRecord | null>(null);
  const [receiveQty, setReceiveQty] = useState("");
  const [receiveNote, setReceiveNote] = useState("");

  const [historyTarget, setHistoryTarget] = useState<InternalTransferRecord | null>(null);

  const loadData = useCallback(async () => {
    if (!session) return;
    setLoading(true);
    setError(null);
    try {
      const [dash, hosp, medList, batchList] = await Promise.all([
        api.getInternalTransfers(session.access_token),
        api.getActiveHospitalDetail(session.access_token),
        api.getMedicines(session.access_token),
        api.getInventoryBatches(session.access_token),
      ]);
      setData(dash);
      setDepartments(hosp.departments);
      setMedicines(medList);
      setBatches(batchList);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load intra-hospital transfers.");
    } finally {
      setLoading(false);
    }
  }, [session]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  // One-click request from smart recommendation (single or split fulfilment)
  const handleRequestRecommendation = async (rec: RedistributionRecommendation) => {
    if (!session || !canWrite) return;
    setBusyId(rec.id);
    setError(null);
    try {
      if (rec.donors.length > 1) {
        const created = await api.createSplitInternalTransfers(session.access_token, {
          medicine_id: rec.medicine_id,
          destination_department_id: rec.destination_department_id,
          allocations: rec.donors.map((d) => ({
            source_department_id: d.source_department_id,
            batch_id: d.batch_id,
            quantity_requested: d.recommended_allocation_units,
          })),
          reason: rec.reason,
        });
        setBanner({
          message: `Created split fulfilment group ${created[0]?.parent_request_group ?? ""} (${created.length} donor legs · ${rec.total_coverable_internally} units) for ${rec.destination_department_name}.`,
        });
      } else {
        const leg = rec.donors[0];
        const created = await api.createInternalTransfer(session.access_token, {
          medicine_id: rec.medicine_id,
          source_department_id: leg.source_department_id,
          destination_department_id: rec.destination_department_id,
          batch_id: leg.batch_id,
          quantity_requested: leg.recommended_allocation_units,
          reason: rec.reason,
        });
        setBanner({
          message: `Created transfer request ${created.transfer_code} (${leg.recommended_allocation_units} units ${leg.source_department_code} → ${rec.destination_department_code}).`,
        });
      }
      setActiveTab("workflow");
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to create internal transfer request.");
    } finally {
      setBusyId(null);
    }
  };

  // Manual request modal helpers
  const openManualModal = () => {
    setFormError(null);
    const firstMed = medicines[0]?.id ? String(medicines[0].id) : "";
    const firstDept = departments[0]?.id ? String(departments[0].id) : "";
    const secondDept = departments[1]?.id ? String(departments[1].id) : "";
    setFormMedId(firstMed);
    setFormSourceDeptId(firstDept);
    setFormDestDeptId(secondDept);
    const matchingBatch = batches.find(
      (b) =>
        String(b.medicine_id) === firstMed &&
        String(b.department_id) === firstDept &&
        b.quantity_on_hand > 0 &&
        b.days_until_expiry > 2
    );
    setFormBatchId(matchingBatch ? String(matchingBatch.id) : "");
    setFormQty("10");
    setFormReason("Cover predicted departmental demand using intra-hospital surplus.");
    setManualOpen(true);
  };

  const eligibleManualBatches = batches.filter(
    (b) =>
      String(b.medicine_id) === formMedId &&
      String(b.department_id) === formSourceDeptId &&
      b.quantity_on_hand > 0 &&
      b.days_until_expiry > 2
  );

  useEffect(() => {
    if (!manualOpen) return;
    if (!eligibleManualBatches.some((b) => String(b.id) === formBatchId)) {
      setFormBatchId(eligibleManualBatches[0] ? String(eligibleManualBatches[0].id) : "");
    }
  }, [formMedId, formSourceDeptId, manualOpen]);

  const handleSubmitManual = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!session) return;
    setFormError(null);
    if (!formBatchId) {
      setFormError("No eligible non-expired batch found in the selected source department for this medicine.");
      return;
    }
    const qty = Number(formQty);
    if (!Number.isInteger(qty) || qty <= 0) {
      setFormError("Requested quantity must be a positive integer.");
      return;
    }
    try {
      const created = await api.createInternalTransfer(session.access_token, {
        medicine_id: Number(formMedId),
        source_department_id: Number(formSourceDeptId),
        destination_department_id: Number(formDestDeptId),
        batch_id: Number(formBatchId),
        quantity_requested: qty,
        reason: formReason.trim(),
      });
      setManualOpen(false);
      setActiveTab("workflow");
      setBanner({
        message: `Created manual transfer request ${created.transfer_code} (${created.quantity_requested} units).`,
      });
      await loadData();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "Failed to create transfer request.");
    }
  };

  // Workflow transitions
  const handleApproveSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!session || !approveTarget) return;
    setError(null);
    try {
      const res = await api.approveInternalTransfer(session.access_token, approveTarget.id, {
        quantity_approved: Number(approveQty),
        note: approveNote.trim() || undefined,
      });
      setBanner({
        message: `Approved ${res.transfer.transfer_code}: reserved ${res.transfer.quantity_reserved} of ${res.transfer.quantity_requested} units on batch ${res.transfer.batch_number}.`,
        impact: res.forecast_impact,
      });
      setApproveTarget(null);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Approval failed.");
      setApproveTarget(null);
    }
  };

  const handleRejectSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!session || !rejectTarget) return;
    setError(null);
    try {
      const res = await api.rejectInternalTransfer(session.access_token, rejectTarget.id, {
        rejection_reason: rejectReason.trim(),
      });
      setBanner({
        message: `Rejected ${res.transfer.transfer_code} and released any held stock reservation.`,
        impact: res.forecast_impact,
      });
      setRejectTarget(null);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Rejection failed.");
      setRejectTarget(null);
    }
  };

  const handleDispatch = async (tr: InternalTransferRecord) => {
    if (!session) return;
    setBusyId(String(tr.id));
    setError(null);
    try {
      const res = await api.dispatchInternalTransfer(session.access_token, tr.id, {});
      setBanner({
        message: `Dispatched ${res.transfer.transfer_code}: deducted ${res.transfer.quantity_dispatched} units from ${res.transfer.source_department_name}.`,
        impact: res.forecast_impact,
      });
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Dispatch failed.");
    } finally {
      setBusyId(null);
    }
  };

  const handleReceiveSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!session || !receiveTarget) return;
    setError(null);
    try {
      const res = await api.receiveInternalTransfer(session.access_token, receiveTarget.id, {
        quantity_received: Number(receiveQty),
        note: receiveNote.trim() || undefined,
      });
      setBanner({
        message: `Confirmed receipt of ${res.transfer.quantity_received} units into ${res.transfer.destination_department_name} (${res.transfer.transfer_code}). Forecasts recalculated.`,
        impact: res.forecast_impact,
      });
      setReceiveTarget(null);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Receipt confirmation failed.");
      setReceiveTarget(null);
    }
  };

  const handleComplete = async (tr: InternalTransferRecord) => {
    if (!session) return;
    setBusyId(String(tr.id));
    setError(null);
    try {
      const res = await api.completeInternalTransfer(session.access_token, tr.id, {});
      setBanner({
        message: `Completed transfer ${res.transfer.transfer_code} and finalized audit trail.`,
        impact: res.forecast_impact,
      });
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Completion failed.");
    } finally {
      setBusyId(null);
    }
  };

  if (loading && !data) return <PageLoadingSkeleton />;
  if (error && !data) return <ErrorBanner message={error} onRetry={() => void loadData()} />;
  if (!data || !session) return null;

  const filteredTransfers = data.transfers.filter((t) =>
    statusFilter === "ALL" ? true : t.status === statusFilter
  );

  return (
    <div className="space-y-5">
      {/* Header */}
      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-xl font-semibold tracking-tight text-foreground">
              Internal Transfers
            </h1>
            <Badge variant="teal">{data.hospital_code}</Badge>
          </div>
          <p className="mt-0.5 text-sm text-muted-foreground">
            Move surplus medicine between departments inside your hospital before ordering
            externally, while keeping donor safety stock protected.
          </p>
        </div>

        {canWrite && (
          <Button size="sm" onClick={openManualModal}>
            <Plus className="h-3.5 w-3.5" />
            New Transfer Request
          </Button>
        )}
      </div>

      {error && <ErrorBanner message={error} onRetry={() => void loadData()} />}

      {!canWrite && (
        <div className="rounded-md border border-border bg-muted/50 px-3.5 py-2 text-xs text-muted-foreground">
          Read-only access for role <strong className="text-foreground">{session.user.role}</strong>.
          Switch to Hospital Admin or Pharmacy Director to create, approve, dispatch, or receive
          internal transfers.
        </div>
      )}

      {/* Live Workflow & Forecast Impact Banner */}
      {banner && (
        <div className="space-y-2 rounded-md border border-emerald-200 bg-emerald-50/70 px-4 py-3 text-xs text-emerald-900 dark:border-emerald-900 dark:bg-emerald-950/50 dark:text-emerald-200">
          <div className="flex items-start justify-between gap-3">
            <div className="flex items-center gap-2 font-medium">
              <CheckCircle2 className="h-4 w-4 shrink-0" />
              <span>{banner.message}</span>
            </div>
            <button
              type="button"
              onClick={() => setBanner(null)}
              className="text-[11px] underline"
            >
              Dismiss
            </button>
          </div>
          {banner.impact && (
            <div className="flex flex-wrap items-center gap-x-5 gap-y-1 border-t border-emerald-200/80 pt-2 font-mono text-[11px] dark:border-emerald-900/80">
              <span>
                Donor {banner.impact.donor_department_code}: {banner.impact.donor_usable_stock} u ·{" "}
                {banner.impact.donor_days_of_supply ?? "—"}d cover · Shortage:{" "}
                <strong>{banner.impact.donor_stockout_within_horizon ? "YES" : "None (Protected)"}</strong>
              </span>
              <span>
                Recipient {banner.impact.recipient_department_code}:{" "}
                {banner.impact.recipient_usable_stock} u ·{" "}
                {banner.impact.recipient_days_of_supply ?? "—"}d cover · Urgency{" "}
                {banner.impact.recipient_urgency_score}/100
              </span>
            </div>
          )}
        </div>
      )}

      {/* KPIs */}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Recommended Plans"
          value={data.recommended_plans_count}
          sublabel={`${data.split_plans_count} multi-dept split fulfilment plan(s)`}
          icon={Shuffle}
          tone="teal"
        />
        <StatCard
          label="Safe Rebalanceable Units"
          value={formatNumber(data.total_rebalanceable_units)}
          sublabel="After donor demand + safety + reserve protection"
          icon={Package}
          tone="default"
        />
        <StatCard
          label="Active Workflow Requests"
          value={data.active_requests_count}
          sublabel={`${formatNumber(data.total_reserved_units)} unit(s) currently reserved`}
          icon={Lock}
          tone={data.total_reserved_units > 0 ? "warning" : "default"}
        />
        <StatCard
          label="Completed Transfers"
          value={data.completed_transfers_count}
          sublabel="Audited & reconciled into recipient lots"
          icon={ShieldCheck}
          tone="default"
        />
      </div>

      <Tabs value={activeTab} onValueChange={setActiveTab}>
        <TabsList>
          <TabsTrigger value="recommendations">
            Recommended Plans ({data.recommendations.length})
          </TabsTrigger>
          <TabsTrigger value="workflow">
            Transfer Requests &amp; History ({data.transfers.length})
          </TabsTrigger>
        </TabsList>

        {/* TAB 1: Smart Recommendations */}
        <TabsContent value="recommendations" className="space-y-4">
          {data.recommendations.length === 0 ? (
            <Card>
              <CardContent className="p-0">
                <EmptyState
                  icon={CheckCircle2}
                  title="No intra-hospital shortages with safe donor surplus"
                  description="Either all departments are adequately covered or remaining shortages require external inter-hospital transfer or procurement."
                />
              </CardContent>
            </Card>
          ) : (
            data.recommendations.map((rec) => (
              <Card key={rec.id}>
                <CardHeader className="pb-3">
                  <div className="flex flex-col justify-between gap-3 md:flex-row md:items-start">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <CriticalityBadge criticality={rec.criticality} />
                        <Badge variant={rec.recipient_urgency_score >= 65 ? "critical" : "warning"}>
                          Urgency {rec.recipient_urgency_score}/100
                        </Badge>
                        {rec.requires_split_fulfilment && (
                          <Badge variant="info" className="gap-1">
                            <GitFork className="h-3 w-3" />
                            Split Fulfilment ({rec.donors.length} legs)
                          </Badge>
                        )}
                        {rec.donors.some((d) => d.expiry_rescue_flag) && (
                          <Badge variant="teal" className="gap-1">
                            <Sparkles className="h-3 w-3" />
                            FEFO Expiry Rescue
                          </Badge>
                        )}
                      </div>
                      <CardTitle className="text-sm">
                        {rec.medicine_name}{" "}
                        <span className="font-mono font-normal text-muted-foreground">
                          ({rec.strength} · {rec.dosage_form})
                        </span>{" "}
                        &rarr;{" "}
                        <span className="text-primary">{rec.destination_department_name}</span>
                      </CardTitle>
                      <CardDescription>
                        {rec.reason} Recipient usable stock:{" "}
                        <strong className="font-mono text-foreground">
                          {rec.recipient_usable_stock}
                        </strong>{" "}
                        ({rec.recipient_days_of_supply ?? "—"}d cover
                        {rec.recipient_predicted_stockout_date
                          ? ` · stockout ${formatShortDate(rec.recipient_predicted_stockout_date)}`
                          : ""}
                        ) · Deficit: <strong className="font-mono">{rec.recipient_deficit_units}</strong>{" "}
                        · Internal coverage:{" "}
                        <strong className="font-mono text-primary">
                          {rec.total_coverable_internally} ({rec.coverage_pct}%)
                        </strong>
                        {rec.external_fallback_needed_units > 0 && (
                          <span className="text-amber-700 dark:text-amber-300">
                            {" "}
                            · External fallback needed: {rec.external_fallback_needed_units} u
                          </span>
                        )}
                      </CardDescription>
                    </div>

                    <div className="flex shrink-0 flex-wrap items-center gap-2">
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() =>
                          void explainRecommendation(
                            `Why is internal transfer of ${rec.medicine_name} to ${rec.destination_department_name} recommended?`,
                            {
                              recommendation_type: "internal_transfer",
                              medicine_id: rec.medicine_id,
                              medicine_name: rec.medicine_name,
                              department_id: rec.destination_department_id,
                            }
                          )
                        }
                        className="h-8 gap-1 text-xs"
                      >
                        <HelpCircle className="h-3.5 w-3.5" />
                        Why this recommendation?
                      </Button>
                      {canWrite && (
                        <Button
                          size="sm"
                          disabled={busyId === rec.id}
                          onClick={() => void handleRequestRecommendation(rec)}
                          className="shrink-0"
                        >
                          <Send className="h-3.5 w-3.5" />
                          {busyId === rec.id
                            ? "Submitting..."
                            : rec.donors.length > 1
                              ? `Request Split (${rec.total_coverable_internally} u)`
                              : `Request Transfer (${rec.total_coverable_internally} u)`}
                        </Button>
                      )}
                    </div>
                  </div>
                </CardHeader>

                <CardContent className="px-0 pb-2">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Ranked Donor Dept</TableHead>
                        <TableHead>FEFO Batch &amp; Expiry</TableHead>
                        <TableHead className="text-right">Donor Protection Floor</TableHead>
                        <TableHead className="text-right">Safe Surplus</TableHead>
                        <TableHead className="text-right">Allocate Qty</TableHead>
                        <TableHead className="text-right">Transit</TableHead>
                        <TableHead className="text-right">Rank Score</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {rec.donors.map((d) => (
                        <TableRow key={`${d.source_department_id}-${d.batch_id}`}>
                          <TableCell>
                            <p className="font-medium text-foreground">{d.source_department_name}</p>
                            <p className="font-mono text-[10px] text-muted-foreground">
                              {d.source_department_code} &middot; Usable:{" "}
                              {d.donor_protection.donor_usable_stock} u
                            </p>
                          </TableCell>
                          <TableCell>
                            <div className="flex items-center gap-1.5">
                              <span className="font-mono text-xs font-medium text-foreground">
                                {d.batch_number}
                              </span>
                              {d.expiry_rescue_flag && <Badge variant="teal">FEFO Rescue</Badge>}
                            </div>
                            <p className="font-mono text-[10px] text-muted-foreground">
                              Exp {formatShortDate(d.expiry_date)} ({d.days_until_expiry}d)
                              {d.recipient_safe_consumable_cap !== null &&
                                ` · Safe cap ${d.recipient_safe_consumable_cap} u`}
                            </p>
                          </TableCell>
                          <TableCell className="text-right font-mono text-[11px] text-muted-foreground tabular-nums">
                            <p className="font-semibold text-foreground">
                              {d.donor_protection.total_protected_floor} u protected
                            </p>
                            <p className="text-[10px]">
                              Dem {d.donor_protection.forecast_donor_demand_protected} · Safe{" "}
                              {d.donor_protection.min_safety_stock_protected} · Emg{" "}
                              {d.donor_protection.emergency_reserve_protected}
                              {d.donor_protection.existing_reservations_protected > 0 &&
                                ` · Res ${d.donor_protection.existing_reservations_protected}`}
                            </p>
                          </TableCell>
                          <TableCell className="text-right font-mono font-semibold text-emerald-700 dark:text-emerald-400 tabular-nums">
                            {formatNumber(d.donor_protection.transferable_surplus)}
                          </TableCell>
                          <TableCell className="text-right font-mono font-semibold text-primary tabular-nums">
                            +{formatNumber(d.recommended_allocation_units)}
                          </TableCell>
                          <TableCell className="text-right font-mono text-xs tabular-nums">
                            <span className="inline-flex items-center gap-1">
                              <Clock className="h-3 w-3 text-muted-foreground" />
                              {d.transfer_time_minutes}m
                            </span>
                          </TableCell>
                          <TableCell className="text-right font-mono font-semibold text-foreground tabular-nums">
                            {d.match_score}/100
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>
            ))
          )}
        </TabsContent>

        {/* TAB 2: Workflow Lifecycle & Status History */}
        <TabsContent value="workflow">
          <Card>
            <CardHeader className="pb-4">
              <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
                <div>
                  <CardTitle>Intra-Hospital Transfer Workflow ({filteredTransfers.length})</CardTitle>
                  <CardDescription>
                    Requested &rarr; Approved (Reserved) &rarr; Dispatched (Donor Deducted) &rarr;
                    Received (Recipient Credited) &rarr; Completed
                  </CardDescription>
                </div>
                <Select value={statusFilter} onValueChange={setStatusFilter}>
                  <SelectTrigger className="w-[170px]" aria-label="Filter internal transfer status">
                    <SelectValue placeholder="Filter status" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="ALL">All Statuses</SelectItem>
                    <SelectItem value="REQUESTED">Requested</SelectItem>
                    <SelectItem value="APPROVED">Approved (Reserved)</SelectItem>
                    <SelectItem value="DISPATCHED">Dispatched</SelectItem>
                    <SelectItem value="RECEIVED">Received</SelectItem>
                    <SelectItem value="COMPLETED">Completed</SelectItem>
                    <SelectItem value="REJECTED">Rejected</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            </CardHeader>
            <CardContent className="px-0 pb-2">
              {filteredTransfers.length === 0 ? (
                <EmptyState
                  title="No internal transfer requests yet"
                  description="Submit a recommended redistribution plan or create a manual request to start the workflow."
                  actionLabel={data.recommendations.length > 0 ? "View Recommendations" : undefined}
                  onAction={
                    data.recommendations.length > 0
                      ? () => setActiveTab("recommendations")
                      : undefined
                  }
                />
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Transfer</TableHead>
                      <TableHead>Medicine &amp; FEFO Batch</TableHead>
                      <TableHead>Route</TableHead>
                      <TableHead className="text-right">Req / Appr / Recv</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead className="text-right">Workflow Actions</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {filteredTransfers.map((tr) => (
                      <TableRow key={tr.id}>
                        <TableCell>
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-mono text-xs font-semibold text-foreground">
                              {tr.transfer_code}
                            </span>
                            {tr.parent_request_group && (
                              <Badge variant="info" className="text-[10px]">
                                {tr.parent_request_group}
                              </Badge>
                            )}
                          </div>
                          <p className="mt-0.5 text-[10px] text-muted-foreground">
                            {formatDateTime(tr.updated_at)}
                          </p>
                        </TableCell>
                        <TableCell>
                          <p className="font-medium text-foreground">
                            {tr.medicine_name}{" "}
                            <span className="font-mono text-[11px] font-normal text-muted-foreground">
                              ({tr.strength})
                            </span>
                          </p>
                          <p className="font-mono text-[10px] text-muted-foreground">
                            {tr.batch_number} &middot; Exp {formatShortDate(tr.donor_expiry_date)}
                          </p>
                        </TableCell>
                        <TableCell>
                          <div className="flex items-center gap-1.5 font-mono text-xs font-semibold">
                            <Badge variant="outline">{tr.source_department_code}</Badge>
                            <ArrowRight className="h-3 w-3 text-muted-foreground" />
                            <Badge variant="teal">{tr.destination_department_code}</Badge>
                          </div>
                          <p className="mt-0.5 text-[10px] text-muted-foreground">
                            ~{tr.transfer_time_minutes} min &middot; Urgency {tr.urgency_score}
                          </p>
                        </TableCell>
                        <TableCell className="text-right font-mono text-xs tabular-nums">
                          <span className="font-semibold text-foreground">
                            {tr.quantity_requested}
                          </span>
                          <span className="text-muted-foreground">
                            {" "}
                            / {tr.quantity_approved} / {tr.quantity_received}
                          </span>
                          {tr.quantity_reserved > 0 && (
                            <p className="text-[10px] font-medium text-amber-700 dark:text-amber-300">
                              {tr.quantity_reserved} reserved
                            </p>
                          )}
                        </TableCell>
                        <TableCell>
                          <WorkflowStatusBadge status={tr.status} />
                        </TableCell>
                        <TableCell className="text-right">
                          <div className="inline-flex flex-wrap items-center justify-end gap-1">
                            {canWrite && tr.status === "REQUESTED" && (
                              <>
                                <Button
                                  size="sm"
                                  onClick={() => {
                                    setApproveTarget(tr);
                                    setApproveQty(String(tr.quantity_requested));
                                    setApproveNote("");
                                  }}
                                >
                                  Approve
                                </Button>
                                <Button
                                  variant="outline"
                                  size="sm"
                                  onClick={() => {
                                    setRejectTarget(tr);
                                    setRejectReason("");
                                  }}
                                >
                                  <XCircle className="h-3.5 w-3.5" />
                                  Reject
                                </Button>
                              </>
                            )}
                            {canWrite && tr.status === "APPROVED" && (
                              <>
                                <Button
                                  size="sm"
                                  disabled={busyId === String(tr.id)}
                                  onClick={() => void handleDispatch(tr)}
                                >
                                  <Truck className="h-3.5 w-3.5" />
                                  Dispatch
                                </Button>
                                <Button
                                  variant="outline"
                                  size="sm"
                                  onClick={() => {
                                    setRejectTarget(tr);
                                    setRejectReason("");
                                  }}
                                >
                                  Cancel
                                </Button>
                              </>
                            )}
                            {canWrite && tr.status === "DISPATCHED" && (
                              <Button
                                size="sm"
                                onClick={() => {
                                  setReceiveTarget(tr);
                                  setReceiveQty(String(tr.quantity_dispatched));
                                  setReceiveNote("");
                                }}
                              >
                                Confirm Receipt
                              </Button>
                            )}
                            {canWrite && tr.status === "RECEIVED" && (
                              <Button
                                size="sm"
                                disabled={busyId === String(tr.id)}
                                onClick={() => void handleComplete(tr)}
                              >
                                <CheckCircle2 className="h-3.5 w-3.5" />
                                Complete
                              </Button>
                            )}
                            <Button
                              variant="ghost"
                              size="sm"
                              onClick={() => setHistoryTarget(tr)}
                              title="View status history"
                            >
                              <History className="h-3.5 w-3.5" />
                              History
                            </Button>
                          </div>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>

      {/* Manual Request Modal */}
      <ModalShell
        open={manualOpen}
        onClose={() => setManualOpen(false)}
        title="New Intra-Hospital Transfer Request"
        description="Matches identical medicine, strength, and dosage form while verifying donor shortage protection."
      >
        <form onSubmit={handleSubmitManual} className="space-y-4">
          {formError && (
            <div className="flex items-start gap-2 rounded-md border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700 dark:border-rose-900 dark:bg-rose-950/60 dark:text-rose-300">
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>{formError}</span>
            </div>
          )}

          <div className="space-y-1">
            <label className="text-[11px] font-medium text-muted-foreground">Medicine</label>
            <Select value={formMedId} onValueChange={setFormMedId}>
              <SelectTrigger aria-label="Medicine">
                <SelectValue placeholder="Select medicine" />
              </SelectTrigger>
              <SelectContent>
                {medicines.map((m) => (
                  <SelectItem key={m.id} value={String(m.id)}>
                    {m.name} ({m.strength} · {m.dosage_form})
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-muted-foreground">
                Donor Department
              </label>
              <Select value={formSourceDeptId} onValueChange={setFormSourceDeptId}>
                <SelectTrigger aria-label="Donor department">
                  <SelectValue placeholder="Source department" />
                </SelectTrigger>
                <SelectContent>
                  {departments.map((d) => (
                    <SelectItem key={d.id} value={String(d.id)}>
                      {d.name} ({d.code})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-muted-foreground">
                Recipient Department
              </label>
              <Select value={formDestDeptId} onValueChange={setFormDestDeptId}>
                <SelectTrigger aria-label="Recipient department">
                  <SelectValue placeholder="Destination department" />
                </SelectTrigger>
                <SelectContent>
                  {departments.map((d) => (
                    <SelectItem key={d.id} value={String(d.id)}>
                      {d.name} ({d.code})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-muted-foreground">
                Eligible Donor Batch (FEFO)
              </label>
              <Select value={formBatchId} onValueChange={setFormBatchId}>
                <SelectTrigger aria-label="Eligible donor batch">
                  <SelectValue
                    placeholder={
                      eligibleManualBatches.length === 0
                        ? "No eligible batch in donor dept"
                        : "Select FEFO batch"
                    }
                  />
                </SelectTrigger>
                <SelectContent>
                  {eligibleManualBatches.map((b) => (
                    <SelectItem key={b.id} value={String(b.id)}>
                      {b.batch_number} · {b.quantity_on_hand} u (exp {b.expiry_date})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-muted-foreground">
                Quantity Requested
              </label>
              <Input
                type="number"
                min={1}
                step={1}
                value={formQty}
                onChange={(e) => setFormQty(e.target.value)}
                required
              />
            </div>
          </div>

          <div className="space-y-1">
            <label className="text-[11px] font-medium text-muted-foreground">Clinical Reason</label>
            <Input
              value={formReason}
              onChange={(e) => setFormReason(e.target.value)}
              required
              minLength={5}
            />
          </div>

          <div className="flex justify-end gap-2 border-t border-border pt-4">
            <Button type="button" variant="outline" size="sm" onClick={() => setManualOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" size="sm">
              Submit Request
            </Button>
          </div>
        </form>
      </ModalShell>

      {/* Approve (Full / Partial Fulfilment) Modal */}
      <ModalShell
        open={Boolean(approveTarget)}
        onClose={() => setApproveTarget(null)}
        title={`Approve & Reserve — ${approveTarget?.transfer_code ?? ""}`}
        description="Approving reserves stock atomically on the donor batch and prevents double allocation. Lower the quantity for partial fulfilment."
      >
        <form onSubmit={handleApproveSubmit} className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-muted-foreground">
                Approved Quantity (max {approveTarget?.quantity_requested})
              </label>
              <Input
                type="number"
                min={1}
                max={approveTarget?.quantity_requested ?? 1}
                step={1}
                value={approveQty}
                onChange={(e) => setApproveQty(e.target.value)}
                required
              />
            </div>
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-muted-foreground">Note (optional)</label>
              <Input
                value={approveNote}
                onChange={(e) => setApproveNote(e.target.value)}
                placeholder="e.g. Partial approval verified"
              />
            </div>
          </div>
          <div className="flex justify-end gap-2 border-t border-border pt-4">
            <Button type="button" variant="outline" size="sm" onClick={() => setApproveTarget(null)}>
              Cancel
            </Button>
            <Button type="submit" size="sm">
              Approve &amp; Reserve Stock
            </Button>
          </div>
        </form>
      </ModalShell>

      {/* Reject Modal */}
      <ModalShell
        open={Boolean(rejectTarget)}
        onClose={() => setRejectTarget(null)}
        title={`Reject / Cancel — ${rejectTarget?.transfer_code ?? ""}`}
        description="Releases any reserved donor stock immediately and logs the decision."
      >
        <form onSubmit={handleRejectSubmit} className="space-y-4">
          <div className="space-y-1">
            <label className="text-[11px] font-medium text-muted-foreground">
              Rejection / Cancellation Reason
            </label>
            <Input
              value={rejectReason}
              onChange={(e) => setRejectReason(e.target.value)}
              required
              minLength={3}
              placeholder="e.g. Direct vendor replenishment arrived early"
            />
          </div>
          <div className="flex justify-end gap-2 border-t border-border pt-4">
            <Button type="button" variant="outline" size="sm" onClick={() => setRejectTarget(null)}>
              Back
            </Button>
            <Button type="submit" variant="destructive" size="sm">
              Confirm Rejection
            </Button>
          </div>
        </form>
      </ModalShell>

      {/* Confirm Receipt Modal */}
      <ModalShell
        open={Boolean(receiveTarget)}
        onClose={() => setReceiveTarget(null)}
        title={`Confirm Receipt — ${receiveTarget?.transfer_code ?? ""}`}
        description={`Credits received units into ${receiveTarget?.destination_department_name ?? "recipient"} preserving original expiry (${receiveTarget?.donor_expiry_date ?? ""}).`}
      >
        <form onSubmit={handleReceiveSubmit} className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-muted-foreground">
                Received Quantity (dispatched: {receiveTarget?.quantity_dispatched})
              </label>
              <Input
                type="number"
                min={1}
                max={receiveTarget?.quantity_dispatched ?? 1}
                step={1}
                value={receiveQty}
                onChange={(e) => setReceiveQty(e.target.value)}
                required
              />
            </div>
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-muted-foreground">Receipt Note</label>
              <Input
                value={receiveNote}
                onChange={(e) => setReceiveNote(e.target.value)}
                placeholder="e.g. Lot & cold-chain verified"
              />
            </div>
          </div>
          <div className="flex justify-end gap-2 border-t border-border pt-4">
            <Button type="button" variant="outline" size="sm" onClick={() => setReceiveTarget(null)}>
              Cancel
            </Button>
            <Button type="submit" size="sm">
              Credit Recipient Inventory
            </Button>
          </div>
        </form>
      </ModalShell>

      {/* Status History Timeline Modal */}
      <ModalShell
        open={Boolean(historyTarget)}
        onClose={() => setHistoryTarget(null)}
        title={`Status History — ${historyTarget?.transfer_code ?? ""}`}
        description={`${historyTarget?.medicine_name ?? ""} (${historyTarget?.source_department_code ?? ""} → ${historyTarget?.destination_department_code ?? ""})`}
      >
        {historyTarget && (
          <div className="space-y-3">
            <ol className="space-y-3 border-l border-border pl-4">
              {historyTarget.status_history.map((ev, idx) => (
                <li key={idx} className="relative space-y-0.5 text-xs">
                  <span className="absolute -left-[21px] top-1 h-2.5 w-2.5 rounded-full border border-card bg-primary" />
                  <div className="flex items-center justify-between gap-2">
                    <WorkflowStatusBadge status={ev.status} />
                    <span className="font-mono text-[10px] text-muted-foreground">
                      {formatDateTime(ev.timestamp)}
                    </span>
                  </div>
                  <p className="pt-1 text-foreground">{ev.note}</p>
                  <p className="text-[10px] text-muted-foreground">
                    {ev.actor_email} ({ev.actor_role})
                  </p>
                </li>
              ))}
            </ol>
            <div className="flex justify-end border-t border-border pt-3">
              <Button variant="outline" size="sm" onClick={() => setHistoryTarget(null)}>
                Close
              </Button>
            </div>
          </div>
        )}
      </ModalShell>
    </div>
  );
}
