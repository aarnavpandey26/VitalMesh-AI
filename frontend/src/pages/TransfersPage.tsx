import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  ArrowDownLeft,
  ArrowRight,
  ArrowUpRight,
  CheckCircle2,
  History,
  Lock,
  Plus,
  RefreshCw,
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
import { ApiError, api } from "@/lib/api";
import { formatCurrency, formatDateTime, formatNumber, formatShortDate } from "@/lib/utils";
import type {
  ExternalForecastImpact,
  NetworkHospitalNode,
  TransferRequest,
  UnresolvedShortageExchangePlan,
} from "@/types/api";

function ExternalStatusBadge({ status }: { status: string }) {
  switch (status) {
    case "COMPLETED":
      return <Badge variant="success">Completed</Badge>;
    case "RECEIVED":
      return <Badge variant="teal">Received</Badge>;
    case "DISPATCHED":
    case "IN_TRANSIT":
      return <Badge variant="info">Dispatched</Badge>;
    case "APPROVED":
      return <Badge variant="warning">Approved · Reserved</Badge>;
    case "REJECTED":
      return <Badge variant="critical">Rejected</Badge>;
    default:
      return <Badge variant="outline">Requested</Badge>;
  }
}

export function TransfersPage() {
  const { session, hasPermission } = useAuth();
  const canWrite = hasPermission("transfers:write");

  const [incoming, setIncoming] = useState<TransferRequest[]>([]);
  const [outgoing, setOutgoing] = useState<TransferRequest[]>([]);
  const [networkPeers, setNetworkPeers] = useState<NetworkHospitalNode[]>([]);
  const [statusFilter, setStatusFilter] = useState("ALL");
  const [activeTab, setActiveTab] = useState("incoming");
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [forbiddenDetail, setForbiddenDetail] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [banner, setBanner] = useState<{
    message: string;
    impact?: ExternalForecastImpact;
    rematch?: UnresolvedShortageExchangePlan | null;
  } | null>(null);

  // New request modal
  const [createOpen, setCreateOpen] = useState(false);
  const [reqPeerId, setReqPeerId] = useState("");
  const [reqMedId, setReqMedId] = useState("");
  const [reqQty, setReqQty] = useState("15");
  const [reqUrgency, setReqUrgency] = useState("URGENT");
  const [reqReason, setReqReason] = useState("");
  const [reqError, setReqError] = useState<string | null>(null);

  // Action modals
  const [approveTarget, setApproveTarget] = useState<TransferRequest | null>(null);
  const [approveQty, setApproveQty] = useState("");
  const [approveNote, setApproveNote] = useState("");

  const [rejectTarget, setRejectTarget] = useState<TransferRequest | null>(null);
  const [rejectReason, setRejectReason] = useState("");

  const [receiveTarget, setReceiveTarget] = useState<TransferRequest | null>(null);
  const [receiveQty, setReceiveQty] = useState("");
  const [receiveNote, setReceiveNote] = useState("");

  const [historyTarget, setHistoryTarget] = useState<TransferRequest | null>(null);

  const loadData = useCallback(async () => {
    if (!session) return;
    setLoading(true);
    setError(null);
    setForbiddenDetail(null);
    try {
      const st = statusFilter === "ALL" ? undefined : statusFilter;
      const [inList, outList, netRes] = await Promise.all([
        api.getTransfers(session.access_token, { direction: "INCOMING", status: st }),
        api.getTransfers(session.access_token, { direction: "OUTGOING", status: st }),
        api.getHospitalNetwork(session.access_token, { onlyAvailable: true }),
      ]);
      setIncoming(inList);
      setOutgoing(outList);
      setNetworkPeers(netRes.nodes.filter((n) => !n.is_active_hospital));
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) {
        setForbiddenDetail(err.detail);
        setIncoming([]);
        setOutgoing([]);
      } else {
        setError(err instanceof Error ? err.message : "Failed to load transfer requests.");
      }
    } finally {
      setLoading(false);
    }
  }, [session, statusFilter]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  // Manual inter-hospital request helpers
  const selectedPeer = networkPeers.find((p) => String(p.id) === reqPeerId);
  const peerShareableMeds = selectedPeer?.shareable_medicines ?? [];

  const openCreateModal = () => {
    setReqError(null);
    const firstPeer = networkPeers[0];
    setReqPeerId(firstPeer ? String(firstPeer.id) : "");
    setReqMedId(
      firstPeer?.shareable_medicines[0] ? String(firstPeer.shareable_medicines[0].medicine_id) : ""
    );
    setReqQty("12");
    setReqUrgency("URGENT");
    setReqReason("Cover unresolved hospital shortage from peer transferable surplus.");
    setCreateOpen(true);
  };

  useEffect(() => {
    if (!createOpen) return;
    if (!peerShareableMeds.some((m) => String(m.medicine_id) === reqMedId)) {
      setReqMedId(peerShareableMeds[0] ? String(peerShareableMeds[0].medicine_id) : "");
    }
  }, [reqPeerId, createOpen]);

  const handleCreateSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!session) return;
    setReqError(null);
    if (!reqPeerId || !reqMedId) {
      setReqError("Select a peer donor hospital with available shareable surplus.");
      return;
    }
    try {
      const created = await api.createExternalTransfer(session.access_token, {
        source_hospital_id: Number(reqPeerId),
        medicine_id: Number(reqMedId),
        quantity_requested: Number(reqQty),
        urgency: reqUrgency,
        reason: reqReason.trim(),
      });
      setCreateOpen(false);
      setActiveTab("outgoing");
      setBanner({
        message: `Submitted outgoing proposal ${created.transfer_code} to ${created.source_hospital_code} (${created.quantity_requested} units). Requires donor approval.`,
      });
      await loadData();
    } catch (err) {
      setReqError(err instanceof Error ? err.message : "Failed to create transfer request.");
    }
  };

  // Lifecycle action handlers
  const handleApproveSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!session || !approveTarget) return;
    setError(null);
    try {
      const res = await api.approveExternalTransfer(session.access_token, approveTarget.id, {
        quantity_approved: Number(approveQty),
        note: approveNote.trim() || undefined,
      });
      setBanner({
        message: `Approved ${res.transfer.transfer_code} and reserved ${res.transfer.quantity_reserved} unit(s) on batch ${res.transfer.batch_number ?? "assigned"}.`,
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
      const res = await api.rejectExternalTransfer(session.access_token, rejectTarget.id, {
        rejection_reason: rejectReason.trim(),
      });
      setBanner({
        message: `Rejected ${res.transfer.transfer_code} and released any held stock reservation.${
          res.rematch_plan && res.rematch_plan.selected_donors.length > 0
            ? ` Automatic rematch found ${res.rematch_plan.selected_donors.length} alternative donor hospital(s) (${res.rematch_plan.external_coverable_units} u).`
            : ""
        }`,
        impact: res.forecast_impact,
        rematch: res.rematch_plan,
      });
      setRejectTarget(null);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Rejection failed.");
      setRejectTarget(null);
    }
  };

  const handleRematch = async (tr: TransferRequest) => {
    if (!session) return;
    setBusyId(tr.id);
    setError(null);
    try {
      const created = await api.rematchRejectedTransfer(session.access_token, tr.id);
      setBanner({
        message: `Submitted ${created.length} automatically rematched proposal(s) (${created
          .map((c) => `${c.transfer_code} → ${c.source_hospital_code}`)
          .join(", ")}) replacing rejected ${tr.transfer_code}.`,
      });
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Rematch failed.");
    } finally {
      setBusyId(null);
    }
  };

  const handleDispatch = async (tr: TransferRequest) => {
    if (!session) return;
    setBusyId(tr.id);
    setError(null);
    try {
      const res = await api.dispatchExternalTransfer(session.access_token, tr.id, {});
      setBanner({
        message: `Dispatched ${res.transfer.transfer_code}: deducted ${res.transfer.quantity_dispatched} units from ${res.transfer.source_hospital_code}.`,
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
      const res = await api.receiveExternalTransfer(session.access_token, receiveTarget.id, {
        quantity_received: Number(receiveQty),
        note: receiveNote.trim() || undefined,
      });
      setBanner({
        message: `Confirmed receipt of ${res.transfer.quantity_received} units into ${res.transfer.destination_hospital_code}. Forecasts recalculated.`,
        impact: res.forecast_impact,
      });
      setReceiveTarget(null);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Receipt confirmation failed.");
      setReceiveTarget(null);
    }
  };

  const handleComplete = async (tr: TransferRequest) => {
    if (!session) return;
    setBusyId(tr.id);
    setError(null);
    try {
      const res = await api.completeExternalTransfer(session.access_token, tr.id, {});
      setBanner({
        message: `Completed inter-hospital transfer ${res.transfer.transfer_code}.`,
        impact: res.forecast_impact,
      });
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Completion failed.");
    } finally {
      setBusyId(null);
    }
  };

  if (loading && incoming.length === 0 && outgoing.length === 0 && !forbiddenDetail) {
    return <PageLoadingSkeleton />;
  }

  const totalReserved = incoming.reduce(
    (acc, tr) => acc + (tr.status === "APPROVED" ? tr.quantity_reserved : 0),
    0
  );

  const renderTransferTable = (rows: TransferRequest[], mode: "incoming" | "outgoing") => {
    if (rows.length === 0) {
      return (
        <EmptyState
          title={`No ${mode} transfer requests`}
          description={
            mode === "incoming"
              ? "No peer hospitals are currently requesting surplus from your hospital for this filter."
              : "You have not submitted outgoing requests to peer hospitals for this filter."
          }
          actionLabel={statusFilter !== "ALL" ? "Show all statuses" : undefined}
          onAction={statusFilter !== "ALL" ? () => setStatusFilter("ALL") : undefined}
        />
      );
    }

    return (
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Transfer</TableHead>
            <TableHead>Route &amp; Transit</TableHead>
            <TableHead>Medicine &amp; Batch</TableHead>
            <TableHead className="text-right">Req / Appr / Recv</TableHead>
            <TableHead>Status</TableHead>
            <TableHead className="text-right">Actions</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((tr) => (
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
                  {tr.rematch_parent_id && (
                    <Badge variant="teal" className="text-[10px]">
                      Rematch
                    </Badge>
                  )}
                </div>
                <p className="mt-0.5 text-[10px] text-muted-foreground">
                  {formatDateTime(tr.updated_at)}
                </p>
              </TableCell>

              <TableCell>
                <div className="flex items-center gap-1.5 font-mono text-xs font-semibold text-foreground">
                  <Badge variant="outline">{tr.source_hospital_code}</Badge>
                  <ArrowRight className="h-3 w-3 text-muted-foreground" />
                  <Badge variant="teal">{tr.destination_hospital_code}</Badge>
                </div>
                <p className="mt-0.5 font-mono text-[10px] text-muted-foreground tabular-nums">
                  {tr.distance_km} km · ~{tr.estimated_transit_hours}h ·{" "}
                  {formatCurrency(tr.transport_cost_usd)}
                </p>
              </TableCell>

              <TableCell>
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="font-medium text-foreground">{tr.medicine_name}</span>
                  <CriticalityBadge criticality={tr.criticality} />
                  {tr.cold_chain_required && <Snowflake className="h-3 w-3 text-sky-600" />}
                </div>
                <p className="font-mono text-[10px] text-muted-foreground">
                  {tr.strength} · {tr.batch_number ?? "Pending lot"}
                  {tr.donor_expiry_date ? ` · Exp ${formatShortDate(tr.donor_expiry_date)}` : ""}
                </p>
              </TableCell>

              <TableCell className="text-right font-mono text-xs tabular-nums">
                <span className="font-semibold text-foreground">{tr.quantity_requested}</span>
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
                <ExternalStatusBadge status={tr.status} />
                {tr.rejection_reason && (
                  <p className="mt-0.5 max-w-[170px] truncate text-[10px] text-rose-600 dark:text-rose-400">
                    {tr.rejection_reason}
                  </p>
                )}
              </TableCell>

              <TableCell className="text-right">
                <div className="inline-flex flex-wrap items-center justify-end gap-1">
                  {/* Donor actions on Incoming requests */}
                  {canWrite &&
                    tr.can_approve_or_dispatch &&
                    (tr.status === "REQUESTED" || tr.status === "PENDING_APPROVAL") && (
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

                  {canWrite && tr.can_approve_or_dispatch && tr.status === "APPROVED" && (
                    <>
                      <Button
                        size="sm"
                        disabled={busyId === tr.id}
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

                  {/* Recipient actions on Outgoing requests */}
                  {canWrite &&
                    tr.can_receive_or_complete &&
                    (tr.status === "REQUESTED" || tr.status === "PENDING_APPROVAL") && (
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
                    )}

                  {canWrite &&
                    tr.can_receive_or_complete &&
                    (tr.status === "DISPATCHED" || tr.status === "IN_TRANSIT") && (
                      <Button
                        size="sm"
                        onClick={() => {
                          setReceiveTarget(tr);
                          setReceiveQty(
                            String(tr.quantity_dispatched || tr.quantity_approved || tr.quantity_requested)
                          );
                          setReceiveNote("");
                        }}
                      >
                        Confirm Receipt
                      </Button>
                    )}

                  {canWrite && tr.can_receive_or_complete && tr.status === "RECEIVED" && (
                    <Button
                      size="sm"
                      disabled={busyId === tr.id}
                      onClick={() => void handleComplete(tr)}
                    >
                      <CheckCircle2 className="h-3.5 w-3.5" />
                      Complete
                    </Button>
                  )}

                  {canWrite && tr.can_receive_or_complete && tr.status === "REJECTED" && (
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={busyId === tr.id}
                      onClick={() => void handleRematch(tr)}
                    >
                      <RefreshCw className="h-3.5 w-3.5" />
                      Rematch Donor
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
    );
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-lg font-semibold tracking-tight text-foreground">
              Transfer Requests
            </h1>
            <Badge variant="teal">{session?.active_hospital.code}</Badge>
          </div>
          <p className="text-xs text-muted-foreground">
            Hospital-scoped incoming &amp; outgoing inter-hospital exchange workflow with atomic
            stock reservations, simulated courier dispatch, and automatic rematch on rejection.
          </p>
        </div>

        {!forbiddenDetail && (
          <div className="flex flex-wrap items-center gap-2">
            <Select value={statusFilter} onValueChange={setStatusFilter}>
              <SelectTrigger className="w-[170px]" aria-label="Filter transfer status">
                <SelectValue placeholder="All statuses" />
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
            {canWrite && (
              <Button size="sm" onClick={openCreateModal}>
                <Plus className="h-3.5 w-3.5" />
                New Request
              </Button>
            )}
          </div>
        )}
      </div>

      {forbiddenDetail && session ? (
        <RoleRestrictedState
          title="Transfer Requests Restricted"
          requiredPermission="transfers:read"
          currentRole={session.user.role}
          serverDetail={forbiddenDetail}
        />
      ) : (
        <>
          {error && <ErrorBanner message={error} onRetry={() => void loadData()} />}

          {banner && (
            <div className="space-y-2 rounded-md border border-emerald-200 bg-emerald-50/70 px-4 py-3 text-xs text-emerald-900 dark:border-emerald-900 dark:bg-emerald-950/50 dark:text-emerald-200">
              <div className="flex items-start justify-between gap-3">
                <span className="flex items-center gap-2 font-medium">
                  <CheckCircle2 className="h-4 w-4 shrink-0" />
                  {banner.message}
                </span>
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
                    Donor {banner.impact.source_hospital_code}: {banner.impact.source_usable_stock}{" "}
                    u · {banner.impact.source_days_of_supply ?? "—"}d cover · Shortage:{" "}
                    <strong>
                      {banner.impact.source_stockout_within_horizon ? "YES" : "None"}
                    </strong>
                  </span>
                  <span>
                    Recipient {banner.impact.destination_hospital_code}:{" "}
                    {banner.impact.destination_usable_stock} u ·{" "}
                    {banner.impact.destination_days_of_supply ?? "—"}d cover · Urgency{" "}
                    {banner.impact.destination_urgency_score}/100
                  </span>
                </div>
              )}
            </div>
          )}

          {/* KPIs */}
          <div className="grid gap-4 sm:grid-cols-3">
            <StatCard
              label="Incoming (We Are Donor)"
              value={incoming.length}
              sublabel={`${incoming.filter((t) => t.status === "REQUESTED").length} awaiting your approval`}
              icon={ArrowDownLeft}
              tone="teal"
            />
            <StatCard
              label="Outgoing (We Requested)"
              value={outgoing.length}
              sublabel={`${outgoing.filter((t) => t.status === "DISPATCHED").length} dispatched & ready for receipt`}
              icon={ArrowUpRight}
              tone="default"
            />
            <StatCard
              label="Donor Stock Reserved"
              value={formatNumber(totalReserved)}
              sublabel="Protected from double allocation"
              icon={Lock}
              tone={totalReserved > 0 ? "warning" : "default"}
            />
          </div>

          <Tabs value={activeTab} onValueChange={setActiveTab}>
            <TabsList>
              <TabsTrigger value="incoming">
                Incoming Requests — Donor Action ({incoming.length})
              </TabsTrigger>
              <TabsTrigger value="outgoing">
                Outgoing Requests — Recipient Action ({outgoing.length})
              </TabsTrigger>
            </TabsList>

            <TabsContent value="incoming">
              <Card>
                <CardHeader className="pb-3">
                  <CardTitle>Incoming Requests to {session?.active_hospital.code}</CardTitle>
                  <CardDescription>
                    Peer hospitals requesting your transferable surplus. Only you (the donor
                    hospital) may approve, reserve, reject, or dispatch your stock.
                  </CardDescription>
                </CardHeader>
                <CardContent className="px-0 pb-2">
                  {renderTransferTable(incoming, "incoming")}
                </CardContent>
              </Card>
            </TabsContent>

            <TabsContent value="outgoing">
              <Card>
                <CardHeader className="pb-3">
                  <CardTitle>Outgoing Requests from {session?.active_hospital.code}</CardTitle>
                  <CardDescription>
                    Proposals sent to peer hospitals. Confirm receipt once dispatched, or trigger
                    automatic rematch if a donor rejects.
                  </CardDescription>
                </CardHeader>
                <CardContent className="px-0 pb-2">
                  {renderTransferTable(outgoing, "outgoing")}
                </CardContent>
              </Card>
            </TabsContent>
          </Tabs>
        </>
      )}

      {/* New Inter-Hospital Request Modal */}
      <ModalShell
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="New Inter-Hospital Transfer Proposal"
        description="Only peer hospitals with protected shareable surplus are listed. Donor hospital human approval is required."
      >
        <form onSubmit={handleCreateSubmit} className="space-y-4">
          {reqError && (
            <div className="flex items-start gap-2 rounded-md border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700 dark:border-rose-900 dark:bg-rose-950/60 dark:text-rose-300">
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>{reqError}</span>
            </div>
          )}

          <div className="space-y-1">
            <label className="text-[11px] font-medium text-muted-foreground">
              Donor Hospital (Shareable Surplus)
            </label>
            <Select value={reqPeerId} onValueChange={setReqPeerId}>
              <SelectTrigger aria-label="Donor hospital">
                <SelectValue placeholder="Select donor hospital" />
              </SelectTrigger>
              <SelectContent>
                {networkPeers.map((p) => (
                  <SelectItem key={p.id} value={String(p.id)}>
                    {p.code} · {p.name} ({p.distance_from_active_km} km ·{" "}
                    {p.total_shareable_surplus_units} u surplus)
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <div className="space-y-1">
            <label className="text-[11px] font-medium text-muted-foreground">
              Available Surplus Medicine
            </label>
            <Select value={reqMedId} onValueChange={setReqMedId}>
              <SelectTrigger aria-label="Available surplus medicine">
                <SelectValue placeholder="Select medicine" />
              </SelectTrigger>
              <SelectContent>
                {peerShareableMeds.map((m) => (
                  <SelectItem key={m.medicine_id} value={String(m.medicine_id)}>
                    {m.medicine_name} ({m.strength}) — {m.shareable_surplus_units} u shareable
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-muted-foreground">
                Quantity Requested
              </label>
              <Input
                type="number"
                min={1}
                step={1}
                value={reqQty}
                onChange={(e) => setReqQty(e.target.value)}
                required
              />
            </div>
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-muted-foreground">Urgency</label>
              <Select value={reqUrgency} onValueChange={setReqUrgency}>
                <SelectTrigger aria-label="Transfer urgency">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="CRITICAL">Critical</SelectItem>
                  <SelectItem value="URGENT">Urgent</SelectItem>
                  <SelectItem value="ROUTINE">Routine</SelectItem>
                </SelectContent>
              </Select>
            </div>
          </div>

          <div className="space-y-1">
            <label className="text-[11px] font-medium text-muted-foreground">Reason</label>
            <Input
              value={reqReason}
              onChange={(e) => setReqReason(e.target.value)}
              required
              minLength={5}
            />
          </div>

          <div className="flex justify-end gap-2 border-t border-border pt-4">
            <Button type="button" variant="outline" size="sm" onClick={() => setCreateOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" size="sm">
              Submit Proposal
            </Button>
          </div>
        </form>
      </ModalShell>

      {/* Approve (Full/Partial) Modal */}
      <ModalShell
        open={Boolean(approveTarget)}
        onClose={() => setApproveTarget(null)}
        title={`Approve & Reserve — ${approveTarget?.transfer_code ?? ""}`}
        description="Atomically reserves donor batch stock and prevents double allocation. Lower the quantity for partial approval."
      >
        <form onSubmit={handleApproveSubmit} className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-muted-foreground">
                Approved Qty (max {approveTarget?.quantity_requested})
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
              <label className="text-[11px] font-medium text-muted-foreground">Note (opt)</label>
              <Input value={approveNote} onChange={(e) => setApproveNote(e.target.value)} />
            </div>
          </div>
          <div className="flex justify-end gap-2 border-t border-border pt-4">
            <Button type="button" variant="outline" size="sm" onClick={() => setApproveTarget(null)}>
              Cancel
            </Button>
            <Button type="submit" size="sm">
              Approve &amp; Reserve
            </Button>
          </div>
        </form>
      </ModalShell>

      {/* Reject Modal */}
      <ModalShell
        open={Boolean(rejectTarget)}
        onClose={() => setRejectTarget(null)}
        title={`Reject / Cancel — ${rejectTarget?.transfer_code ?? ""}`}
        description="Releases reserved stock immediately and automatically computes alternative donor rematch candidates."
      >
        <form onSubmit={handleRejectSubmit} className="space-y-4">
          <div className="space-y-1">
            <label className="text-[11px] font-medium text-muted-foreground">Reason</label>
            <Input
              value={rejectReason}
              onChange={(e) => setRejectReason(e.target.value)}
              required
              minLength={3}
              placeholder="e.g. Local emergency caseload surge"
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
        description={`Atomically credits received units into ${receiveTarget?.destination_hospital_code ?? "your hospital"} Central Pharmacy preserving exact expiry date.`}
      >
        <form onSubmit={handleReceiveSubmit} className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-muted-foreground">
                Received Qty (dispatched: {receiveTarget?.quantity_dispatched || receiveTarget?.quantity_requested})
              </label>
              <Input
                type="number"
                min={1}
                max={receiveTarget?.quantity_dispatched || receiveTarget?.quantity_requested || 1}
                step={1}
                value={receiveQty}
                onChange={(e) => setReceiveQty(e.target.value)}
                required
              />
            </div>
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-muted-foreground">Note (opt)</label>
              <Input
                value={receiveNote}
                onChange={(e) => setReceiveNote(e.target.value)}
                placeholder="e.g. Cold-chain & lot verified"
              />
            </div>
          </div>
          <div className="flex justify-end gap-2 border-t border-border pt-4">
            <Button type="button" variant="outline" size="sm" onClick={() => setReceiveTarget(null)}>
              Cancel
            </Button>
            <Button type="submit" size="sm">
              Credit Hospital Inventory
            </Button>
          </div>
        </form>
      </ModalShell>

      {/* Status History Timeline Modal */}
      <ModalShell
        open={Boolean(historyTarget)}
        onClose={() => setHistoryTarget(null)}
        title={`Status History — ${historyTarget?.transfer_code ?? ""}`}
        description={`${historyTarget?.medicine_name ?? ""} (${historyTarget?.source_hospital_code ?? ""} → ${historyTarget?.destination_hospital_code ?? ""})`}
      >
        {historyTarget && (
          <div className="space-y-3">
            <ol className="space-y-3 border-l border-border pl-4">
              {historyTarget.status_history.map((ev, idx) => (
                <li key={idx} className="relative space-y-0.5 text-xs">
                  <span className="absolute -left-[21px] top-1 h-2.5 w-2.5 rounded-full border border-card bg-primary" />
                  <div className="flex items-center justify-between gap-2">
                    <ExternalStatusBadge status={ev.status} />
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
