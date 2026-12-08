import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  Building2,
  HeartPulse,
  Package,
  Pencil,
  Plus,
  Search,
  ShieldAlert,
  Syringe,
} from "lucide-react";
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import {
  BatchFormModal,
  FefoDispenseModal,
} from "@/components/inventory/InventoryModals";
import { ModalShell } from "@/components/shared/ModalShell";
import { StatCard } from "@/components/shared/StatCard";
import { EmptyState, ErrorBanner, PageLoadingSkeleton } from "@/components/shared/StateViews";
import { StockStatusBadge } from "@/components/shared/StatusBadges";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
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
import { api } from "@/lib/api";
import { cn, formatNumber, formatShortDate } from "@/lib/utils";
import type {
  DepartmentAvailabilityMatrixResponse,
  DepartmentDetailResponse,
  DepartmentMedicineRow,
  HospitalDetail,
  MedicineCatalogItem,
  SupplierRead,
} from "@/types/api";

export function DepartmentsPage() {
  const { session, hasPermission } = useAuth();
  const { theme } = useTheme();
  const canWrite = hasPermission("inventory:write");

  const [hospital, setHospital] = useState<HospitalDetail | null>(null);
  const [selectedDeptId, setSelectedDeptId] = useState<number | null>(null);
  const [deptDetail, setDeptDetail] = useState<DepartmentDetailResponse | null>(null);
  const [matrix, setMatrix] = useState<DepartmentAvailabilityMatrixResponse | null>(null);
  const [medicines, setMedicines] = useState<MedicineCatalogItem[]>([]);
  const [suppliers, setSuppliers] = useState<SupplierRead[]>([]);
  const [matrixSearch, setMatrixSearch] = useState("");

  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Modals
  const [addBatchOpen, setAddBatchOpen] = useState(false);
  const [dispenseOpen, setDispenseOpen] = useState(false);
  const [dispenseMedId, setDispenseMedId] = useState<number | undefined>(undefined);
  const [editingSafetyRow, setEditingSafetyRow] = useState<DepartmentMedicineRow | null>(null);
  const [safetyInput, setSafetyInput] = useState("");
  const [parInput, setParInput] = useState("");
  const [savingSafety, setSavingSafety] = useState(false);

  const loadHospitalAndMatrix = useCallback(async () => {
    if (!session) return;
    setLoading(true);
    setError(null);
    try {
      const [hospRes, matrixRes, medRes, supRes] = await Promise.all([
        api.getActiveHospitalDetail(session.access_token),
        api.getDepartmentAvailabilityMatrix(session.access_token),
        api.getMedicines(session.access_token),
        api.getSuppliers(session.access_token),
      ]);
      setHospital(hospRes);
      setMatrix(matrixRes);
      setMedicines(medRes);
      setSuppliers(supRes);

      setSelectedDeptId((prev) => {
        if (prev && hospRes.departments.some((d) => d.id === prev)) return prev;
        return hospRes.departments[0]?.id ?? null;
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load hospital departments.");
    } finally {
      setLoading(false);
    }
  }, [session]);

  useEffect(() => {
    void loadHospitalAndMatrix();
  }, [loadHospitalAndMatrix]);

  const loadSelectedDepartment = useCallback(async () => {
    if (!session || !selectedDeptId) return;
    setDetailLoading(true);
    try {
      const detail = await api.getDepartmentDetail(session.access_token, selectedDeptId);
      setDeptDetail(detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load department inventory.");
    } finally {
      setDetailLoading(false);
    }
  }, [session, selectedDeptId]);

  useEffect(() => {
    void loadSelectedDepartment();
  }, [loadSelectedDepartment]);

  const refreshAll = async () => {
    await Promise.all([loadHospitalAndMatrix(), loadSelectedDepartment()]);
  };

  const openSafetyModal = (row: DepartmentMedicineRow) => {
    setEditingSafetyRow(row);
    setSafetyInput(String(row.min_safety_stock));
    setParInput(String(row.par_level));
  };

  const handleSaveSafetyStock = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!session || !selectedDeptId || !editingSafetyRow) return;
    const minVal = Number(safetyInput);
    const parVal = Number(parInput);
    if (!Number.isInteger(minVal) || minVal < 0) return;

    setSavingSafety(true);
    try {
      await api.updateDepartmentSafetyStock(
        session.access_token,
        selectedDeptId,
        editingSafetyRow.medicine_id,
        {
          min_safety_stock: minVal,
          par_level: Number.isInteger(parVal) && parVal >= minVal ? parVal : minVal * 2,
        }
      );
      setNotice(
        `Updated safety stock for ${editingSafetyRow.medicine_name} in ${deptDetail?.department.name ?? "department"}.`
      );
      setEditingSafetyRow(null);
      await refreshAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update safety stock.");
    } finally {
      setSavingSafety(false);
    }
  };

  if (loading && !hospital) return <PageLoadingSkeleton />;
  if (error && !hospital) return <ErrorBanner message={error} onRetry={() => void loadHospitalAndMatrix()} />;
  if (!hospital || !session) return null;

  const gridStroke = theme === "dark" ? "#243247" : "#e2e8f0";
  const tickColor = theme === "dark" ? "#94a3b8" : "#64748b";
  const tooltipBg = theme === "dark" ? "#131d31" : "#ffffff";
  const tooltipBorder = theme === "dark" ? "#25344b" : "#dce3ec";

  const filteredMatrixRows = (matrix?.rows ?? []).filter((r) => {
    const q = matrixSearch.trim().toLowerCase();
    if (!q) return true;
    return (
      r.medicine_name.toLowerCase().includes(q) ||
      r.category.toLowerCase().includes(q) ||
      r.strength.toLowerCase().includes(q) ||
      r.ndc_code.toLowerCase().includes(q)
    );
  });

  return (
    <div className="space-y-5">
      <div className="flex flex-col justify-between gap-2 sm:flex-row sm:items-center">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-lg font-semibold tracking-tight text-foreground">Departments</h1>
            <Badge variant="teal">{hospital.code}</Badge>
          </div>
          <p className="text-xs text-muted-foreground">
            Per-department FEFO inventory, 90-day consumption history, and safety stock requirements
            at <span className="font-medium text-foreground">{hospital.name}</span>.
          </p>
        </div>
        {canWrite && selectedDeptId && (
          <div className="flex items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                setDispenseMedId(undefined);
                setDispenseOpen(true);
              }}
            >
              <Syringe className="h-3.5 w-3.5" />
              FEFO Dispense
            </Button>
            <Button size="sm" onClick={() => setAddBatchOpen(true)}>
              <Plus className="h-3.5 w-3.5" />
              Add Dept Batch
            </Button>
          </div>
        )}
      </div>

      {error && <ErrorBanner message={error} onRetry={() => void refreshAll()} />}

      {notice && (
        <div className="flex items-center justify-between rounded-md border border-emerald-200 bg-emerald-50/70 px-3.5 py-2 text-xs text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950/50 dark:text-emerald-300">
          <span>{notice}</span>
          <button
            type="button"
            onClick={() => setNotice(null)}
            className="text-[11px] font-medium underline"
          >
            Dismiss
          </button>
        </div>
      )}

      <Tabs defaultValue="workspace">
        <TabsList>
          <TabsTrigger value="workspace">
            Department Workspace ({hospital.departments.length} Departments)
          </TabsTrigger>
          <TabsTrigger value="matrix">
            Medicine Availability Across All Departments ({matrix?.rows.length ?? 0})
          </TabsTrigger>
        </TabsList>

        {/* Tab 1: Per-Department Workspace */}
        <TabsContent value="workspace" className="space-y-5">
          {/* Interactive 6-Department Selector Cards */}
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
            {hospital.departments.map((dept) => {
              const selected = dept.id === selectedDeptId;
              return (
                <button
                  key={dept.id}
                  type="button"
                  onClick={() => setSelectedDeptId(dept.id)}
                  className={cn(
                    "rounded-lg border p-3.5 text-left transition-colors",
                    selected
                      ? "border-primary bg-accent/50"
                      : "border-border bg-card hover:bg-muted/50"
                  )}
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <Badge variant={selected ? "teal" : "outline"}>{dept.code}</Badge>
                    {dept.is_critical_care && (
                      <HeartPulse className="h-3.5 w-3.5 text-rose-600 dark:text-rose-400" />
                    )}
                  </div>
                  <p className="mt-2 truncate text-xs font-semibold text-foreground">
                    {dept.name}
                  </p>
                  <p className="mt-0.5 font-mono text-[11px] text-muted-foreground tabular-nums">
                    {formatNumber(dept.total_units_on_hand)} units &middot;{" "}
                    {dept.active_batch_count} lots
                  </p>
                  <p className="mt-0.5 text-[10px] text-muted-foreground tabular-nums">
                    Safety: {formatNumber(dept.total_safety_stock)} &middot;{" "}
                    {formatNumber(dept.units_consumed_30d)}/30d
                  </p>
                </button>
              );
            })}
          </div>

          {detailLoading && !deptDetail ? (
            <PageLoadingSkeleton />
          ) : deptDetail ? (
            <div className="space-y-5">
              {/* Selected Department KPIs */}
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <StatCard
                  label={`${deptDetail.department.name} Stock`}
                  value={formatNumber(deptDetail.department.total_units_on_hand)}
                  sublabel={`${deptDetail.department.active_batch_count} FEFO batches · ${deptDetail.department.bed_count} beds`}
                  icon={Package}
                  tone="teal"
                />
                <StatCard
                  label="Safety Stock Requirement"
                  value={formatNumber(deptDetail.department.total_safety_stock)}
                  sublabel={`Across ${deptDetail.medicines.length} assigned medicines`}
                  icon={ShieldAlert}
                  tone="default"
                />
                <StatCard
                  label="30-Day Department Usage"
                  value={formatNumber(deptDetail.department.units_consumed_30d)}
                  sublabel={`Demand factor ${deptDetail.department.demand_multiplier.toFixed(2)}x`}
                  icon={Activity}
                  tone="default"
                />
                <StatCard
                  label="At-Risk Batches"
                  value={deptDetail.department.low_or_critical_batches}
                  sublabel={deptDetail.department.specialty}
                  icon={Building2}
                  tone={deptDetail.department.low_or_critical_batches > 0 ? "warning" : "default"}
                />
              </div>

              {/* Department 90-Day Consumption History Chart */}
              <Card>
                <CardHeader className="pb-3">
                  <CardTitle>{deptDetail.department.name} — 90-Day Consumption History</CardTitle>
                  <CardDescription>
                    Daily units dispensed specifically by {deptDetail.department.name} (
                    {deptDetail.department.code})
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <div className="h-56 w-full">
                    <ResponsiveContainer width="100%" height="100%">
                      <LineChart
                        data={deptDetail.consumption_trend_90d}
                        margin={{ top: 6, right: 12, left: -14, bottom: 0 }}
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

              {/* Department Inventory & Safety Stock Table */}
              <Card>
                <CardHeader className="pb-3">
                  <CardTitle>
                    {deptDetail.department.name} Inventory &amp; Safety Stock Policies (
                    {deptDetail.medicines.length})
                  </CardTitle>
                  <CardDescription>
                    Batch-level FEFO tracking and editable department safety stock thresholds
                  </CardDescription>
                </CardHeader>
                <CardContent className="px-0 pb-2">
                  {deptDetail.medicines.length === 0 ? (
                    <EmptyState
                      title="No inventory assigned to this department"
                      description="Use Add Dept Batch to stock medicines in this department."
                    />
                  ) : (
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Medicine &amp; Strength</TableHead>
                          <TableHead className="text-right">Dept Qty</TableHead>
                          <TableHead>FEFO Batches</TableHead>
                          <TableHead>Earliest Expiry</TableHead>
                          <TableHead className="text-right">Avg Daily</TableHead>
                          <TableHead className="text-right">Days Left</TableHead>
                          <TableHead className="text-right">Safety / Par</TableHead>
                          <TableHead>Status</TableHead>
                          {canWrite && <TableHead className="text-right">Actions</TableHead>}
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {deptDetail.medicines.map((row) => (
                          <TableRow key={row.medicine_id}>
                            <TableCell>
                              <p className="font-medium text-foreground">{row.medicine_name}</p>
                              <p className="text-[11px] text-muted-foreground">
                                <span className="font-mono">{row.strength}</span> &middot;{" "}
                                {row.dosage_form} &middot; {row.category}
                              </p>
                            </TableCell>
                            <TableCell className="text-right font-mono font-semibold text-foreground tabular-nums">
                              {formatNumber(row.total_quantity)}
                              {row.expired_quantity > 0 && (
                                <p className="text-[10px] font-normal text-rose-600 dark:text-rose-400">
                                  {row.expired_quantity} expired
                                </p>
                              )}
                            </TableCell>
                            <TableCell>
                              <div className="flex flex-wrap gap-1">
                                {row.batches.map((b) => (
                                  <span
                                    key={b.id}
                                    className="rounded border border-border bg-muted/60 px-1.5 py-0.5 font-mono text-[10px]"
                                  >
                                    {b.batch_number} ({b.quantity_on_hand})
                                  </span>
                                ))}
                              </div>
                            </TableCell>
                            <TableCell className="font-mono text-xs tabular-nums">
                              {row.earliest_expiry_date
                                ? formatShortDate(row.earliest_expiry_date)
                                : "—"}
                            </TableCell>
                            <TableCell className="text-right font-mono tabular-nums">
                              {row.avg_daily_consumption.toFixed(1)}/d
                            </TableCell>
                            <TableCell className="text-right font-mono font-semibold tabular-nums">
                              {row.predicted_days_remaining !== null
                                ? `${row.predicted_days_remaining.toFixed(1)}d`
                                : "—"}
                            </TableCell>
                            <TableCell className="text-right font-mono tabular-nums">
                              <span className="font-semibold text-foreground">
                                {formatNumber(row.min_safety_stock)}
                              </span>
                              <span className="text-muted-foreground">
                                {" "}
                                / {formatNumber(row.par_level)}
                              </span>
                            </TableCell>
                            <TableCell>
                              <StockStatusBadge status={row.status} />
                            </TableCell>
                            {canWrite && (
                              <TableCell className="text-right">
                                <div className="inline-flex items-center gap-1">
                                  <Button
                                    variant="ghost"
                                    size="sm"
                                    onClick={() => openSafetyModal(row)}
                                    title="Edit department safety stock"
                                  >
                                    <Pencil className="h-3.5 w-3.5" />
                                    Safety
                                  </Button>
                                  <Button
                                    variant="ghost"
                                    size="sm"
                                    disabled={row.unexpired_quantity <= 0}
                                    onClick={() => {
                                      setDispenseMedId(row.medicine_id);
                                      setDispenseOpen(true);
                                    }}
                                    title="Dispense via FEFO"
                                  >
                                    <Syringe className="h-3.5 w-3.5" />
                                    FEFO
                                  </Button>
                                </div>
                              </TableCell>
                            )}
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  )}
                </CardContent>
              </Card>
            </div>
          ) : null}
        </TabsContent>

        {/* Tab 2: Medicine Availability Across All 6 Departments */}
        <TabsContent value="matrix">
          <Card>
            <CardHeader className="pb-4">
              <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
                <div>
                  <CardTitle>Medicine Availability Across All 6 Departments</CardTitle>
                  <CardDescription>
                    Hospital Total is calculated strictly as the sum of all 6 department
                    inventories — zero duplicated stock
                  </CardDescription>
                </div>
                <div className="relative w-60">
                  <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-muted-foreground" />
                  <Input
                    value={matrixSearch}
                    onChange={(e) => setMatrixSearch(e.target.value)}
                    placeholder="Filter medicines..."
                    className="h-8 pl-8"
                  />
                </div>
              </div>
            </CardHeader>
            <CardContent className="px-0 pb-2">
              {filteredMatrixRows.length === 0 ? (
                <EmptyState
                  title="No medicines match filter"
                  description="Clear your search to inspect availability across all departments."
                  actionLabel={matrixSearch ? "Clear search" : undefined}
                  onAction={matrixSearch ? () => setMatrixSearch("") : undefined}
                />
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Medicine &amp; Strength</TableHead>
                      {(matrix?.departments ?? []).map((d) => (
                        <TableHead key={d.id} className="text-right">
                          {d.name}
                        </TableHead>
                      ))}
                      <TableHead className="text-right">Hospital Total</TableHead>
                      <TableHead className="text-right">Safety Sum</TableHead>
                      <TableHead className="text-right">Days Left</TableHead>
                      <TableHead>Status</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {filteredMatrixRows.map((row) => (
                      <TableRow key={row.medicine_id}>
                        <TableCell>
                          <p className="font-medium text-foreground">{row.medicine_name}</p>
                          <p className="text-[11px] text-muted-foreground">
                            <span className="font-mono">{row.strength}</span> &middot;{" "}
                            {row.dosage_form}
                          </p>
                        </TableCell>
                        {(matrix?.departments ?? []).map((d) => {
                          const qty = row.department_quantities[d.code] ?? 0;
                          const safe = row.department_safety_stocks[d.code] ?? 0;
                          return (
                            <TableCell
                              key={d.id}
                              className="text-right font-mono text-xs tabular-nums"
                            >
                              {qty > 0 ? (
                                <span
                                  className={
                                    safe > 0 && qty < safe
                                      ? "font-semibold text-amber-700 dark:text-amber-300"
                                      : "text-foreground"
                                  }
                                >
                                  {formatNumber(qty)}
                                </span>
                              ) : (
                                <span className="text-muted-foreground/40">—</span>
                              )}
                            </TableCell>
                          );
                        })}
                        <TableCell className="text-right font-mono font-semibold text-primary tabular-nums">
                          {formatNumber(row.hospital_total_quantity)}
                        </TableCell>
                        <TableCell className="text-right font-mono text-xs text-muted-foreground tabular-nums">
                          {formatNumber(row.hospital_min_safety_stock)}
                        </TableCell>
                        <TableCell className="text-right font-mono text-xs tabular-nums">
                          {row.predicted_days_remaining !== null
                            ? `${row.predicted_days_remaining.toFixed(1)}d`
                            : "—"}
                        </TableCell>
                        <TableCell>
                          <StockStatusBadge status={row.status} />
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

      {/* Edit Department Safety Stock Modal */}
      <ModalShell
        open={Boolean(editingSafetyRow)}
        onClose={() => setEditingSafetyRow(null)}
        title={`Safety Stock — ${editingSafetyRow?.medicine_name ?? ""}`}
        description={`Configure ${deptDetail?.department.name ?? "department"} safety stock & par thresholds. Hospital totals recalculate automatically.`}
      >
        <form onSubmit={handleSaveSafetyStock} className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-muted-foreground">
                Minimum Safety Stock
              </label>
              <Input
                type="number"
                min={0}
                step={1}
                value={safetyInput}
                onChange={(e) => setSafetyInput(e.target.value)}
                required
              />
            </div>
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-muted-foreground">
                Target Par Level
              </label>
              <Input
                type="number"
                min={0}
                step={1}
                value={parInput}
                onChange={(e) => setParInput(e.target.value)}
                required
              />
            </div>
          </div>
          <div className="flex items-center justify-end gap-2 border-t border-border pt-4">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setEditingSafetyRow(null)}
            >
              Cancel
            </Button>
            <Button type="submit" size="sm" disabled={savingSafety}>
              {savingSafety ? "Saving..." : "Save Policy"}
            </Button>
          </div>
        </form>
      </ModalShell>

      {/* Add Batch & FEFO Dispense Modals scoped to selected department */}
      <BatchFormModal
        open={addBatchOpen}
        token={session.access_token}
        mode="create"
        departments={hospital.departments}
        medicines={medicines}
        suppliers={suppliers}
        defaultDepartmentId={selectedDeptId ?? undefined}
        onClose={() => setAddBatchOpen(false)}
        onSaved={() => {
          setNotice("Department batch persisted and availability matrix updated.");
          void refreshAll();
        }}
      />

      <FefoDispenseModal
        open={dispenseOpen}
        token={session.access_token}
        departments={hospital.departments}
        medicines={medicines}
        defaultDepartmentId={selectedDeptId ?? undefined}
        defaultMedicineId={dispenseMedId}
        onClose={() => setDispenseOpen(false)}
        onDispensed={() => {
          setNotice("FEFO dispense recorded in department inventory and consumption history.");
          void refreshAll();
        }}
      />
    </div>
  );
}
