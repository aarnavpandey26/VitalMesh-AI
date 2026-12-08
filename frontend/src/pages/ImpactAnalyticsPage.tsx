import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  ArrowRight,
  CheckCircle2,
  Clock,
  DollarSign,
  FlaskConical,
  History,
  Play,
  RotateCcw,
  ShieldCheck,
  Sliders,
  Sparkles,
} from "lucide-react";
import { Link } from "react-router-dom";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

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
import { useTheme } from "@/context/ThemeContext";
import { ApiError, api } from "@/lib/api";
import { formatCurrency, formatDateTime, formatNumber, formatShortDate } from "@/lib/utils";
import type {
  AuditLog,
  HospitalNetworkResponse,
  ImpactAnalyticsResponse,
  WhatIfSimulationResponse,
} from "@/types/api";

export function ImpactAnalyticsPage() {
  const { session } = useAuth();
  const { theme } = useTheme();

  const [data, setData] = useState<ImpactAnalyticsResponse | null>(null);
  const [auditLogs, setAuditLogs] = useState<AuditLog[]>([]);
  const [auditForbidden, setAuditForbidden] = useState<string | null>(null);
  const [peerHospitals, setPeerHospitals] = useState<HospitalNetworkResponse["nodes"]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // What-If Simulator controls (Read-Only — NEVER modifies live inventory)
  const [demandIncreasePct, setDemandIncreasePct] = useState(50);
  const [supplierDelayDays, setSupplierDelayDays] = useState(5);
  const [unavailableDonorIds, setUnavailableDonorIds] = useState<number[]>([]);
  const [simulateRejection, setSimulateRejection] = useState(false);
  const [simHorizon, setSimHorizon] = useState("30");
  const [simResult, setSimResult] = useState<WhatIfSimulationResponse | null>(null);
  const [simLoading, setSimLoading] = useState(false);
  const [simError, setSimError] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    if (!session) return;
    setLoading(true);
    setError(null);
    setAuditForbidden(null);

    try {
      const [impRes, netRes, auditRes] = await Promise.allSettled([
        api.getImpactAnalytics(session.access_token),
        api.getHospitalNetwork(session.access_token),
        api.getAuditLogs(session.access_token, false),
      ]);

      if (impRes.status === "fulfilled") {
        setData(impRes.value);
      } else {
        throw impRes.reason;
      }

      if (netRes.status === "fulfilled") {
        setPeerHospitals(netRes.value.nodes.filter((n) => !n.is_active_hospital));
      }

      if (auditRes.status === "fulfilled") {
        setAuditLogs(auditRes.value);
      } else if (auditRes.reason instanceof ApiError && auditRes.reason.status === 403) {
        setAuditForbidden(auditRes.reason.detail);
        setAuditLogs([]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load impact analytics.");
    } finally {
      setLoading(false);
    }
  }, [session]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const runSimulation = useCallback(async () => {
    if (!session) return;
    setSimLoading(true);
    setSimError(null);
    try {
      const res = await api.runWhatIfSimulation(session.access_token, {
        demand_increase_pct: demandIncreasePct,
        supplier_delay_days: supplierDelayDays,
        unavailable_donor_hospital_ids: unavailableDonorIds,
        simulate_transfer_rejection: simulateRejection,
        horizon_days: Number(simHorizon),
      });
      setSimResult(res);
    } catch (err) {
      setSimError(err instanceof Error ? err.message : "Simulation failed.");
    } finally {
      setSimLoading(false);
    }
  }, [
    session,
    demandIncreasePct,
    supplierDelayDays,
    unavailableDonorIds,
    simulateRejection,
    simHorizon,
  ]);

  const toggleDonorOffline = (id: number) => {
    setUnavailableDonorIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    );
  };

  const resetSimulation = () => {
    setDemandIncreasePct(0);
    setSupplierDelayDays(0);
    setUnavailableDonorIds([]);
    setSimulateRejection(false);
    setSimHorizon("30");
    setSimResult(null);
  };

  if (loading && !data) return <PageLoadingSkeleton />;
  if (error) return <ErrorBanner message={error} onRetry={() => void loadData()} />;
  if (!data) {
    return (
      <EmptyState
        title="No analytics records available"
        description="Consumption and transfer records are required to compute impact analytics."
      />
    );
  }

  const gridStroke = theme === "dark" ? "#243247" : "#e2e8f0";
  const tickColor = theme === "dark" ? "#94a3b8" : "#64748b";
  const tooltipBg = theme === "dark" ? "#131d31" : "#ffffff";
  const tooltipBorder = theme === "dark" ? "#25344b" : "#dce3ec";

  const simComparisonData = useMemo(
    () =>
      simResult
        ? [
            {
              metric: "Stockouts",
              Baseline: simResult.baseline.stockouts_predicted,
              "No Intervention": simResult.simulated_no_intervention.stockouts_predicted,
              "With VitalMesh": simResult.simulated_with_intervention.stockouts_predicted,
            },
            {
              metric: "Critical Alerts",
              Baseline: simResult.baseline.critical_alerts,
              "No Intervention": simResult.simulated_no_intervention.critical_alerts,
              "With VitalMesh": simResult.simulated_with_intervention.critical_alerts,
            },
          ]
        : [],
    [simResult]
  );

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-foreground">
          Impact &amp; Simulator
        </h1>
        <p className="mt-0.5 text-sm text-muted-foreground">
          Measured supply impact, read-only What-If stress testing, and decision audit trail for{" "}
          <span className="font-medium text-foreground">{data.hospital_name}</span>.
        </p>
      </div>

      <Tabs defaultValue="impact">
        <TabsList>
          <TabsTrigger value="impact" className="gap-1.5">
            <Activity className="h-3.5 w-3.5" />
            Impact Analytics
          </TabsTrigger>
          <TabsTrigger value="simulator" className="gap-1.5">
            <FlaskConical className="h-3.5 w-3.5" />
            What-If Simulator
          </TabsTrigger>
          <TabsTrigger value="audit" className="gap-1.5">
            <History className="h-3.5 w-3.5" />
            Decision Audit Trail ({auditForbidden ? "Restricted" : auditLogs.length})
          </TabsTrigger>
        </TabsList>

        {/* TAB 1: IMPACT ANALYTICS (MEASURED vs. ESTIMATED) */}
        <TabsContent value="impact" className="space-y-5">
          {/* Measured DB Metrics */}
          <div className="space-y-2">
            <div className="flex items-center gap-2">
              <Badge variant="teal">Measured · Persisted DB Records</Badge>
              <span className="text-[11px] text-muted-foreground">
                Verified from completed transfers, batches, and 90-day dispensing logs (no double
                counting)
              </span>
            </div>
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <StatCard
                label="90-Day Fulfillment Rate"
                value={`${data.fulfillment_rate_pct.toFixed(2)}%`}
                sublabel={`${formatNumber(data.units_dispensed_90d)} units · ${data.stockout_events_90d} stockouts`}
                icon={ShieldCheck}
                tone="teal"
              />
              <StatCard
                label="Completed Transfers"
                value={data.completed_internal_transfers + data.completed_external_transfers}
                sublabel={`${data.completed_internal_transfers} internal · ${data.completed_external_transfers} external`}
                icon={CheckCircle2}
                tone="default"
              />
              <StatCard
                label="Units Redistributed"
                value={formatNumber(data.total_units_redistributed)}
                sublabel={`${data.internal_fulfilment_share_pct}% internal (${formatNumber(data.units_redistributed_internal)}) · ${data.external_fulfilment_share_pct}% external (${formatNumber(data.units_redistributed_external)})`}
                icon={Activity}
                tone="teal"
              />
              <StatCard
                label="Avg Completion Time"
                value={
                  data.avg_internal_transfer_hours !== null
                    ? `${data.avg_internal_transfer_hours}h int`
                    : data.avg_external_transfer_hours !== null
                      ? `${data.avg_external_transfer_hours}h ext`
                      : "—"
                }
                sublabel={`Ext avg: ${data.avg_external_transfer_hours !== null ? `${data.avg_external_transfer_hours}h` : "—"} · Supplier lead: ${data.avg_supplier_lead_time_days}d`}
                icon={Clock}
                tone="default"
              />
            </div>
          </div>

          {/* Estimated Model Outcomes */}
          <div className="space-y-2">
            <div className="flex items-center gap-2">
              <Badge variant="warning">Estimated · Deterministic Model Outputs</Badge>
              <span className="text-[11px] text-muted-foreground">
                Projected savings and avoidance derived from FEFO expiry rescue and transfer
                matching
              </span>
            </div>
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <StatCard
                label="Est. Expiry Units Rescuable"
                value={formatNumber(data.units_rescued_from_expiry)}
                sublabel="FEFO-verified recoverable surplus (90d)"
                icon={Sparkles}
                tone="teal"
              />
              <StatCard
                label="Est. Shortages Prevented"
                value={data.estimated_shortages_prevented}
                sublabel="Deficit replenishments completed"
                icon={ShieldCheck}
                tone="default"
              />
              <StatCard
                label="Est. Procurement Avoided"
                value={formatCurrency(data.estimated_procurement_cost_avoided_usd)}
                sublabel="Direct value of redistributed stock"
                icon={DollarSign}
                tone="teal"
              />
              <StatCard
                label="Expiry Exposure (≤ 30d)"
                value={formatCurrency(data.expiry_value_at_risk_usd)}
                sublabel={`Transfer value protected: ${formatCurrency(data.value_protected_by_transfers_usd)}`}
                icon={Clock}
                tone="warning"
              />
            </div>
          </div>

          {/* Charts */}
          <div className="grid gap-4 lg:grid-cols-12">
            <Card className="lg:col-span-7">
              <CardHeader className="pb-3">
                <CardTitle>90-Day Daily Dispensing Volume</CardTitle>
                <CardDescription>
                  Continuous 90-day consumption history from persisted hospital records
                </CardDescription>
              </CardHeader>
              <CardContent>
                <div className="h-64 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart
                      data={data.consumption_trend_90d}
                      margin={{ top: 8, right: 12, left: -12, bottom: 0 }}
                    >
                      <CartesianGrid strokeDasharray="3 3" stroke={gridStroke} vertical={false} />
                      <XAxis
                        dataKey="record_date"
                        tick={{ fontSize: 11, fill: tickColor }}
                        tickFormatter={(val: string) => val.slice(5)}
                        minTickGap={26}
                        axisLine={{ stroke: gridStroke }}
                        tickLine={false}
                      />
                      <YAxis
                        tick={{ fontSize: 11, fill: tickColor }}
                        axisLine={false}
                        tickLine={false}
                      />
                      <Tooltip
                        contentStyle={{
                          backgroundColor: tooltipBg,
                          borderColor: tooltipBorder,
                          borderRadius: "6px",
                          fontSize: "12px",
                        }}
                        formatter={(val: number) => [formatNumber(val), "Units Dispensed"]}
                        labelFormatter={(label: string) => formatShortDate(label)}
                      />
                      <Line
                        type="monotone"
                        dataKey="total_units_consumed"
                        stroke="#0f766e"
                        strokeWidth={2}
                        dot={false}
                      />
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              </CardContent>
            </Card>

            <Card className="lg:col-span-5">
              <CardHeader className="pb-3">
                <CardTitle>Supplier Reliability (%)</CardTitle>
                <CardDescription>Contracted on-time delivery performance</CardDescription>
              </CardHeader>
              <CardContent>
                <div className="h-64 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart
                      data={data.supplier_performance}
                      layout="vertical"
                      margin={{ top: 4, right: 16, left: 6, bottom: 0 }}
                    >
                      <CartesianGrid strokeDasharray="3 3" stroke={gridStroke} horizontal={false} />
                      <XAxis
                        type="number"
                        domain={[80, 100]}
                        tick={{ fontSize: 11, fill: tickColor }}
                        axisLine={false}
                        tickLine={false}
                      />
                      <YAxis
                        type="category"
                        dataKey="supplier_code"
                        tick={{ fontSize: 11, fill: tickColor }}
                        width={54}
                        axisLine={false}
                        tickLine={false}
                      />
                      <Tooltip
                        contentStyle={{
                          backgroundColor: tooltipBg,
                          borderColor: tooltipBorder,
                          borderRadius: "6px",
                          fontSize: "12px",
                        }}
                        formatter={(val: number) => [`${val}%`, "On-Time Reliability"]}
                      />
                      <Bar dataKey="on_time_reliability_pct" fill="#0d9488" radius={[0, 4, 4, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </CardContent>
            </Card>
          </div>

          {/* Department-Wise Performance */}
          <Card>
            <CardHeader>
              <CardTitle>Department-Wise Supply Performance</CardTitle>
              <CardDescription>
                30-day dispensing volume, stockouts, expiry exposure, completed transfers, and
                health score across all 6 departments
              </CardDescription>
            </CardHeader>
            <CardContent className="px-0 pb-2">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Department</TableHead>
                    <TableHead className="text-right">Dispensed (30d)</TableHead>
                    <TableHead className="text-right">Stockout Events</TableHead>
                    <TableHead className="text-right">Active / Expiring Lots</TableHead>
                    <TableHead className="text-right">Completed Transfers</TableHead>
                    <TableHead className="text-right">Health Score</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.department_performance.map((d) => (
                    <TableRow key={d.department_id}>
                      <TableCell>
                        <span className="font-medium text-foreground">{d.department_name}</span>
                        <span className="ml-1.5 font-mono text-[10px] text-muted-foreground">
                          {d.department_code}
                        </span>
                      </TableCell>
                      <TableCell className="text-right font-mono text-xs tabular-nums">
                        {formatNumber(d.units_dispensed_30d)}
                      </TableCell>
                      <TableCell className="text-right font-mono text-xs tabular-nums">
                        {d.stockout_events_30d}
                      </TableCell>
                      <TableCell className="text-right font-mono text-xs tabular-nums">
                        {d.active_batches} /{" "}
                        <span className="text-amber-700 dark:text-amber-400">
                          {d.expiring_batches}
                        </span>
                      </TableCell>
                      <TableCell className="text-right font-mono text-xs tabular-nums">
                        {d.completed_transfers}
                      </TableCell>
                      <TableCell className="text-right font-mono text-xs font-semibold tabular-nums">
                        {d.health_score}/100
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>

          {/* Financial Exposure by Criticality */}
          <Card>
            <CardHeader>
              <CardTitle>Financial Exposure by Medicine Criticality</CardTitle>
              <CardDescription>
                Total stocked valuation versus ≤30-day expiry exposure across formulary tiers
              </CardDescription>
            </CardHeader>
            <CardContent className="px-0 pb-2">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Criticality Tier</TableHead>
                    <TableHead className="text-right">Total Stocked Value</TableHead>
                    <TableHead className="text-right">Expiry Value at Risk</TableHead>
                    <TableHead className="text-right">Low / Critical Batches</TableHead>
                    <TableHead className="text-right">Expiring ≤ 30d Batches</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.criticality_exposure.map((row) => (
                    <TableRow key={row.criticality}>
                      <TableCell>
                        <CriticalityBadge criticality={row.criticality} />
                      </TableCell>
                      <TableCell className="text-right font-mono font-semibold text-foreground tabular-nums">
                        {formatCurrency(row.inventory_value_usd)}
                      </TableCell>
                      <TableCell className="text-right font-mono tabular-nums">
                        <span
                          className={
                            row.at_risk_value_usd > 0
                              ? "font-semibold text-amber-700 dark:text-amber-300"
                              : "text-muted-foreground"
                          }
                        >
                          {formatCurrency(row.at_risk_value_usd)}
                        </span>
                      </TableCell>
                      <TableCell className="text-right font-mono tabular-nums">
                        {row.low_or_critical_batches}
                      </TableCell>
                      <TableCell className="text-right font-mono tabular-nums">
                        {row.expiring_batches}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        </TabsContent>

        {/* TAB 2: READ-ONLY WHAT-IF SIMULATOR */}
        <TabsContent value="simulator" className="space-y-5">
          <Card>
            <CardHeader className="pb-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle className="flex items-center gap-2 text-sm">
                    <Sliders className="h-4 w-4 text-teal-600" />
                    What-If Supply Chain Stress-Test Simulator
                  </CardTitle>
                  <CardDescription className="text-xs">
                    Reuses the live forecasting and redistribution engines in memory. Live database
                    inventory is never modified.
                  </CardDescription>
                </div>
                <Badge variant="info">SIMULATED · READ-ONLY</Badge>
              </div>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="grid gap-5 md:grid-cols-2 lg:grid-cols-4">
                <div className="space-y-2">
                  <div className="flex justify-between text-xs">
                    <label htmlFor="sim-demand" className="font-medium text-foreground">
                      Demand Surge
                    </label>
                    <span className="font-mono font-semibold text-teal-700 dark:text-teal-400">
                      +{demandIncreasePct}%
                    </span>
                  </div>
                  <input
                    id="sim-demand"
                    type="range"
                    min={0}
                    max={200}
                    step={10}
                    value={demandIncreasePct}
                    onChange={(e) => setDemandIncreasePct(Number(e.target.value))}
                    className="w-full accent-teal-600"
                  />
                  <div className="flex justify-between font-mono text-[10px] text-muted-foreground">
                    <span>0%</span>
                    <span>100%</span>
                    <span>200%</span>
                  </div>
                </div>

                <div className="space-y-2">
                  <div className="flex justify-between text-xs">
                    <label htmlFor="sim-delay" className="font-medium text-foreground">
                      Supplier Delay
                    </label>
                    <span className="font-mono font-semibold text-amber-700 dark:text-amber-400">
                      +{supplierDelayDays} days
                    </span>
                  </div>
                  <input
                    id="sim-delay"
                    type="range"
                    min={0}
                    max={14}
                    step={1}
                    value={supplierDelayDays}
                    onChange={(e) => setSupplierDelayDays(Number(e.target.value))}
                    className="w-full accent-amber-500"
                  />
                  <div className="flex justify-between font-mono text-[10px] text-muted-foreground">
                    <span>0d</span>
                    <span>7d</span>
                    <span>14d</span>
                  </div>
                </div>

                <div className="space-y-1.5">
                  <label className="text-xs font-medium text-foreground">Simulation Horizon</label>
                  <Select value={simHorizon} onValueChange={setSimHorizon}>
                    <SelectTrigger className="h-9 text-xs">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="7">7 Days</SelectItem>
                      <SelectItem value="14">14 Days</SelectItem>
                      <SelectItem value="30">30 Days</SelectItem>
                    </SelectContent>
                  </Select>
                </div>

                <div className="space-y-2">
                  <label className="text-xs font-medium text-foreground">
                    Transfer Rejection Scenario
                  </label>
                  <label className="flex cursor-pointer items-center gap-2 rounded-md border border-border bg-muted/30 px-3 py-2 text-xs">
                    <input
                      type="checkbox"
                      checked={simulateRejection}
                      onChange={(e) => setSimulateRejection(e.target.checked)}
                      className="accent-teal-600"
                    />
                    <span>Simulate external transfer rejections</span>
                  </label>
                </div>
              </div>

              {peerHospitals.length > 0 && (
                <div className="space-y-1.5">
                  <p className="text-xs font-medium text-foreground">
                    Temporarily Unavailable Donor Hospitals (click to take offline in simulation)
                  </p>
                  <div className="flex flex-wrap gap-1.5">
                    {peerHospitals.map((peer) => {
                      const offline = unavailableDonorIds.includes(peer.id);
                      return (
                        <button
                          key={peer.id}
                          type="button"
                          onClick={() => toggleDonorOffline(peer.id)}
                          className={`rounded-md border px-2.5 py-1 text-xs font-medium transition-colors ${
                            offline
                              ? "border-rose-500 bg-rose-50 text-rose-700 dark:bg-rose-950/40 dark:text-rose-300"
                              : "border-border bg-background text-muted-foreground hover:bg-muted/50"
                          }`}
                        >
                          {peer.code} · {peer.name} {offline ? "(Offline)" : ""}
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}

              <div className="flex flex-wrap items-center gap-2 pt-1">
                <Button
                  size="sm"
                  disabled={simLoading}
                  onClick={() => void runSimulation()}
                  className="gap-1.5 bg-teal-600 text-white hover:bg-teal-700"
                >
                  <Play className="h-3.5 w-3.5" />
                  {simLoading ? "Running Simulation..." : "Run What-If Simulation"}
                </Button>
                <Button size="sm" variant="outline" onClick={resetSimulation} className="gap-1.5">
                  <RotateCcw className="h-3.5 w-3.5" />
                  Reset
                </Button>
              </div>

              {simError && <ErrorBanner message={simError} onRetry={() => void runSimulation()} />}
            </CardContent>
          </Card>

          {simResult && (
            <div className="space-y-4">
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <StatCard
                  label="Simulated Stockouts (No Action)"
                  value={simResult.simulated_no_intervention.stockouts_predicted}
                  sublabel={`Baseline: ${simResult.baseline.stockouts_predicted} · With VitalMesh: ${simResult.simulated_with_intervention.stockouts_predicted}`}
                  icon={FlaskConical}
                  tone="critical"
                />
                <StatCard
                  label="Shortages Prevented (Simulated)"
                  value={simResult.shortages_prevented_by_intervention}
                  sublabel={`${formatNumber(simResult.units_covered_by_intervention)} units covered via redistribution`}
                  icon={ShieldCheck}
                  tone="teal"
                />
                <StatCard
                  label="Simulated Shortfall Units"
                  value={formatNumber(simResult.simulated_with_intervention.total_shortfall_units)}
                  sublabel={`Unmitigated: ${formatNumber(simResult.simulated_no_intervention.total_shortfall_units)} u`}
                  icon={Activity}
                  tone="warning"
                />
                <StatCard
                  label="Simulated Emergency Budget"
                  value={formatCurrency(
                    simResult.simulated_with_intervention.estimated_procurement_cost_usd
                  )}
                  sublabel={`Baseline: ${formatCurrency(simResult.baseline.estimated_procurement_cost_usd)}`}
                  icon={DollarSign}
                  tone="default"
                />
              </div>

              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm">
                    Baseline vs. Simulated Outcomes ({simResult.scenario_summary})
                  </CardTitle>
                  <CardDescription className="text-xs">
                    Classification: {simResult.outcome_classification} · Live Inventory Modified:{" "}
                    {simResult.live_inventory_modified ? "Yes" : "No"}
                  </CardDescription>
                </CardHeader>
                <CardContent className="h-56">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={simComparisonData} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke={gridStroke} vertical={false} />
                      <XAxis dataKey="metric" tick={{ fontSize: 11, fill: tickColor }} />
                      <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: tickColor }} />
                      <Tooltip
                        contentStyle={{
                          backgroundColor: tooltipBg,
                          borderColor: tooltipBorder,
                          borderRadius: "6px",
                          fontSize: "12px",
                        }}
                      />
                      <Legend wrapperStyle={{ fontSize: "11px" }} />
                      <Bar dataKey="Baseline" fill="#64748b" radius={[3, 3, 0, 0]} />
                      <Bar dataKey="No Intervention" fill="#e11d48" radius={[3, 3, 0, 0]} />
                      <Bar dataKey="With VitalMesh" fill="#0d9488" radius={[3, 3, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle className="text-sm">
                    Most Impacted Medicines ({simResult.most_impacted_medicines.length})
                  </CardTitle>
                  <CardDescription className="text-xs">
                    Medicines experiencing the sharpest days-of-supply drop under the simulated
                    shock
                  </CardDescription>
                </CardHeader>
                <CardContent className="px-0 pb-2">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Medicine</TableHead>
                        <TableHead className="text-right">Base → Sim Days</TableHead>
                        <TableHead className="text-right">Sim Shortfall</TableHead>
                        <TableHead className="text-right">Covered (Redist.)</TableHead>
                        <TableHead className="text-right">Residual Unmet</TableHead>
                        <TableHead className="text-right">Est. Emergency Cost</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {simResult.most_impacted_medicines.map((m) => (
                        <TableRow key={m.medicine_id}>
                          <TableCell>
                            <p className="font-medium text-foreground">{m.medicine_name}</p>
                            <div className="mt-0.5 flex items-center gap-1.5">
                              <span className="font-mono text-[10px] text-muted-foreground">
                                {m.strength}
                              </span>
                              <CriticalityBadge criticality={m.criticality} />
                            </div>
                          </TableCell>
                          <TableCell className="text-right font-mono text-xs tabular-nums">
                            {m.baseline_days_of_supply ?? "∞"}d →{" "}
                            <strong className="text-rose-600 dark:text-rose-400">
                              {m.simulated_days_of_supply ?? "∞"}d
                            </strong>
                          </TableCell>
                          <TableCell className="text-right font-mono text-xs tabular-nums">
                            {formatNumber(m.simulated_shortfall_units)} u
                          </TableCell>
                          <TableCell className="text-right font-mono text-xs text-teal-700 dark:text-teal-400 tabular-nums">
                            {formatNumber(m.recoverable_via_intervention_units)} u
                          </TableCell>
                          <TableCell className="text-right font-mono text-xs font-semibold tabular-nums">
                            {formatNumber(m.residual_unmet_units)} u
                          </TableCell>
                          <TableCell className="text-right font-mono text-xs tabular-nums">
                            {formatCurrency(m.estimated_emergency_procurement_usd)}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>
            </div>
          )}
        </TabsContent>

        {/* TAB 3: DECISION AUDIT TRAIL */}
        <TabsContent value="audit" className="space-y-4">
          <Card>
            <CardHeader className="pb-3">
              <CardTitle className="text-sm">Transparent Recommendation Audit Links</CardTitle>
              <CardDescription className="text-xs">
                Every VitalMesh engine exposes exact calculation inputs, safety constraints,
                ranking scores, and rejected alternatives directly in its workflow view and via
                &ldquo;Why this recommendation?&rdquo; in Copilot.
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-wrap gap-2">
              <Button variant="outline" size="sm" asChild>
                <Link to="/forecasts">
                  Forecast Inputs &amp; Backtest <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </Button>
              <Button variant="outline" size="sm" asChild>
                <Link to="/internal-transfers">
                  Donor Safety Floors <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </Button>
              <Button variant="outline" size="sm" asChild>
                <Link to="/exchange">
                  Selected &amp; Rejected External Donors <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </Button>
              <Button variant="outline" size="sm" asChild>
                <Link to="/expiry-rescue">
                  FEFO Competition &amp; Rescue Scores <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </Button>
              <Button variant="outline" size="sm" asChild>
                <Link to="/procurement">
                  Procurement Math &amp; Supplier Scores <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </Button>
            </CardContent>
          </Card>

          {auditForbidden && session ? (
            <RoleRestrictedState
              title="Governance Audit Log Restricted"
              requiredPermission="audit:read"
              currentRole={session.user.role}
              serverDetail={auditForbidden}
            />
          ) : (
            <Card>
              <CardHeader>
                <CardTitle className="text-sm">
                  Persisted Governance Audit Log ({auditLogs.length})
                </CardTitle>
                <CardDescription className="text-xs">
                  Immutable hospital-scoped record of approvals, dispatches, receipts, and inventory
                  mutations
                </CardDescription>
              </CardHeader>
              <CardContent className="px-0 pb-2">
                {auditLogs.length === 0 ? (
                  <EmptyState
                    title="No audit events recorded yet"
                    description="Workflow actions such as transfer approvals and PO receipts appear here."
                  />
                ) : (
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Timestamp</TableHead>
                        <TableHead>Action</TableHead>
                        <TableHead>Actor</TableHead>
                        <TableHead>Resource</TableHead>
                        <TableHead>Details</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {auditLogs.slice(0, 30).map((log) => (
                        <TableRow key={log.id}>
                          <TableCell className="whitespace-nowrap font-mono text-[11px] text-muted-foreground">
                            {formatDateTime(log.created_at)}
                          </TableCell>
                          <TableCell>
                            <Badge variant="outline">{log.action}</Badge>
                          </TableCell>
                          <TableCell className="text-xs">
                            <p className="font-medium text-foreground">{log.actor_email}</p>
                            <p className="text-[10px] text-muted-foreground">{log.actor_role}</p>
                          </TableCell>
                          <TableCell className="font-mono text-xs">{log.resource_id}</TableCell>
                          <TableCell className="max-w-md text-xs text-muted-foreground">
                            {log.details}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                )}
              </CardContent>
            </Card>
          )}
        </TabsContent>
      </Tabs>
    </div>
  );
}
