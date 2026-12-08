import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  GitFork,
  HelpCircle,
  Info,
  Package,
  Repeat,
  Send,
  Snowflake,
  Sparkles,
} from "lucide-react";
import { Link, useNavigate } from "react-router-dom";

import { StatCard } from "@/components/shared/StatCard";
import { EmptyState, ErrorBanner, PageLoadingSkeleton } from "@/components/shared/StateViews";
import { CriticalityBadge } from "@/components/shared/StatusBadges";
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
import { useCopilot } from "@/context/CopilotContext";
import { api } from "@/lib/api";
import { formatCurrency, formatNumber, formatShortDate } from "@/lib/utils";
import type { MedicineExchangeResponse, UnresolvedShortageExchangePlan } from "@/types/api";

export function MedicineExchangePage() {
  const { session, hasPermission } = useAuth();
  const { explainRecommendation } = useCopilot();
  const navigate = useNavigate();
  const canRequest = hasPermission("transfers:write");

  const [data, setData] = useState<MedicineExchangeResponse | null>(null);
  const [onlyUnresolved, setOnlyUnresolved] = useState(false);
  const [expandedRejected, setExpandedRejected] = useState<Set<string>>(new Set());
  const [busyPlanId, setBusyPlanId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    if (!session) return;
    setLoading(true);
    setError(null);
    try {
      const res = await api.getMedicineExchange(session.access_token, onlyUnresolved);
      setData(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load smart medicine exchange plans.");
    } finally {
      setLoading(false);
    }
  }, [session, onlyUnresolved]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const toggleRejected = (planId: string) => {
    setExpandedRejected((prev) => {
      const next = new Set(prev);
      if (next.has(planId)) next.delete(planId);
      else next.add(planId);
      return next;
    });
  };

  const handleProposeExchange = async (plan: UnresolvedShortageExchangePlan) => {
    if (!session || !canRequest || plan.selected_donors.length === 0) return;
    setBusyPlanId(plan.id);
    setError(null);
    try {
      const urgency =
        plan.urgency_score >= 70 ? "CRITICAL" : plan.urgency_score >= 45 ? "URGENT" : "ROUTINE";
      if (plan.selected_donors.length > 1) {
        const created = await api.createSplitExternalTransfers(session.access_token, {
          medicine_id: plan.medicine_id,
          allocations: plan.selected_donors.map((d) => ({
            source_hospital_id: d.source_hospital_id,
            batch_id: d.batch_id,
            quantity_requested: d.allocated_units,
          })),
          urgency,
          reason: `Multi-hospital split exchange for unresolved ${plan.unresolved_external_deficit_units}-unit shortage (${plan.medicine_name} ${plan.strength}).`,
        });
        setNotice(
          `Submitted split proposal ${created[0]?.parent_request_group ?? ""} across ${created.length} external hospitals (${plan.external_coverable_units} units). Donor human approval is required.`
        );
      } else {
        const donor = plan.selected_donors[0];
        const created = await api.createExternalTransfer(session.access_token, {
          source_hospital_id: donor.source_hospital_id,
          medicine_id: plan.medicine_id,
          batch_id: donor.batch_id,
          quantity_requested: donor.allocated_units,
          urgency,
          reason: `Unresolved shortage exchange after internal check (${plan.medicine_name} ${plan.strength}).`,
        });
        setNotice(
          `Submitted proposal ${created.transfer_code} to ${donor.source_hospital_code} (${donor.allocated_units} units). Donor hospital human approval is required.`
        );
      }
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to submit exchange proposal.");
    } finally {
      setBusyPlanId(null);
    }
  };

  if (loading && !data) return <PageLoadingSkeleton />;
  if (error && !data) return <ErrorBanner message={error} onRetry={() => void loadData()} />;
  if (!data) return null;

  return (
    <div className="space-y-5">
      {/* Header */}
      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-xl font-semibold tracking-tight text-foreground">
              Medicine Exchange
            </h1>
            <Badge variant="teal">{data.hospital_code}</Badge>
          </div>
          <p className="mt-0.5 text-sm text-muted-foreground">
            Find partner hospitals that can safely supply unresolved shortages at{" "}
            <span className="font-medium text-foreground">{data.hospital_name}</span> after checking
            internal departments first.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant={onlyUnresolved ? "default" : "outline"}
            size="sm"
            onClick={() => setOnlyUnresolved((v) => !v)}
          >
            {onlyUnresolved ? "Showing Unresolved Only" : "Hide Internally Resolvable"}
          </Button>
          <Button variant="outline" size="sm" asChild>
            <Link to="/transfers">
              Transfer Requests
              <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </Button>
        </div>
      </div>

      {error && <ErrorBanner message={error} onRetry={() => void loadData()} />}

      {notice && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-emerald-200 bg-emerald-50/70 px-4 py-2.5 text-xs text-emerald-900 dark:border-emerald-900 dark:bg-emerald-950/50 dark:text-emerald-200">
          <span className="flex items-center gap-2 font-medium">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            {notice}
          </span>
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => navigate("/transfers")}
              className="font-semibold underline"
            >
              Open Transfer Requests
            </button>
            <button type="button" onClick={() => setNotice(null)} className="text-[11px] underline">
              Dismiss
            </button>
          </div>
        </div>
      )}

      {/* KPIs */}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Unresolved Shortages"
          value={data.unresolved_shortages_count}
          sublabel={`${data.internally_resolvable_first_count} resolvable internally first`}
          icon={AlertTriangle}
          tone={data.unresolved_shortages_count > 0 ? "warning" : "teal"}
        />
        <StatCard
          label="External Matched Plans"
          value={data.external_matched_plans_count}
          sublabel={`${data.split_fulfilment_plans_count} multi-hospital split plan(s)`}
          icon={Repeat}
          tone="teal"
        />
        <StatCard
          label="External Coverable Units"
          value={formatNumber(data.total_external_coverable_units)}
          sublabel="Protected peer surplus validated for transit"
          icon={Package}
          tone="default"
        />
        <StatCard
          label="Approval Policy"
          value="Human-in-Loop"
          sublabel="No automatic physical transfers executed"
          icon={CheckCircle2}
          tone="default"
        />
      </div>

      {/* Exchange Plans */}
      {data.plans.length === 0 ? (
        <Card>
          <CardContent className="p-0">
            <EmptyState
              icon={CheckCircle2}
              title="No unresolved external shortages detected"
              description="Your hospital's current stock and feasible intra-hospital redistribution plans cover near-term forecast demand."
            />
          </CardContent>
        </Card>
      ) : (
        <div className="space-y-4">
          {data.plans.map((plan) => {
            const showRejected = expandedRejected.has(plan.id);
            const hasInternalFirst = plan.internal_redistribution_coverable_units > 0;
            const fullyInternal =
              hasInternalFirst && plan.unresolved_external_deficit_units === 0;

            return (
              <Card key={plan.id}>
                <CardHeader className="pb-3">
                  <div className="flex flex-col justify-between gap-3 lg:flex-row lg:items-start">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <CriticalityBadge criticality={plan.criticality} />
                        <Badge variant={plan.urgency_score >= 70 ? "critical" : "warning"}>
                          Urgency {plan.urgency_score}/100
                        </Badge>
                        {plan.cold_chain_required && (
                          <Badge variant="info" className="gap-1">
                            <Snowflake className="h-3 w-3" />
                            Cold-Chain Required
                          </Badge>
                        )}
                        {plan.requires_split_fulfilment && (
                          <Badge variant="teal" className="gap-1">
                            <GitFork className="h-3 w-3" />
                            Split Fulfilment ({plan.selected_donors.length} Hospitals)
                          </Badge>
                        )}
                        {fullyInternal && (
                          <Badge variant="success">Resolve Internally First</Badge>
                        )}
                      </div>

                      <CardTitle className="text-sm">
                        {plan.medicine_name}{" "}
                        <span className="font-mono font-normal text-muted-foreground">
                          ({plan.strength} &middot; {plan.dosage_form} &middot; {plan.ndc_code})
                        </span>
                      </CardTitle>

                      <CardDescription>
                        Usable stock:{" "}
                        <strong className="font-mono text-foreground">
                          {formatNumber(plan.active_hospital_usable_stock)}
                        </strong>{" "}
                        ({plan.active_hospital_days_of_supply ?? "—"}d cover
                        {plan.predicted_stockout_date
                          ? ` · stockout ${formatShortDate(plan.predicted_stockout_date)}`
                          : ""}
                        ) &middot; Total deficit:{" "}
                        <strong className="font-mono">{plan.total_hospital_deficit_units}</strong>{" "}
                        &middot; Internal first:{" "}
                        <strong className="font-mono text-primary">
                          {plan.internal_redistribution_coverable_units}
                        </strong>{" "}
                        &middot; Unresolved external need:{" "}
                        <strong className="font-mono text-amber-700 dark:text-amber-300">
                          {plan.unresolved_external_deficit_units}
                        </strong>
                      </CardDescription>

                      <div className="mt-1 flex items-center gap-1.5 text-[11px] text-muted-foreground">
                        <Info className="h-3.5 w-3.5 shrink-0 text-primary" />
                        <span>{plan.internal_priority_note}</span>
                        {hasInternalFirst && (
                          <Link
                            to="/internal-transfers"
                            className="ml-1 font-medium text-primary underline"
                          >
                            Go to Internal Transfers
                          </Link>
                        )}
                      </div>
                    </div>

                    <div className="flex shrink-0 flex-wrap items-center gap-2">
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() =>
                          void explainRecommendation(
                            `Why were these external hospital donors selected for ${plan.medicine_name}?`,
                            {
                              recommendation_type: "external_exchange",
                              medicine_id: plan.medicine_id,
                              medicine_name: plan.medicine_name,
                            }
                          )
                        }
                        className="h-8 gap-1 text-xs"
                      >
                        <HelpCircle className="h-3.5 w-3.5" />
                        Why this recommendation?
                      </Button>
                      {canRequest && plan.selected_donors.length > 0 && (
                        <Button
                          size="sm"
                          disabled={busyPlanId === plan.id}
                          onClick={() => void handleProposeExchange(plan)}
                        >
                          <Send className="h-3.5 w-3.5" />
                          {busyPlanId === plan.id
                            ? "Submitting..."
                            : plan.selected_donors.length > 1
                              ? `Propose Split (${plan.external_coverable_units} u)`
                              : `Propose Exchange (${plan.external_coverable_units} u)`}
                        </Button>
                      )}
                      {plan.rejected_donors.length > 0 && (
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={() => toggleRejected(plan.id)}
                        >
                          {showRejected ? (
                            <>
                              Hide Rejections
                              <ChevronUp className="h-3.5 w-3.5" />
                            </>
                          ) : (
                            <>
                              Why {plan.rejected_donors.length} Peer(s) Excluded
                              <ChevronDown className="h-3.5 w-3.5" />
                            </>
                          )}
                        </Button>
                      )}
                    </div>
                  </div>
                </CardHeader>

                <CardContent className="space-y-3 px-0 pb-3">
                  {plan.selected_donors.length > 0 ? (
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Selected Donor Hospital</TableHead>
                          <TableHead>FEFO Batch &amp; Expiry</TableHead>
                          <TableHead className="text-right">Protected Surplus</TableHead>
                          <TableHead className="text-right">Proposed Qty</TableHead>
                          <TableHead className="text-right">Transit &amp; Cost</TableHead>
                          <TableHead className="text-right">Score</TableHead>
                          <TableHead>Selection Rationale</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {plan.selected_donors.map((d) => (
                          <TableRow key={`${d.source_hospital_id}-${d.batch_id}`}>
                            <TableCell>
                              <div className="flex items-center gap-1.5">
                                <Badge variant="teal">{d.source_hospital_code}</Badge>
                                <span className="font-medium text-foreground">
                                  {d.source_hospital_name}
                                </span>
                              </div>
                              <p className="mt-0.5 text-[10px] text-muted-foreground">
                                {d.source_city} &middot; {d.hospital_reliability_pct}% reliability
                              </p>
                            </TableCell>
                            <TableCell>
                              <div className="flex items-center gap-1.5">
                                <span className="font-mono text-xs font-medium text-foreground">
                                  {d.batch_number}
                                </span>
                                {d.expiry_rescue_flag && (
                                  <Badge variant="teal" className="gap-0.5">
                                    <Sparkles className="h-2.5 w-2.5" />
                                    FEFO
                                  </Badge>
                                )}
                              </div>
                              <p className="font-mono text-[10px] text-muted-foreground">
                                Exp {formatShortDate(d.donor_expiry_date)} ({d.days_until_expiry}d)
                              </p>
                            </TableCell>
                            <TableCell className="text-right font-mono text-xs text-emerald-700 dark:text-emerald-400 tabular-nums">
                              {formatNumber(d.transferable_surplus_units)} u
                            </TableCell>
                            <TableCell className="text-right font-mono font-semibold text-primary tabular-nums">
                              +{formatNumber(d.allocated_units)} u
                            </TableCell>
                            <TableCell className="text-right font-mono text-xs tabular-nums">
                              <p className="inline-flex items-center gap-1">
                                <Clock className="h-3 w-3 text-muted-foreground" />
                                {d.distance_km} km · ~{d.estimated_transit_hours}h
                              </p>
                              <p className="text-[10px] text-muted-foreground">
                                {formatCurrency(d.transport_cost_usd)} simulated
                              </p>
                            </TableCell>
                            <TableCell className="text-right font-mono font-semibold text-foreground tabular-nums">
                              {d.match_score}/100
                            </TableCell>
                            <TableCell className="max-w-xs text-[11px] text-muted-foreground">
                              {d.selection_reason}
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  ) : (
                    !fullyInternal && (
                      <div className="px-5 py-3 text-xs text-muted-foreground">
                        No external peer hospital currently holds safe, cold-chain-compatible,
                        transferable surplus for this unresolved deficit. Consider Procurement.
                      </div>
                    )
                  )}

                  {showRejected && plan.rejected_donors.length > 0 && (
                    <div className="mx-5 rounded-md border border-border bg-muted/35 p-3">
                      <p className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                        Excluded / Rejected Peer Hospitals ({plan.rejected_donors.length})
                      </p>
                      <ul className="space-y-1.5 text-xs">
                        {plan.rejected_donors.map((r) => (
                          <li
                            key={r.hospital_id}
                            className="flex flex-wrap items-start justify-between gap-2 border-b border-border/50 pb-1.5 last:border-0 last:pb-0"
                          >
                            <div className="min-w-0">
                              <span className="font-mono font-semibold text-foreground">
                                {r.hospital_code}
                              </span>{" "}
                              <span className="text-muted-foreground">
                                ({r.hospital_name} · {r.distance_km} km):
                              </span>{" "}
                              <span className="text-foreground/90">{r.explanation}</span>
                            </div>
                            <Badge variant="outline" className="shrink-0 font-mono text-[10px]">
                              {r.reason_code}
                            </Badge>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </CardContent>
              </Card>
            );
          })}
        </div>
      )}
    </div>
  );
}
