import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  CalendarClock,
  CheckCircle2,
  HelpCircle,
  PackageCheck,
  RotateCcw,
  Search,
  ShieldCheck,
  TrendingDown,
  TrendingUp,
  Zap,
} from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";
import {
  Area,
  AreaChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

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
import { Skeleton } from "@/components/ui/skeleton";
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
import { useTheme } from "@/context/ThemeContext";
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import { api } from "@/lib/api";
import { cn, formatNumber, formatShortDate } from "@/lib/utils";
import type {
  DepartmentSummary,
  MedicineForecastDetailResponse,
  StockoutForecastsResponse,
} from "@/types/api";

const HORIZONS = [7, 14, 30] as const;

function ConfidenceBadge({ level, score }: { level: string; score: number }) {
  const variant = level === "HIGH" ? "success" : level === "MEDIUM" ? "warning" : "critical";
  return (
    <Badge variant={variant} className="font-mono tabular-nums">
      {level} · {score}%
    </Badge>
  );
}

function UrgencyMeter({ score }: { score: number }) {
  const barColor =
    score >= 70
      ? "bg-rose-600"
      : score >= 45
        ? "bg-amber-500"
        : score >= 22
          ? "bg-sky-600"
          : "bg-emerald-600";

  return (
    <div className="w-20 space-y-1">
      <div className="flex items-center justify-between font-mono text-[11px] font-semibold tabular-nums">
        <span className="text-foreground">{score}</span>
        <span className="text-[10px] font-normal text-muted-foreground">/100</span>
      </div>
      <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
        <div className={`h-full rounded-full ${barColor}`} style={{ width: `${score}%` }} />
      </div>
    </div>
  );
}

export function StockoutForecastsPage() {
  const { session } = useAuth();
  const { explainRecommendation } = useCopilot();
  const { theme } = useTheme();
  const [searchParams, setSearchParams] = useSearchParams();

  const [departments, setDepartments] = useState<DepartmentSummary[]>([]);
  const [scopeDeptId, setScopeDeptId] = useState<string>("HOSPITAL");
  const [horizonDays, setHorizonDays] = useState<number>(30);
  const [risk, setRisk] = useState("ALL");
  const [search, setSearch] = useState(() => searchParams.get("q") ?? "");
  const debouncedSearch = useDebouncedValue(search, 250);

  const [data, setData] = useState<StockoutForecastsResponse | null>(null);
  const [selectedMedId, setSelectedMedId] = useState<number | null>(null);
  const [detail, setDetail] = useState<MedicineForecastDetailResponse | null>(null);

  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const q = searchParams.get("q");
    if (q !== null) setSearch(q);
  }, [searchParams]);

  // Reset department selection on hospital switch
  useEffect(() => {
    setScopeDeptId("HOSPITAL");
    setSelectedMedId(null);
    setDetail(null);
  }, [session?.active_hospital.id]);

  const loadForecasts = useCallback(async () => {
    if (!session) return;
    setLoading(true);
    setError(null);
    try {
      const deptParam = scopeDeptId === "HOSPITAL" ? undefined : Number(scopeDeptId);
      const [hospDetail, fcRes] = await Promise.all([
        api.getActiveHospitalDetail(session.access_token),
        api.getStockoutForecasts(session.access_token, {
          horizonDays,
          departmentId: deptParam,
          risk: risk === "ALL" ? undefined : risk,
          search: debouncedSearch.trim() || undefined,
        }),
      ]);
      setDepartments(hospDetail.departments);
      setData(fcRes);
      setSelectedMedId((prev) => {
        if (prev && fcRes.items.some((i) => i.medicine_id === prev)) return prev;
        return fcRes.items[0]?.medicine_id ?? null;
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load predictive forecasts.");
    } finally {
      setLoading(false);
    }
  }, [session, scopeDeptId, horizonDays, risk, debouncedSearch]);

  useEffect(() => {
    void loadForecasts();
  }, [loadForecasts]);

  const loadMedicineDetail = useCallback(async () => {
    if (!session || !selectedMedId) {
      setDetail(null);
      return;
    }
    setDetailLoading(true);
    try {
      const deptParam = scopeDeptId === "HOSPITAL" ? undefined : Number(scopeDeptId);
      const res = await api.getMedicineForecastDetail(session.access_token, selectedMedId, {
        horizonDays,
        departmentId: deptParam,
      });
      setDetail(res);
    } catch {
      setDetail(null);
    } finally {
      setDetailLoading(false);
    }
  }, [session, selectedMedId, horizonDays, scopeDeptId]);

  useEffect(() => {
    void loadMedicineDetail();
  }, [loadMedicineDetail]);

  const hasFilters = risk !== "ALL" || search.trim() !== "" || scopeDeptId !== "HOSPITAL";
  const resetFilters = () => {
    setRisk("ALL");
    setSearch("");
    setScopeDeptId("HOSPITAL");
    if (searchParams.has("q")) setSearchParams({});
  };

  if (loading && !data) return <PageLoadingSkeleton />;
  if (error) return <ErrorBanner message={error} onRetry={() => void loadForecasts()} />;
  if (!data) return null;

  const gridStroke = theme === "dark" ? "#243247" : "#e2e8f0";
  const tickColor = theme === "dark" ? "#94a3b8" : "#64748b";
  const tooltipBg = theme === "dark" ? "#131d31" : "#ffffff";
  const tooltipBorder = theme === "dark" ? "#25344b" : "#dce3ec";
  const actualStroke = theme === "dark" ? "#cbd5e1" : "#1e293b";

  const bt = data.portfolio_backtest;

  return (
    <div className="space-y-5">
      {/* Header & Horizon / Scope Controls */}
      <div className="flex flex-col justify-between gap-3 lg:flex-row lg:items-center">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-xl font-semibold tracking-tight text-foreground">
              Stockout Forecasts
            </h1>
            <Badge variant="teal">{data.hospital_code}</Badge>
            <Badge variant="outline">
              {data.scope_type === "DEPARTMENT"
                ? `${data.scope_department_name} Scope`
                : "Hospital-Wide Scope"}
            </Badge>
          </div>
          <p className="mt-0.5 text-sm text-muted-foreground">
            Estimate which medicines may run out over the next 7, 14, or 30 days based on recent
            hospital usage, expiry dates, and incoming deliveries.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* 7 / 14 / 30 Day Forecast View Switcher */}
          <div
            role="group"
            aria-label="Forecast horizon"
            className="inline-flex rounded-md border border-border bg-muted/60 p-0.5"
          >
            {HORIZONS.map((h) => (
              <button
                key={h}
                type="button"
                onClick={() => setHorizonDays(h)}
                className={cn(
                  "rounded px-2.5 py-1 text-xs font-medium transition-colors",
                  horizonDays === h
                    ? "bg-card text-foreground shadow-sm"
                    : "text-muted-foreground hover:text-foreground"
                )}
              >
                {h}-Day
              </button>
            ))}
          </div>

          {/* Hospital-wide vs Department-wise Scope Selector */}
          <Select value={scopeDeptId} onValueChange={setScopeDeptId}>
            <SelectTrigger className="w-[185px]" aria-label="Forecast scope">
              <SelectValue placeholder="Select scope" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="HOSPITAL">Hospital-Wide (All 6 Depts)</SelectItem>
              {departments.map((d) => (
                <SelectItem key={d.id} value={String(d.id)}>
                  {d.name} ({d.code})
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>

      {/* KPI Row including Actual Walk-Forward Backtest Error Metrics */}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Critical & High Alerts"
          value={data.critical_risk_count + data.high_risk_count}
          sublabel={`${data.critical_risk_count} critical · ${data.high_risk_count} high · ${data.watch_risk_count} watch`}
          icon={AlertTriangle}
          tone={data.critical_risk_count > 0 ? "critical" : "warning"}
        />
        <StatCard
          label={`Stockouts Within ${horizonDays}d`}
          value={data.stockouts_within_horizon}
          sublabel={`Out of ${data.total_medicines_evaluated} medicines evaluated`}
          icon={CalendarClock}
          tone={data.stockouts_within_horizon > 0 ? "warning" : "teal"}
        />
        <StatCard
          label={`Confirmed Incoming (${horizonDays}d)`}
          value={formatNumber(data.total_confirmed_incoming_units)}
          sublabel={`${formatNumber(data.total_expiring_in_horizon_units)} units expiring in window`}
          icon={PackageCheck}
          tone="teal"
        />
        <StatCard
          label={`Forecast Error (${bt.holdout_days}d test)`}
          value={bt.avg_wape_pct !== null ? `${bt.avg_wape_pct.toFixed(1)}%` : "N/A"}
          sublabel={
            bt.medicines_backtested > 0
              ? `Avg daily error: ${bt.avg_mae} units/day · Bias ${bt.avg_bias >= 0 ? "+" : ""}${bt.avg_bias}`
              : "Insufficient history to measure accuracy"
          }
          icon={ShieldCheck}
          tone="default"
        />
      </div>

      {/* Critical Medicine Alerts Strip */}
      {data.critical_alerts.length > 0 && (
        <Card>
          <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-3">
            <div className="space-y-1">
              <CardTitle>Critical Medicine Alerts ({data.critical_alerts.length})</CardTitle>
              <CardDescription>
                Highest-urgency items ranked by shortage urgency score (0–100); click to inspect
                depletion curve
              </CardDescription>
            </div>
            <div className="flex items-center gap-2">
              <Button variant="outline" size="sm" asChild>
                <Link to="/procurement">
                  Procurement
                  <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </Button>
              <Button variant="outline" size="sm" asChild>
                <Link to="/exchange">
                  Medicine Exchange
                  <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </Button>
            </div>
          </CardHeader>
          <CardContent>
            <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
              {data.critical_alerts.map((alert) => {
                const isSelected = alert.medicine_id === selectedMedId;
                return (
                  <button
                    key={alert.medicine_id}
                    type="button"
                    onClick={() => setSelectedMedId(alert.medicine_id)}
                    className={cn(
                      "rounded-md border p-3 text-left transition-colors",
                      isSelected
                        ? "border-primary bg-accent/40"
                        : "border-border bg-card hover:bg-muted/50"
                    )}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5">
                        <CriticalityBadge criticality={alert.criticality} />
                        <Badge variant={alert.urgency_score >= 70 ? "critical" : "warning"}>
                          Urgency {alert.urgency_score}/100
                        </Badge>
                      </div>
                      <span className="font-mono text-[11px] font-semibold text-foreground tabular-nums">
                        {alert.predicted_stockout_date
                          ? formatShortDate(alert.predicted_stockout_date)
                          : "No stockout"}
                      </span>
                    </div>
                    <p className="mt-2 truncate text-xs font-semibold text-foreground">
                      {alert.medicine_name}{" "}
                      <span className="font-mono font-normal text-muted-foreground">
                        ({alert.strength})
                      </span>
                    </p>
                    <p className="mt-0.5 text-[11px] text-muted-foreground">
                      {alert.days_of_supply !== null
                        ? `${alert.days_of_supply.toFixed(1)}d usable cover`
                        : "Zero usage"}{" "}
                      &middot; {alert.supplier_lead_time_days}d supplier lead
                      {alert.expiring_within_horizon_units > 0 &&
                        ` · ${alert.expiring_within_horizon_units} expiring`}
                    </p>
                    <p className="mt-1.5 text-[11px] font-medium text-primary">
                      {alert.recommended_action}
                    </p>
                  </button>
                );
              })}
            </div>
          </CardContent>
        </Card>
      )}

      {/* Selected Medicine Deep-Dive Charts: Historical vs Predicted + Usable Depletion */}
      <div className="grid gap-4 lg:grid-cols-12">
        <Card className="lg:col-span-6">
          <CardHeader className="pb-3">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <CardTitle>
                  Historical vs. Predicted Consumption
                  {detail ? ` — ${detail.item.medicine_name}` : ""}
                </CardTitle>
                <CardDescription>
                  {detail
                    ? `30d actual + ${detail.item.backtest.test_days}d walk-forward backtest vs. ${horizonDays}d damped EWMA forecast (${detail.scope_label})`
                    : "Select a medicine below to inspect model fit and demand forecast"}
                </CardDescription>
              </div>
              {detail && (
                <div className="flex items-center gap-2">
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() =>
                      void explainRecommendation(
                        `Why is ${detail.item.medicine_name} flagged as ${detail.item.risk_level} stockout risk?`,
                        {
                          recommendation_type: "stockout",
                          medicine_id: detail.item.medicine_id,
                          medicine_name: detail.item.medicine_name,
                          department_id: scopeDeptId !== "HOSPITAL" ? Number(scopeDeptId) : null,
                        }
                      )
                    }
                    className="h-7 gap-1 text-[11px]"
                  >
                    <HelpCircle className="h-3.5 w-3.5" />
                    Why this recommendation?
                  </Button>
                  <ConfidenceBadge
                    level={detail.item.confidence_level}
                    score={detail.item.confidence_score}
                  />
                </div>
              )}
            </div>
          </CardHeader>
          <CardContent>
            {detailLoading && !detail ? (
              <Skeleton className="h-64 w-full" />
            ) : !detail ? (
              <EmptyState
                title="No medicine selected"
                description="Select a medicine row in the forecast table to view its historical vs. predicted chart."
              />
            ) : (
              <>
                <div className="h-60 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart
                      data={detail.consumption_chart}
                      margin={{ top: 8, right: 12, left: -14, bottom: 0 }}
                    >
                      <CartesianGrid strokeDasharray="3 3" stroke={gridStroke} vertical={false} />
                      <XAxis
                        dataKey="date"
                        tick={{ fontSize: 10, fill: tickColor }}
                        tickFormatter={(v: string) => v.slice(5)}
                        minTickGap={22}
                        axisLine={{ stroke: gridStroke }}
                        tickLine={false}
                      />
                      <YAxis
                        tick={{ fontSize: 10, fill: tickColor }}
                        axisLine={false}
                        tickLine={false}
                      />
                      <Tooltip
                        contentStyle={{
                          backgroundColor: tooltipBg,
                          borderColor: tooltipBorder,
                          borderRadius: "6px",
                          fontSize: "11px",
                        }}
                        labelFormatter={(l: string) => formatShortDate(l)}
                      />
                      <Legend wrapperStyle={{ fontSize: "11px" }} />
                      <Line
                        type="monotone"
                        dataKey="actual_consumption"
                        name="Historical Actual"
                        stroke={actualStroke}
                        strokeWidth={1.8}
                        dot={false}
                        connectNulls={false}
                      />
                      <Line
                        type="monotone"
                        dataKey="backtest_predicted"
                        name="Backtest Predicted"
                        stroke="#d97706"
                        strokeWidth={1.8}
                        strokeDasharray="4 3"
                        dot={false}
                        connectNulls={false}
                      />
                      <Line
                        type="monotone"
                        dataKey="forecast_predicted"
                        name={`${horizonDays}d Predicted Usage`}
                        stroke="#0f766e"
                        strokeWidth={2.2}
                        dot={false}
                        connectNulls={false}
                      />
                    </LineChart>
                  </ResponsiveContainer>
                </div>

                {/* Expandable Forecast Accuracy & Statistical Diagnostics */}
                <details className="mt-3 border-t border-border pt-3">
                  <summary className="cursor-pointer text-xs font-medium text-muted-foreground hover:text-foreground">
                    Forecast accuracy &amp; statistical diagnostics (Weighted Error:{" "}
                    {detail.item.backtest.wape_pct !== null
                      ? `${detail.item.backtest.wape_pct}%`
                      : "Insufficient history"}
                    )
                  </summary>
                  <div className="mt-2.5 grid grid-cols-2 gap-2 text-xs sm:grid-cols-5">
                    <div>
                      <p className="text-muted-foreground">Avg Error (MAE)</p>
                      <p className="font-mono font-semibold text-foreground tabular-nums">
                        {detail.item.backtest.mae} u/d
                      </p>
                    </div>
                    <div>
                      <p className="text-muted-foreground">Peak Error (RMSE)</p>
                      <p className="font-mono font-semibold text-foreground tabular-nums">
                        {detail.item.backtest.rmse} u/d
                      </p>
                    </div>
                    <div>
                      <p className="text-muted-foreground">Avg % Error (MAPE)</p>
                      <p className="font-mono font-semibold text-foreground tabular-nums">
                        {detail.item.backtest.mape_pct !== null
                          ? `${detail.item.backtest.mape_pct}%`
                          : "N/A"}
                      </p>
                    </div>
                    <div>
                      <p className="text-muted-foreground">Weighted % Error</p>
                      <p className="font-mono font-semibold text-primary tabular-nums">
                        {detail.item.backtest.wape_pct !== null
                          ? `${detail.item.backtest.wape_pct}%`
                          : "N/A"}
                      </p>
                    </div>
                    <div>
                      <p className="text-muted-foreground">Forecast Bias</p>
                      <p className="font-mono font-semibold text-foreground tabular-nums">
                        {detail.item.backtest.bias >= 0 ? "+" : ""}
                        {detail.item.backtest.bias}
                      </p>
                    </div>
                  </div>
                </details>
              </>
            )}
          </CardContent>
        </Card>

        <Card className="lg:col-span-6">
          <CardHeader className="pb-3">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <CardTitle>
                  Projected Usable Inventory Depletion ({horizonDays}d)
                </CardTitle>
                <CardDescription>
                  FEFO simulation accounting for batch expiry write-offs &amp; confirmed incoming
                  deliveries
                </CardDescription>
              </div>
              {detail && (
                <Badge variant={detail.item.stockout_within_horizon ? "critical" : "success"}>
                  {detail.item.stockout_within_horizon && detail.item.predicted_stockout_date
                    ? `Stockout ${formatShortDate(detail.item.predicted_stockout_date)}`
                    : `End Stock: ${formatNumber(detail.item.projected_ending_stock)}`}
                </Badge>
              )}
            </div>
          </CardHeader>
          <CardContent>
            {detailLoading && !detail ? (
              <Skeleton className="h-64 w-full" />
            ) : !detail ? (
              <EmptyState
                title="No depletion trajectory available"
                description="Select a medicine to inspect its projected FEFO inventory curve."
              />
            ) : (
              <>
                <div className="h-60 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <AreaChart
                      data={detail.depletion_chart}
                      margin={{ top: 8, right: 12, left: -14, bottom: 0 }}
                    >
                      <CartesianGrid strokeDasharray="3 3" stroke={gridStroke} vertical={false} />
                      <XAxis
                        dataKey="date"
                        tick={{ fontSize: 10, fill: tickColor }}
                        tickFormatter={(v: string) => v.slice(5)}
                        minTickGap={18}
                        axisLine={{ stroke: gridStroke }}
                        tickLine={false}
                      />
                      <YAxis
                        tick={{ fontSize: 10, fill: tickColor }}
                        axisLine={false}
                        tickLine={false}
                      />
                      <Tooltip
                        contentStyle={{
                          backgroundColor: tooltipBg,
                          borderColor: tooltipBorder,
                          borderRadius: "6px",
                          fontSize: "11px",
                        }}
                        labelFormatter={(l: string) => formatShortDate(l)}
                      />
                      <ReferenceLine
                        y={Math.max(
                          detail.item.calculated_safety_stock,
                          detail.item.configured_safety_stock
                        )}
                        stroke="#d97706"
                        strokeDasharray="4 4"
                        label={{
                          value: "Safety Stock",
                          position: "insideTopRight",
                          fill: "#d97706",
                          fontSize: 10,
                        }}
                      />
                      <Area
                        type="monotone"
                        dataKey="projected_usable_stock"
                        name="Projected Usable Stock"
                        stroke="#0f766e"
                        strokeWidth={2}
                        fill="#0f766e"
                        fillOpacity={0.14}
                      />
                    </AreaChart>
                  </ResponsiveContainer>
                </div>

                <div className="mt-3 grid grid-cols-2 gap-2 border-t border-border pt-3 text-[11px] sm:grid-cols-4">
                  <div>
                    <p className="text-muted-foreground">Current Usable</p>
                    <p className="font-mono font-semibold text-foreground tabular-nums">
                      {formatNumber(detail.item.units_on_hand)}
                    </p>
                  </div>
                  <div>
                    <p className="text-muted-foreground">Confirmed Incoming</p>
                    <p className="font-mono font-semibold text-emerald-700 dark:text-emerald-400 tabular-nums">
                      +{formatNumber(detail.item.confirmed_incoming_units)}
                    </p>
                  </div>
                  <div>
                    <p className="text-muted-foreground">Expiring in {horizonDays}d</p>
                    <p className="font-mono font-semibold text-amber-700 dark:text-amber-300 tabular-nums">
                      -{formatNumber(detail.item.expiring_within_horizon_units)}
                    </p>
                  </div>
                  <div>
                    <p className="text-muted-foreground">Dynamic Safety / ROP</p>
                    <p className="font-mono font-semibold text-foreground tabular-nums">
                      {detail.item.calculated_safety_stock} / {detail.item.reorder_point}
                    </p>
                  </div>
                </div>
              </>
            )}
          </CardContent>
        </Card>
      </div>

      {/* Complete Forecast Table */}
      <Card>
        <CardHeader className="pb-4">
          <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
            <div>
              <CardTitle>
                Demand &amp; Stockout Intelligence Table ({data.items.length})
              </CardTitle>
              <CardDescription>
                Click any row to inspect its 30-day actual vs. predicted chart and FEFO depletion
                curve
              </CardDescription>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative w-52">
                <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-muted-foreground" />
                <Input
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Search medicine or NDC..."
                  className="h-8 pl-8"
                />
              </div>
              <Select value={risk} onValueChange={setRisk}>
                <SelectTrigger className="w-[140px]">
                  <SelectValue placeholder="All risk tiers" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="ALL">All Risk Tiers</SelectItem>
                  <SelectItem value="CRITICAL">Critical (≥70)</SelectItem>
                  <SelectItem value="HIGH">High (45–69)</SelectItem>
                  <SelectItem value="WATCH">Watch (22–44)</SelectItem>
                  <SelectItem value="STABLE">Stable (&lt;22)</SelectItem>
                </SelectContent>
              </Select>
              {hasFilters && (
                <Button variant="ghost" size="sm" onClick={resetFilters}>
                  <RotateCcw className="h-3.5 w-3.5" />
                  Reset
                </Button>
              )}
            </div>
          </div>
        </CardHeader>
        <CardContent className="px-0 pb-2">
          {data.items.length === 0 ? (
            <EmptyState
              icon={CheckCircle2}
              title="No matching forecasts"
              description="Adjust your department scope, risk tier, or search query."
              actionLabel={hasFilters ? "Reset filters" : undefined}
              onAction={hasFilters ? resetFilters : undefined}
            />
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Medicine</TableHead>
                  <TableHead className="text-right">Usable / Incoming</TableHead>
                  <TableHead className="text-right">Daily Usage (7d / 30d / Forecast)</TableHead>
                  <TableHead>Trend &amp; Stability</TableHead>
                  <TableHead className="text-right">Safety Stock</TableHead>
                  <TableHead>Predicted Stockout</TableHead>
                  <TableHead>Urgency</TableHead>
                  <TableHead>Confidence</TableHead>
                  <TableHead>Recommended Action</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {data.items.map((item) => {
                  const isSelected = item.medicine_id === selectedMedId;
                  return (
                    <TableRow
                      key={item.medicine_id}
                      onClick={() => setSelectedMedId(item.medicine_id)}
                      className={cn("cursor-pointer", isSelected && "bg-accent/40 hover:bg-accent/50")}
                    >
                      <TableCell>
                        <div className="flex items-center gap-1.5">
                          <p className="font-medium text-foreground">{item.medicine_name}</p>
                        </div>
                        <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
                          <CriticalityBadge criticality={item.criticality} />
                          <span className="font-mono text-[10px] text-muted-foreground">
                            {item.strength}
                          </span>
                        </div>
                      </TableCell>

                      <TableCell className="text-right font-mono tabular-nums">
                        <p className="font-semibold text-foreground">
                          {formatNumber(item.units_on_hand)}
                        </p>
                        <p className="text-[10px] text-muted-foreground">
                          {item.confirmed_incoming_units > 0 && (
                            <span className="text-emerald-700 dark:text-emerald-400">
                              +{item.confirmed_incoming_units} in
                            </span>
                          )}
                          {item.confirmed_incoming_units > 0 &&
                            item.expiring_within_horizon_units > 0 &&
                            " · "}
                          {item.expiring_within_horizon_units > 0 && (
                            <span className="text-amber-700 dark:text-amber-300">
                              -{item.expiring_within_horizon_units} exp
                            </span>
                          )}
                          {item.confirmed_incoming_units === 0 &&
                            item.expiring_within_horizon_units === 0 &&
                            `Lead ${item.supplier_lead_time_days}d`}
                        </p>
                      </TableCell>

                      <TableCell className="text-right font-mono text-xs tabular-nums">
                        <p className="font-semibold text-primary">
                          {item.ewma_daily.toFixed(1)}/d
                        </p>
                        <p className="text-[10px] text-muted-foreground">
                          7d: {item.ma_7.toFixed(1)} · 30d: {item.ma_30.toFixed(1)}
                        </p>
                      </TableCell>

                      <TableCell>
                        <div className="flex items-center gap-1">
                          {item.trend_direction === "SPIKE" ? (
                            <Badge variant="critical" className="gap-0.5">
                              <Zap className="h-3 w-3" />
                              Spike +{item.spike_magnitude_pct.toFixed(0)}%
                            </Badge>
                          ) : item.trend_direction === "RISING" ? (
                            <Badge variant="warning" className="gap-0.5">
                              <TrendingUp className="h-3 w-3" />+{item.trend_slope_weekly_pct}%/wk
                            </Badge>
                          ) : item.trend_direction === "FALLING" ? (
                            <Badge variant="info" className="gap-0.5">
                              <TrendingDown className="h-3 w-3" />
                              {item.trend_slope_weekly_pct}%/wk
                            </Badge>
                          ) : (
                            <Badge variant="outline" className="gap-0.5">
                              <Activity className="h-3 w-3" />
                              Stable
                            </Badge>
                          )}
                        </div>
                        <p className="mt-0.5 font-mono text-[10px] text-muted-foreground">
                          CV {item.coefficient_of_variation.toFixed(2)} · σ={item.demand_std_30d}
                        </p>
                      </TableCell>

                      <TableCell className="text-right font-mono text-xs tabular-nums">
                        <p className="font-semibold text-foreground">
                          {formatNumber(item.calculated_safety_stock)}
                        </p>
                        <p className="text-[10px] text-muted-foreground">
                          Policy: {formatNumber(item.configured_safety_stock)}
                        </p>
                      </TableCell>

                      <TableCell className="font-mono text-xs tabular-nums">
                        {item.predicted_stockout_date ? (
                          <>
                            <p
                              className={
                                item.stockout_within_horizon
                                  ? "font-semibold text-rose-600 dark:text-rose-400"
                                  : "text-foreground"
                              }
                            >
                              {formatShortDate(item.predicted_stockout_date)}
                            </p>
                            <p className="text-[10px] text-muted-foreground">
                              {item.days_of_supply !== null
                                ? `${item.days_of_supply.toFixed(1)}d cover`
                                : "—"}
                            </p>
                          </>
                        ) : (
                          <span className="text-muted-foreground">No stockout</span>
                        )}
                      </TableCell>

                      <TableCell>
                        <UrgencyMeter score={item.urgency_score} />
                      </TableCell>

                      <TableCell>
                        <ConfidenceBadge
                          level={item.confidence_level}
                          score={item.confidence_score}
                        />
                        <p className="mt-0.5 font-mono text-[10px] text-muted-foreground">
                          {item.backtest.wape_pct !== null
                            ? `Error ${item.backtest.wape_pct}%`
                            : `${item.observed_days}d history`}
                        </p>
                      </TableCell>

                      <TableCell className="max-w-[260px] text-xs text-foreground">
                        <p className="font-medium">{item.recommended_action}</p>
                        {item.risk_explanation && (
                          <p className="mt-0.5 text-[11px] text-muted-foreground">
                            {item.risk_explanation}
                          </p>
                        )}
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
