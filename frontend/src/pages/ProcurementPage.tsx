import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ClipboardCheck,
  DollarSign,
  Download,
  FilePlus2,
  HelpCircle,
  MapPin,
  PackageCheck,
  Search,
  ShieldCheck,
  Snowflake,
  Truck,
  XCircle,
} from "lucide-react";

import { ModalShell } from "@/components/shared/ModalShell";
import { StatCard } from "@/components/shared/StatCard";
import {
  EmptyState,
  ErrorBanner,
  PageLoadingSkeleton,
  RoleRestrictedState,
} from "@/components/shared/StateViews";
import { CriticalityBadge, OperationStatusBadge } from "@/components/shared/StatusBadges";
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
import { ApiError, api } from "@/lib/api";
import { formatCurrency, formatNumber, formatShortDate } from "@/lib/utils";
import type {
  DepartmentBrief,
  ProcurementPlanResponse,
  ProcurementRecommendationItem,
  PurchaseOrder,
  SupplierRead,
} from "@/types/api";

type UrgencyFilter = "ALL" | "CRITICAL" | "HIGH" | "MODERATE" | "LOW";

function urgencyBadgeVariant(level: string): "critical" | "warning" | "teal" | "secondary" {
  switch (level) {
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

function decisionPathBadge(path: string): { label: string; variant: "critical" | "warning" | "teal" | "secondary" } {
  switch (path) {
    case "PARALLEL_URGENT":
      return { label: "Parallel Urgent", variant: "critical" };
    case "PROCURE_REMAINING":
      return { label: "Procure Unmet", variant: "warning" };
    case "INTRA_RESOLVED":
      return { label: "Intra Resolved", variant: "teal" };
    case "INTER_RESOLVED":
      return { label: "Inter Resolved", variant: "teal" };
    default:
      return { label: "Covered", variant: "secondary" };
  }
}

function reliabilityBarColor(score: number): string {
  if (score >= 85) return "bg-emerald-600 dark:bg-emerald-500";
  if (score >= 70) return "bg-teal-600 dark:bg-teal-500";
  if (score >= 55) return "bg-amber-500";
  return "bg-red-600";
}

function triggerCsvDownload(csvText: string, filename: string) {
  const blob = new Blob([csvText], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.setAttribute("download", filename);
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}

export function ProcurementPage() {
  const { session, hasPermission } = useAuth();
  const { explainRecommendation } = useCopilot();
  const canWriteOrders = hasPermission("orders:write");

  const [plan, setPlan] = useState<ProcurementPlanResponse | null>(null);
  const [orders, setOrders] = useState<PurchaseOrder[]>([]);
  const [suppliersFallback, setSuppliersFallback] = useState<SupplierRead[]>([]);
  const [departments, setDepartments] = useState<DepartmentBrief[]>([]);
  const [ordersForbidden, setOrdersForbidden] = useState<string | null>(null);

  // Filters
  const [horizonDays, setHorizonDays] = useState("30");
  const [selectedDeptId, setSelectedDeptId] = useState<string>("ALL");
  const [urgencyFilter, setUrgencyFilter] = useState<UrgencyFilter>("ALL");
  const [includeCovered, setIncludeCovered] = useState(false);
  const [searchInput, setSearchInput] = useState("");
  const [appliedSearch, setAppliedSearch] = useState("");

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busyPoId, setBusyPoId] = useState<number | null>(null);
  const [exportingCsv, setExportingCsv] = useState(false);

  // Draft PO Modal state
  const [draftTarget, setDraftTarget] = useState<ProcurementRecommendationItem | null>(null);
  const [draftSupplierId, setDraftSupplierId] = useState<number>(0);
  const [draftQty, setDraftQty] = useState<number>(1);
  const [draftPriority, setDraftPriority] = useState<"EMERGENCY" | "EXPEDITED" | "STANDARD">("STANDARD");
  const [draftNotes, setDraftNotes] = useState("");
  const [draftSubmitting, setDraftSubmitting] = useState(false);
  const [draftModalError, setDraftModalError] = useState<string | null>(null);

  // Receive PO Modal state
  const [receiveTarget, setReceiveTarget] = useState<PurchaseOrder | null>(null);
  const [receiveDeptId, setReceiveDeptId] = useState<string>("");
  const [receiveQty, setReceiveQty] = useState<number>(1);
  const [receiveBatchNum, setReceiveBatchNum] = useState("");
  const [receiveNotes, setReceiveNotes] = useState("");
  const [receiveSubmitting, setReceiveSubmitting] = useState(false);
  const [receiveModalError, setReceiveModalError] = useState<string | null>(null);

  useEffect(() => {
    const timer = setTimeout(() => setAppliedSearch(searchInput), 250);
    return () => clearTimeout(timer);
  }, [searchInput]);

  const loadData = useCallback(async () => {
    if (!session) return;
    setLoading(true);
    setError(null);
    setOrdersForbidden(null);

    try {
      const deptIdParam = selectedDeptId !== "ALL" ? Number(selectedDeptId) : undefined;
      const [hospRes, supRes, planRes, ordersRes] = await Promise.allSettled([
        api.getActiveHospitalDetail(session.access_token),
        api.getSuppliers(session.access_token),
        api.getProcurementPlan(session.access_token, {
          horizonDays: Number(horizonDays),
          departmentId: deptIdParam,
          urgency: urgencyFilter === "ALL" ? undefined : urgencyFilter,
          search: appliedSearch || undefined,
          includeCovered,
        }),
        api.getPurchaseOrders(session.access_token),
      ]);

      if (hospRes.status === "fulfilled") {
        setDepartments(hospRes.value.departments);
      }
      if (supRes.status === "fulfilled") {
        setSuppliersFallback(supRes.value);
      }

      if (planRes.status === "fulfilled") {
        setPlan(planRes.value);
      } else if (planRes.reason instanceof ApiError && planRes.reason.status === 403) {
        setOrdersForbidden(planRes.reason.detail);
        setPlan(null);
      } else {
        throw planRes.reason;
      }

      if (ordersRes.status === "fulfilled") {
        setOrders(ordersRes.value);
      } else if (ordersRes.reason instanceof ApiError && ordersRes.reason.status === 403) {
        setOrdersForbidden(ordersRes.reason.detail);
        setOrders([]);
      } else {
        throw ordersRes.reason;
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load procurement intelligence.");
    } finally {
      setLoading(false);
    }
  }, [session, horizonDays, selectedDeptId, urgencyFilter, appliedSearch, includeCovered]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const openDraftModal = (rec: ProcurementRecommendationItem) => {
    setDraftTarget(rec);
    setDraftSupplierId(rec.preferred_supplier_id);
    setDraftQty(Math.max(1, rec.recommended_order_qty));
    setDraftPriority(
      rec.urgency_level === "CRITICAL"
        ? "EMERGENCY"
        : rec.urgency_level === "HIGH"
          ? "EXPEDITED"
          : "STANDARD"
    );
    setDraftNotes(rec.quantity_explanation.slice(0, 300));
    setDraftModalError(null);
  };

  const handleSubmitDraftPo = async (autoApprove: boolean) => {
    if (!session || !draftTarget) return;
    setDraftSubmitting(true);
    setDraftModalError(null);
    setActionError(null);
    try {
      const res = await api.createDraftPurchaseOrder(session.access_token, {
        medicine_id: draftTarget.medicine_id,
        supplier_id: draftSupplierId,
        quantity_ordered: draftQty,
        priority: draftPriority,
        department_id: selectedDeptId !== "ALL" ? Number(selectedDeptId) : null,
        notes: draftNotes.trim() || undefined,
        auto_approve: autoApprove,
      });
      setActionNotice(res.message);
      setDraftTarget(null);
      await loadData();
    } catch (err) {
      setDraftModalError(
        err instanceof Error ? err.message : "Failed to create purchase order."
      );
    } finally {
      setDraftSubmitting(false);
    }
  };

  const handleApprovePo = async (po: PurchaseOrder) => {
    if (!session) return;
    setBusyPoId(po.id);
    setActionError(null);
    try {
      const res = await api.approvePurchaseOrder(session.access_token, po.id);
      setActionNotice(res.message);
      await loadData();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed to approve purchase order.");
    } finally {
      setBusyPoId(null);
    }
  };

  const handleCancelPo = async (po: PurchaseOrder) => {
    if (!session) return;
    setBusyPoId(po.id);
    setActionError(null);
    try {
      const res = await api.cancelPurchaseOrder(session.access_token, po.id);
      setActionNotice(res.message);
      await loadData();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed to cancel purchase order.");
    } finally {
      setBusyPoId(null);
    }
  };

  const openReceiveModal = (po: PurchaseOrder) => {
    const pharm = departments.find((d) => d.code === "PHARM") ?? departments[0];
    setReceiveTarget(po);
    setReceiveDeptId(pharm ? String(pharm.id) : "");
    setReceiveQty(po.quantity_ordered);
    setReceiveBatchNum("");
    setReceiveNotes("");
    setReceiveModalError(null);
  };

  const handleConfirmReceive = async () => {
    if (!session || !receiveTarget) return;
    setReceiveSubmitting(true);
    setReceiveModalError(null);
    setActionError(null);
    try {
      const res = await api.receivePurchaseOrder(session.access_token, receiveTarget.id, {
        quantity_received: receiveQty,
        department_id: receiveDeptId ? Number(receiveDeptId) : undefined,
        batch_number: receiveBatchNum.trim() || undefined,
        notes: receiveNotes.trim() || undefined,
      });
      setActionNotice(res.message);
      setReceiveTarget(null);
      await loadData();
    } catch (err) {
      setReceiveModalError(
        err instanceof Error ? err.message : "Failed to confirm purchase order receipt."
      );
    } finally {
      setReceiveSubmitting(false);
    }
  };

  const handleExportCsv = async (exportType: "recommendations" | "orders") => {
    if (!session) return;
    setExportingCsv(true);
    setActionError(null);
    try {
      const csv = await api.exportProcurementCsv(session.access_token, {
        exportType,
        horizonDays: Number(horizonDays),
        departmentId: selectedDeptId !== "ALL" ? Number(selectedDeptId) : undefined,
      });
      triggerCsvDownload(
        csv,
        `vitalmesh_${session.active_hospital.code.toLowerCase()}_procurement_${exportType}.csv`
      );
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "CSV export failed.");
    } finally {
      setExportingCsv(false);
    }
  };

  if (loading && !plan && orders.length === 0 && !ordersForbidden) {
    return <PageLoadingSkeleton />;
  }
  if (error) return <ErrorBanner message={error} onRetry={() => void loadData()} />;

  const activeOrders = orders.filter((o) =>
    ["DRAFT", "APPROVED", "SUBMITTED", "IN_TRANSIT", "DELAYED"].includes(o.status)
  );
  const historyOrders = orders.filter((o) => ["RECEIVED", "CANCELLED"].includes(o.status));

  const selectedOffer = draftTarget?.supplier_options.find(
    (o) => o.supplier_id === draftSupplierId
  );

  return (
    <div className="space-y-5">
      {/* Header */}
      <div className="flex flex-col justify-between gap-3 lg:flex-row lg:items-center">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-foreground">
            Procurement
          </h1>
          <p className="mt-0.5 text-sm text-muted-foreground">
            Plan external supplier orders for{" "}
            <span className="font-medium text-foreground">{session?.active_hospital.name}</span>{" "}
            when internal and partner-hospital transfers cannot cover demand.
          </p>
        </div>

        {!ordersForbidden && (
          <div className="flex flex-wrap items-center gap-2">
            <Select value={selectedDeptId} onValueChange={setSelectedDeptId}>
              <SelectTrigger className="h-8 w-[175px] text-xs" aria-label="Department scope">
                <SelectValue placeholder="All Departments" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="ALL">Hospital-Wide Scope</SelectItem>
                {departments.map((d) => (
                  <SelectItem key={d.id} value={String(d.id)}>
                    {d.name} ({d.code})
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>

            <Select value={horizonDays} onValueChange={setHorizonDays}>
              <SelectTrigger className="h-8 w-[135px] text-xs" aria-label="Planning horizon">
                <SelectValue placeholder="Horizon" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="14">14-Day Plan</SelectItem>
                <SelectItem value="30">30-Day Plan</SelectItem>
                <SelectItem value="60">60-Day Plan</SelectItem>
              </SelectContent>
            </Select>

            <Button
              size="sm"
              variant="outline"
              disabled={exportingCsv}
              onClick={() => void handleExportCsv("recommendations")}
              className="h-8 gap-1.5 text-xs"
            >
              <Download className="h-3.5 w-3.5" />
              Export Plan CSV
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={exportingCsv}
              onClick={() => void handleExportCsv("orders")}
              className="h-8 gap-1.5 text-xs"
            >
              <Download className="h-3.5 w-3.5" />
              Export POs CSV
            </Button>
          </div>
        )}
      </div>

      {/* Feedback Banners */}
      {actionNotice && (
        <div className="flex items-center justify-between gap-2 rounded-lg border border-teal-200 bg-teal-50/70 px-4 py-2.5 text-xs text-teal-950 dark:border-teal-800 dark:bg-teal-950/30 dark:text-teal-100">
          <div className="flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 shrink-0 text-teal-600 dark:text-teal-400" />
            <span>{actionNotice}</span>
          </div>
          <Button size="sm" variant="ghost" className="h-6 text-xs" onClick={() => setActionNotice(null)}>
            Dismiss
          </Button>
        </div>
      )}
      {actionError && (
        <div className="flex items-center justify-between gap-2 rounded-lg border border-red-200 bg-red-50 px-4 py-2.5 text-xs text-red-800 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200">
          <span>{actionError}</span>
          <Button size="sm" variant="ghost" className="h-6 text-xs" onClick={() => setActionError(null)}>
            Dismiss
          </Button>
        </div>
      )}

      {/* RBAC Guard for CLINICAL_VIEWER */}
      {ordersForbidden && session ? (
        <div className="space-y-4">
          <RoleRestrictedState
            title="Procurement Planning Restricted"
            requiredPermission="orders:read"
            currentRole={session.user.role}
            serverDetail={ordersForbidden}
          />
          {suppliersFallback.length > 0 && (
            <Card>
              <CardHeader>
                <CardTitle className="text-sm">
                  Contracted Suppliers Directory ({suppliersFallback.length})
                </CardTitle>
                <CardDescription className="text-xs">
                  Read-only supplier metadata visible under suppliers:read
                </CardDescription>
              </CardHeader>
              <CardContent className="px-0 pb-2">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Supplier</TableHead>
                      <TableHead>Tier</TableHead>
                      <TableHead className="text-right">Lead Time</TableHead>
                      <TableHead className="text-right">Distance</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {suppliersFallback.map((s) => (
                      <TableRow key={s.id}>
                        <TableCell className="text-xs font-medium">{s.name}</TableCell>
                        <TableCell>
                          <Badge variant="outline">{s.contract_tier}</Badge>
                        </TableCell>
                        <TableCell className="text-right font-mono text-xs">
                          {s.avg_lead_time_days}d
                        </TableCell>
                        <TableCell className="text-right font-mono text-xs">
                          {s.distance_to_hospital_km} km
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </CardContent>
            </Card>
          )}
        </div>
      ) : (
        plan && (
          <>
            {/* Summary KPI Cards */}
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <StatCard
                label="Estimated Purchasing Budget"
                value={formatCurrency(plan.summary.estimated_total_budget_usd)}
                sublabel={`${formatNumber(plan.summary.total_recommended_units)} units across ${plan.summary.recommendations_count} medicines`}
                icon={DollarSign}
                tone="teal"
              />
              <StatCard
                label="Urgent Recommendations"
                value={plan.summary.urgent_recommendations_count}
                sublabel={`${plan.summary.parallel_urgent_count} parallel urgent alongside transfers`}
                icon={AlertTriangle}
                tone={plan.summary.urgent_recommendations_count > 0 ? "critical" : "default"}
              />
              <StatCard
                label="Covered Before Purchasing"
                value={
                  plan.summary.covered_by_redistribution_count +
                  plan.summary.covered_by_incoming_count
                }
                sublabel={`${plan.summary.covered_by_redistribution_count} via transfers · ${plan.summary.covered_by_incoming_count} via confirmed incoming`}
                icon={ShieldCheck}
                tone="default"
              />
              <StatCard
                label="PO Pipeline & Suppliers"
                value={`${plan.summary.draft_pos_count} Draft / ${plan.summary.confirmed_incoming_pos_count} Active`}
                sublabel={`${plan.summary.received_pos_count} received · Avg supplier score ${plan.summary.avg_supplier_reliability_score}/100`}
                icon={Truck}
                tone="warning"
              />
            </div>

            <Tabs defaultValue="recommendations">
              <TabsList>
                <TabsTrigger value="recommendations">
                  Recommendations ({plan.recommendations.length})
                </TabsTrigger>
                <TabsTrigger value="active-orders">
                  Draft &amp; Active POs ({activeOrders.length})
                </TabsTrigger>
                <TabsTrigger value="history">
                  PO History ({historyOrders.length})
                </TabsTrigger>
                <TabsTrigger value="suppliers">
                  Supplier Comparison ({plan.supplier_scorecards.length})
                </TabsTrigger>
              </TabsList>

              {/* TAB 1: Purchase Recommendations */}
              <TabsContent value="recommendations">
                <Card>
                  <CardHeader className="space-y-3 pb-3">
                    <div className="flex flex-col justify-between gap-2 md:flex-row md:items-center">
                      <div>
                        <CardTitle className="text-sm">
                          Procurement Recommendations ({plan.recommendations.length})
                        </CardTitle>
                        <CardDescription className="text-xs">
                          Decision hierarchy: 1) Intra-hospital surplus → 2) Inter-hospital
                          exchange → 3) External procurement. Unapproved drafts are never counted as
                          guaranteed stock.
                        </CardDescription>
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        <div className="relative w-56">
                          <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-muted-foreground" />
                          <Input
                            value={searchInput}
                            onChange={(e) => setSearchInput(e.target.value)}
                            placeholder="Filter medicine or supplier..."
                            className="h-8 pl-8 text-xs"
                          />
                        </div>
                        <button
                          type="button"
                          onClick={() => setIncludeCovered((v) => !v)}
                          className={`h-8 rounded-md border px-2.5 text-xs font-medium transition-colors ${
                            includeCovered
                              ? "border-teal-600 bg-teal-600 text-white"
                              : "border-border bg-background text-muted-foreground hover:bg-muted/60"
                          }`}
                        >
                          {includeCovered ? "Showing Covered" : "Show Covered"}
                        </button>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5">
                      {(["ALL", "CRITICAL", "HIGH", "MODERATE", "LOW"] as UrgencyFilter[]).map(
                        (lvl) => (
                          <button
                            key={lvl}
                            type="button"
                            onClick={() => setUrgencyFilter(lvl)}
                            className={`rounded-md border px-2.5 py-1 text-xs font-medium transition-colors ${
                              urgencyFilter === lvl
                                ? "border-teal-600 bg-teal-600 text-white"
                                : "border-border bg-background text-muted-foreground hover:bg-muted/60 hover:text-foreground"
                            }`}
                          >
                            {lvl === "ALL" ? "All Urgencies" : lvl}
                          </button>
                        )
                      )}
                    </div>
                  </CardHeader>

                  <CardContent className="px-0 pb-2">
                    {plan.recommendations.length === 0 ? (
                      <EmptyState
                        icon={CheckCircle2}
                        title="No procurement orders required"
                        description="All medicines in this scope are covered by usable inventory, confirmed incoming stock, or feasible redistribution."
                      />
                    ) : (
                      <div className="overflow-x-auto">
                        <Table>
                          <TableHeader>
                            <TableRow>
                              <TableHead>Medicine &amp; Path</TableHead>
                              <TableHead className="text-right">Stock / Incoming</TableHead>
                              <TableHead className="text-right">Redistribution</TableHead>
                              <TableHead className="text-right">Order Qty &amp; Dates</TableHead>
                              <TableHead>Preferred Supplier</TableHead>
                              <TableHead>Risk &amp; Quantity Explanation</TableHead>
                              <TableHead className="text-right">Action</TableHead>
                            </TableRow>
                          </TableHeader>
                          <TableBody>
                            {plan.recommendations.map((rec) => {
                              const pathMeta = decisionPathBadge(rec.decision_path);
                              return (
                                <TableRow key={rec.medicine_id}>
                                  <TableCell className="align-top">
                                    <div className="flex items-center gap-1.5">
                                      <span className="font-medium text-foreground">
                                        {rec.medicine_name}
                                      </span>
                                      {rec.cold_chain_required && (
                                        <Snowflake className="h-3.5 w-3.5 text-sky-600 dark:text-sky-400" />
                                      )}
                                    </div>
                                    <p className="text-[11px] text-muted-foreground">
                                      {rec.strength} · {rec.dosage_form}
                                    </p>
                                    <div className="mt-1 flex flex-wrap items-center gap-1">
                                      <CriticalityBadge criticality={rec.criticality} />
                                      <Badge variant={urgencyBadgeVariant(rec.urgency_level)}>
                                        {rec.urgency_level}
                                      </Badge>
                                      <Badge variant={pathMeta.variant}>{pathMeta.label}</Badge>
                                    </div>
                                  </TableCell>

                                  <TableCell className="align-top text-right font-mono text-xs tabular-nums">
                                    <p className="font-semibold text-foreground">
                                      {formatNumber(rec.current_usable_stock)} u usable
                                    </p>
                                    <p className="text-[10px] text-muted-foreground">
                                      Burn: {rec.forecast_daily_avg.toFixed(1)}/d ·{" "}
                                      {rec.days_of_supply !== null
                                        ? `${rec.days_of_supply.toFixed(1)}d`
                                        : "∞"}
                                    </p>
                                    {(rec.confirmed_incoming_po_units > 0 ||
                                      rec.approved_incoming_transfer_units > 0) && (
                                      <p className="text-[10px] text-teal-700 dark:text-teal-400">
                                        In: {rec.confirmed_incoming_po_units} PO +{" "}
                                        {rec.approved_incoming_transfer_units} trf
                                      </p>
                                    )}
                                    {rec.draft_po_units > 0 && (
                                      <p className="text-[10px] text-amber-600 dark:text-amber-400">
                                        Draft: {rec.draft_po_units} u (unconfirmed)
                                      </p>
                                    )}
                                  </TableCell>

                                  <TableCell className="align-top text-right font-mono text-xs tabular-nums">
                                    <p className="text-foreground">
                                      Intra: {formatNumber(rec.feasible_intra_hospital_units)} u
                                    </p>
                                    <p className="text-muted-foreground">
                                      Inter: {formatNumber(rec.feasible_inter_hospital_units)} u
                                    </p>
                                    <p className="text-[10px] text-muted-foreground">
                                      Unmet: {formatNumber(rec.remaining_unmet_demand)} u
                                    </p>
                                  </TableCell>

                                  <TableCell className="align-top text-right font-mono text-xs tabular-nums">
                                    <p className="text-sm font-semibold text-foreground">
                                      {formatNumber(rec.recommended_order_qty)} u
                                    </p>
                                    <p className="text-[10px] text-muted-foreground">
                                      Order: {formatShortDate(rec.recommended_order_date)}
                                    </p>
                                    <p className="text-[10px] text-teal-700 dark:text-teal-400">
                                      ETA: {formatShortDate(rec.expected_delivery_date)}
                                    </p>
                                  </TableCell>

                                  <TableCell className="align-top text-xs">
                                    <p className="font-medium text-foreground">
                                      {rec.preferred_supplier_name}
                                    </p>
                                    <p className="font-mono text-[11px] text-muted-foreground">
                                      Score {rec.preferred_supplier_reliability}/100 ·{" "}
                                      {rec.preferred_supplier_lead_days}d eff.
                                    </p>
                                    <p className="mt-0.5 font-mono font-semibold text-foreground">
                                      {formatCurrency(rec.estimated_purchase_cost_usd)}
                                    </p>
                                  </TableCell>

                                  <TableCell className="max-w-[290px] align-top text-xs">
                                    <p className="font-medium text-foreground">
                                      {rec.shortage_risk_if_no_action}
                                    </p>
                                    <p className="mt-0.5 text-[11px] leading-snug text-muted-foreground">
                                      {rec.quantity_explanation}
                                    </p>
                                  </TableCell>

                                  <TableCell className="align-top text-right">
                                    <div className="flex flex-col items-end gap-1.5">
                                      {rec.recommended_order_qty > 0 ? (
                                        <Button
                                          size="sm"
                                          disabled={!canWriteOrders || rec.has_existing_draft_po}
                                          onClick={() => openDraftModal(rec)}
                                          title={
                                            rec.has_existing_draft_po
                                              ? "A draft PO is already pending for this medicine"
                                              : "Compare suppliers and draft purchase order"
                                          }
                                          className="h-8 gap-1.5 bg-teal-600 text-xs text-white hover:bg-teal-700"
                                        >
                                          <FilePlus2 className="h-3.5 w-3.5" />
                                          {rec.has_existing_draft_po ? "Draft Exists" : "Draft PO"}
                                        </Button>
                                      ) : (
                                        <span className="text-[11px] text-muted-foreground">
                                          Covered
                                        </span>
                                      )}
                                      <Button
                                        size="sm"
                                        variant="ghost"
                                        onClick={() =>
                                          void explainRecommendation(
                                            `Why is ${rec.recommended_order_qty} units of ${rec.medicine_name} recommended for procurement?`,
                                            {
                                              recommendation_type: "procurement",
                                              medicine_id: rec.medicine_id,
                                              medicine_name: rec.medicine_name,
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
              </TabsContent>

              {/* TAB 2: Draft & Active PO Workflow */}
              <TabsContent value="active-orders">
                <Card>
                  <CardHeader>
                    <CardTitle className="text-sm">
                      Draft &amp; Active Purchase Orders ({activeOrders.length})
                    </CardTitle>
                    <CardDescription className="text-xs">
                      Approve draft POs to commit incoming supply, then confirm delivery receipt to
                      atomically credit hospital FEFO inventory.
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="px-0 pb-2">
                    {activeOrders.length === 0 ? (
                      <EmptyState
                        title="No draft or active purchase orders"
                        description="Create a draft purchase order from the Recommendations tab."
                      />
                    ) : (
                      <div className="overflow-x-auto">
                        <Table>
                          <TableHeader>
                            <TableRow>
                              <TableHead>PO Number</TableHead>
                              <TableHead>Medicine</TableHead>
                              <TableHead>Supplier</TableHead>
                              <TableHead>Priority</TableHead>
                              <TableHead className="text-right">Qty / Cost</TableHead>
                              <TableHead>Expected Delivery</TableHead>
                              <TableHead>Status</TableHead>
                              <TableHead className="text-right">Workflow Actions</TableHead>
                            </TableRow>
                          </TableHeader>
                          <TableBody>
                            {activeOrders.map((po) => {
                              const isBusy = busyPoId === po.id;
                              return (
                                <TableRow key={po.id}>
                                  <TableCell>
                                    <p className="font-mono font-semibold text-foreground">
                                      {po.po_number}
                                    </p>
                                    <p className="text-[11px] text-muted-foreground">
                                      {po.created_by_email}
                                    </p>
                                  </TableCell>
                                  <TableCell>
                                    <p className="font-medium text-foreground">
                                      {po.medicine_name}
                                    </p>
                                    <div className="mt-0.5">
                                      <CriticalityBadge criticality={po.criticality} />
                                    </div>
                                  </TableCell>
                                  <TableCell className="text-xs text-muted-foreground">
                                    {po.supplier_name}
                                    <p className="font-mono text-[10px]">
                                      {po.distance_km} km · {po.lead_time_days}d lead
                                    </p>
                                  </TableCell>
                                  <TableCell>
                                    <Badge
                                      variant={
                                        po.priority === "EMERGENCY"
                                          ? "critical"
                                          : po.priority === "EXPEDITED"
                                            ? "warning"
                                            : "outline"
                                      }
                                    >
                                      {po.priority}
                                    </Badge>
                                  </TableCell>
                                  <TableCell className="text-right font-mono text-xs tabular-nums">
                                    <p className="font-semibold text-foreground">
                                      {formatNumber(po.quantity_ordered)} u
                                    </p>
                                    <p className="text-muted-foreground">
                                      {formatCurrency(po.total_cost_usd)}
                                    </p>
                                  </TableCell>
                                  <TableCell className="font-mono text-xs tabular-nums">
                                    {formatShortDate(po.expected_delivery_date)}
                                  </TableCell>
                                  <TableCell>
                                    <OperationStatusBadge status={po.status} />
                                  </TableCell>
                                  <TableCell className="text-right">
                                    <div className="flex justify-end gap-1.5">
                                      {po.status === "DRAFT" && (
                                        <Button
                                          size="sm"
                                          disabled={!canWriteOrders || isBusy}
                                          onClick={() => void handleApprovePo(po)}
                                          className="h-7 gap-1 bg-teal-600 text-xs text-white hover:bg-teal-700"
                                        >
                                          <ClipboardCheck className="h-3.5 w-3.5" />
                                          Approve
                                        </Button>
                                      )}
                                      {["APPROVED", "SUBMITTED", "IN_TRANSIT", "DELAYED"].includes(
                                        po.status
                                      ) && (
                                        <Button
                                          size="sm"
                                          disabled={!canWriteOrders || isBusy}
                                          onClick={() => openReceiveModal(po)}
                                          className="h-7 gap-1 bg-emerald-600 text-xs text-white hover:bg-emerald-700"
                                        >
                                          <PackageCheck className="h-3.5 w-3.5" />
                                          Confirm Receipt
                                        </Button>
                                      )}
                                      {["DRAFT", "APPROVED", "SUBMITTED"].includes(po.status) && (
                                        <Button
                                          size="sm"
                                          variant="outline"
                                          disabled={!canWriteOrders || isBusy}
                                          onClick={() => void handleCancelPo(po)}
                                          className="h-7 gap-1 text-xs text-red-600 hover:text-red-700"
                                        >
                                          <XCircle className="h-3.5 w-3.5" />
                                          Cancel
                                        </Button>
                                      )}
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
              </TabsContent>

              {/* TAB 3: PO History */}
              <TabsContent value="history">
                <Card>
                  <CardHeader>
                    <CardTitle className="text-sm">
                      Purchase Order History ({historyOrders.length})
                    </CardTitle>
                    <CardDescription className="text-xs">
                      Completed receipts and cancelled purchase orders for {plan.hospital_code}
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="px-0 pb-2">
                    {historyOrders.length === 0 ? (
                      <EmptyState
                        title="No historical purchase orders yet"
                        description="Received and cancelled purchase orders will appear here."
                      />
                    ) : (
                      <Table>
                        <TableHeader>
                          <TableRow>
                            <TableHead>PO Number</TableHead>
                            <TableHead>Medicine</TableHead>
                            <TableHead>Supplier</TableHead>
                            <TableHead className="text-right">Qty</TableHead>
                            <TableHead className="text-right">Total Cost</TableHead>
                            <TableHead>Expected / Actual</TableHead>
                            <TableHead>Status</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {historyOrders.map((po) => (
                            <TableRow key={po.id}>
                              <TableCell className="font-mono text-xs font-semibold">
                                {po.po_number}
                              </TableCell>
                              <TableCell className="text-xs font-medium">
                                {po.medicine_name}
                              </TableCell>
                              <TableCell className="text-xs text-muted-foreground">
                                {po.supplier_name}
                              </TableCell>
                              <TableCell className="text-right font-mono text-xs tabular-nums">
                                {formatNumber(po.quantity_ordered)}
                              </TableCell>
                              <TableCell className="text-right font-mono text-xs font-semibold tabular-nums">
                                {formatCurrency(po.total_cost_usd)}
                              </TableCell>
                              <TableCell className="font-mono text-xs tabular-nums">
                                <p>Exp: {formatShortDate(po.expected_delivery_date)}</p>
                                <p className="text-[10px] text-muted-foreground">
                                  Act:{" "}
                                  {po.actual_delivery_date
                                    ? formatShortDate(po.actual_delivery_date)
                                    : "—"}
                                </p>
                              </TableCell>
                              <TableCell>
                                <OperationStatusBadge status={po.status} />
                              </TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    )}
                  </CardContent>
                </Card>
              </TabsContent>

              {/* TAB 4: Supplier Comparison & Reliability Scoring */}
              <TabsContent value="suppliers">
                <Card>
                  <CardHeader>
                    <CardTitle className="text-sm">
                      Supplier Reliability &amp; Lead-Time Comparison (
                      {plan.supplier_scorecards.length})
                    </CardTitle>
                    <CardDescription className="text-xs">
                      Deterministic reliability score (0–100) computed from simulated delivery
                      history, fulfilment rate, and average delays to {session?.active_hospital.city}
                      , {session?.active_hospital.state}
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="px-0 pb-2">
                    <div className="overflow-x-auto">
                      <Table>
                        <TableHeader>
                          <TableRow>
                            <TableHead>Supplier</TableHead>
                            <TableHead>Tier &amp; Cold Chain</TableHead>
                            <TableHead className="text-right">Base / Eff. Lead</TableHead>
                            <TableHead className="text-right">Avg Delay</TableHead>
                            <TableHead className="text-right">On-Time / Fulfilment</TableHead>
                            <TableHead className="text-right">History</TableHead>
                            <TableHead>Reliability Score</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {plan.supplier_scorecards.map((sup) => (
                            <TableRow key={sup.supplier_id}>
                              <TableCell>
                                <p className="font-medium text-foreground">{sup.supplier_name}</p>
                                <p className="flex items-center gap-1 text-[11px] text-muted-foreground">
                                  <MapPin className="h-3 w-3" />
                                  {sup.city}, {sup.state} ({sup.distance_km} km)
                                </p>
                              </TableCell>
                              <TableCell>
                                <div className="flex flex-wrap items-center gap-1">
                                  <Badge
                                    variant={sup.contract_tier === "PRIMARY" ? "teal" : "outline"}
                                  >
                                    {sup.contract_tier}
                                  </Badge>
                                  {sup.cold_chain_capable ? (
                                    <Badge variant="info" className="gap-1">
                                      <Snowflake className="h-3 w-3" /> Cold Chain
                                    </Badge>
                                  ) : (
                                    <Badge variant="outline">Ambient</Badge>
                                  )}
                                </div>
                              </TableCell>
                              <TableCell className="text-right font-mono text-xs tabular-nums">
                                <p className="font-semibold text-foreground">
                                  {sup.effective_lead_time_days}d eff.
                                </p>
                                <p className="text-[10px] text-muted-foreground">
                                  Base {sup.avg_lead_time_days}d ({sup.min_lead_time_days}–
                                  {sup.max_lead_time_days}d)
                                </p>
                              </TableCell>
                              <TableCell className="text-right font-mono text-xs tabular-nums">
                                <span
                                  className={
                                    sup.avg_delay_days > 1.0
                                      ? "font-semibold text-red-600 dark:text-red-400"
                                      : "text-foreground"
                                  }
                                >
                                  +{sup.avg_delay_days}d
                                </span>
                              </TableCell>
                              <TableCell className="text-right font-mono text-xs tabular-nums">
                                <p className="font-medium text-foreground">
                                  {sup.on_time_rate_pct}% on-time
                                </p>
                                <p className="text-[10px] text-muted-foreground">
                                  {sup.fulfilment_rate_pct}% fulfilment
                                </p>
                              </TableCell>
                              <TableCell className="text-right font-mono text-xs tabular-nums text-muted-foreground">
                                {sup.delivered_orders}/{sup.total_orders_evaluated} POs
                                {sup.delayed_orders > 0 && (
                                  <p className="text-[10px] text-amber-600 dark:text-amber-400">
                                    {sup.delayed_orders} delayed
                                  </p>
                                )}
                              </TableCell>
                              <TableCell>
                                <div className="w-28 space-y-1">
                                  <div className="flex items-center justify-between font-mono text-xs">
                                    <span className="font-semibold text-foreground">
                                      {sup.reliability_score}
                                    </span>
                                    <span className="text-[10px] text-muted-foreground">/ 100</span>
                                  </div>
                                  <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
                                    <div
                                      className={`h-full rounded-full ${reliabilityBarColor(
                                        sup.reliability_score
                                      )}`}
                                      style={{ width: `${sup.reliability_score}%` }}
                                    />
                                  </div>
                                </div>
                              </TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </div>
                  </CardContent>
                </Card>
              </TabsContent>
            </Tabs>
          </>
        )
      )}

      {/* Modal 1: Draft Purchase Order with Live Supplier Comparison */}
      {draftTarget && (
        <ModalShell
          open={true}
          onClose={() => !draftSubmitting && setDraftTarget(null)}
          title={`Draft Purchase Order — ${draftTarget.medicine_name}`}
          description="Compare eligible suppliers by reliability, effective lead time, and estimated cost. Draft POs do not credit inventory until approved and received."
        >
          <div className="space-y-4 text-xs">
            <div className="rounded-md border border-border bg-muted/40 p-3 space-y-1">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-foreground">
                  {draftTarget.medicine_name} ({draftTarget.strength})
                </span>
                <Badge variant={urgencyBadgeVariant(draftTarget.urgency_level)}>
                  {draftTarget.urgency_level}
                </Badge>
              </div>
              <p className="text-[11px] text-muted-foreground">{draftTarget.quantity_explanation}</p>
            </div>

            <div className="space-y-1.5">
              <label className="font-medium text-foreground">
                Select Supplier (Ranked by Reliability, Lead Time &amp; Cost)
              </label>
              <div className="max-h-44 overflow-y-auto rounded-md border border-border divide-y divide-border">
                {draftTarget.supplier_options.map((opt) => {
                  const selected = opt.supplier_id === draftSupplierId;
                  return (
                    <button
                      key={opt.supplier_id}
                      type="button"
                      disabled={!opt.eligible}
                      onClick={() => setDraftSupplierId(opt.supplier_id)}
                      className={`flex w-full items-center justify-between px-3 py-2 text-left transition-colors ${
                        !opt.eligible
                          ? "cursor-not-allowed bg-muted/30 opacity-50"
                          : selected
                            ? "bg-teal-50/80 dark:bg-teal-950/30"
                            : "hover:bg-muted/40"
                      }`}
                    >
                      <div>
                        <p className="font-medium text-foreground">
                          {opt.supplier_name}{" "}
                          <span className="font-mono text-[10px] text-muted-foreground">
                            ({opt.contract_tier})
                          </span>
                        </p>
                        <p className="text-[10px] text-muted-foreground">
                          {opt.eligible
                            ? `Reliability ${opt.reliability_score}/100 · ${opt.effective_lead_time_days}d eff. lead (avg +${opt.avg_delay_days}d delay) · ETA ${formatShortDate(opt.expected_delivery_date)}`
                            : opt.ineligible_reason}
                        </p>
                      </div>
                      <div className="text-right font-mono">
                        <p className="font-semibold text-foreground">
                          {formatCurrency(opt.estimated_unit_cost_usd)}/u
                        </p>
                        <p className="text-[10px] text-muted-foreground">
                          {formatCurrency(opt.estimated_unit_cost_usd * draftQty)}
                        </p>
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <label className="font-medium text-foreground" htmlFor="po-qty-input">
                  Order Quantity ({draftTarget.unit_of_measure})
                </label>
                <Input
                  id="po-qty-input"
                  type="number"
                  min={1}
                  value={draftQty}
                  onChange={(e) => setDraftQty(Math.max(1, Number(e.target.value) || 1))}
                  className="h-9 font-mono text-xs"
                />
              </div>
              <div className="space-y-1">
                <label className="font-medium text-foreground">Priority</label>
                <Select
                  value={draftPriority}
                  onValueChange={(v) =>
                    setDraftPriority(v as "EMERGENCY" | "EXPEDITED" | "STANDARD")
                  }
                >
                  <SelectTrigger className="h-9 text-xs">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="EMERGENCY">EMERGENCY</SelectItem>
                    <SelectItem value="EXPEDITED">EXPEDITED</SelectItem>
                    <SelectItem value="STANDARD">STANDARD</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            </div>

            {selectedOffer && (
              <div className="flex items-center justify-between rounded-md bg-muted/50 px-3 py-2 font-mono text-xs">
                <span>Estimated PO Total:</span>
                <span className="font-semibold text-foreground">
                  {formatCurrency(selectedOffer.estimated_unit_cost_usd * draftQty)}
                </span>
              </div>
            )}

            <div className="space-y-1">
              <label className="font-medium text-foreground" htmlFor="po-notes-input">
                Procurement Notes
              </label>
              <Input
                id="po-notes-input"
                value={draftNotes}
                onChange={(e) => setDraftNotes(e.target.value)}
                className="h-9 text-xs"
              />
            </div>

            {draftModalError && (
              <div className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700 dark:border-red-900 dark:bg-red-950/40 dark:text-red-300">
                {draftModalError}
              </div>
            )}

            <div className="flex justify-end gap-2 pt-2">
              <Button
                variant="outline"
                size="sm"
                disabled={draftSubmitting}
                onClick={() => setDraftTarget(null)}
              >
                Cancel
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={draftSubmitting || draftQty <= 0}
                onClick={() => void handleSubmitDraftPo(false)}
              >
                {draftSubmitting ? "Saving..." : "Save as Draft PO"}
              </Button>
              <Button
                size="sm"
                disabled={draftSubmitting || draftQty <= 0}
                onClick={() => void handleSubmitDraftPo(true)}
                className="bg-teal-600 text-white hover:bg-teal-700"
              >
                {draftSubmitting ? "Submitting..." : "Create & Approve PO"}
              </Button>
            </div>
          </div>
        </ModalShell>
      )}

      {/* Modal 2: Simulated Confirmed Receipt */}
      {receiveTarget && (
        <ModalShell
          open={true}
          onClose={() => !receiveSubmitting && setReceiveTarget(null)}
          title={`Confirm Delivery Receipt — ${receiveTarget.po_number}`}
          description="Atomically credits received units as a new FEFO inventory batch and logs an audit entry."
        >
          <div className="space-y-4 text-xs">
            <div className="rounded-md border border-border bg-muted/40 p-3 space-y-1">
              <p className="font-semibold text-foreground">
                {receiveTarget.medicine_name} · {formatNumber(receiveTarget.quantity_ordered)} units
                ordered
              </p>
              <p className="text-muted-foreground">
                Supplier: {receiveTarget.supplier_name} · Expected{" "}
                {formatShortDate(receiveTarget.expected_delivery_date)}
              </p>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <label className="font-medium text-foreground">Receiving Department</label>
                <Select value={receiveDeptId} onValueChange={setReceiveDeptId}>
                  <SelectTrigger className="h-9 text-xs">
                    <SelectValue placeholder="Select department" />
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
                <label className="font-medium text-foreground" htmlFor="rcv-qty-input">
                  Quantity Received
                </label>
                <Input
                  id="rcv-qty-input"
                  type="number"
                  min={1}
                  value={receiveQty}
                  onChange={(e) => setReceiveQty(Math.max(1, Number(e.target.value) || 1))}
                  className="h-9 font-mono text-xs"
                />
              </div>
            </div>

            <div className="space-y-1">
              <label className="font-medium text-foreground" htmlFor="rcv-batch-input">
                Lot / Batch Number (optional — auto-generated if blank)
              </label>
              <Input
                id="rcv-batch-input"
                value={receiveBatchNum}
                onChange={(e) => setReceiveBatchNum(e.target.value)}
                placeholder="e.g. LOT-2026-PHARM-01"
                className="h-9 font-mono text-xs"
              />
            </div>

            <div className="space-y-1">
              <label className="font-medium text-foreground" htmlFor="rcv-notes-input">
                Receipt Inspection Notes
              </label>
              <Input
                id="rcv-notes-input"
                value={receiveNotes}
                onChange={(e) => setReceiveNotes(e.target.value)}
                placeholder="Cold-chain seal verified, lot intact"
                className="h-9 text-xs"
              />
            </div>

            {receiveModalError && (
              <div className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700 dark:border-red-900 dark:bg-red-950/40 dark:text-red-300">
                {receiveModalError}
              </div>
            )}

            <div className="flex justify-end gap-2 pt-2">
              <Button
                variant="outline"
                size="sm"
                disabled={receiveSubmitting}
                onClick={() => setReceiveTarget(null)}
              >
                Cancel
              </Button>
              <Button
                size="sm"
                disabled={receiveSubmitting || receiveQty <= 0}
                onClick={() => void handleConfirmReceive()}
                className="gap-1.5 bg-emerald-600 text-white hover:bg-emerald-700"
              >
                <PackageCheck className="h-3.5 w-3.5" />
                {receiveSubmitting ? "Crediting Inventory..." : "Confirm Receipt & Credit Stock"}
              </Button>
            </div>
          </div>
        </ModalShell>
      )}
    </div>
  );
}
