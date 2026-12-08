import { Fragment, useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowDownUp,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Download,
  Package,
  Pencil,
  Plus,
  RotateCcw,
  Search,
  Syringe,
  Trash2,
  TrendingDown,
  Upload,
} from "lucide-react";
import { useSearchParams } from "react-router-dom";

import {
  BatchFormModal,
  CsvImportModal,
  FefoDispenseModal,
} from "@/components/inventory/InventoryModals";
import { StatCard } from "@/components/shared/StatCard";
import { EmptyState, ErrorBanner, PageLoadingSkeleton } from "@/components/shared/StateViews";
import {
  BatchStatusBadge,
  StockStatusBadge,
} from "@/components/shared/StatusBadges";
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
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import { api } from "@/lib/api";
import { formatCurrency, formatNumber, formatShortDate } from "@/lib/utils";
import type {
  DepartmentSummary,
  FefoBatchSummary,
  HospitalInventorySummaryResponse,
  InventoryBatch,
  MedicineCatalogItem,
  SupplierRead,
} from "@/types/api";

export function InventoryPage() {
  const { session, hasPermission } = useAuth();
  const canWrite = hasPermission("inventory:write");
  const [searchParams, setSearchParams] = useSearchParams();

  const [summary, setSummary] = useState<HospitalInventorySummaryResponse | null>(null);
  const [allBatches, setAllBatches] = useState<InventoryBatch[]>([]);
  const [departments, setDepartments] = useState<DepartmentSummary[]>([]);
  const [medicines, setMedicines] = useState<MedicineCatalogItem[]>([]);
  const [suppliers, setSuppliers] = useState<SupplierRead[]>([]);

  const [search, setSearch] = useState(() => searchParams.get("q") ?? "");
  const debouncedSearch = useDebouncedValue(search, 250);
  const [category, setCategory] = useState("ALL");
  const [statusFilter, setStatusFilter] = useState("ALL");
  const [departmentId, setDepartmentId] = useState("ALL");
  const [sortBy, setSortBy] = useState("medicine_name");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("asc");
  const [expandedMedIds, setExpandedMedIds] = useState<Set<number>>(new Set());

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionMessage, setActionMessage] = useState<string | null>(null);

  // Modals
  const [batchModalOpen, setBatchModalOpen] = useState(false);
  const [batchModalMode, setBatchModalMode] = useState<"create" | "edit">("create");
  const [editingBatch, setEditingBatch] = useState<
    (FefoBatchSummary & { medicine_id: number; medicine_name: string; min_safety_stock?: number }) | null
  >(null);
  const [defaultMedId, setDefaultMedId] = useState<number | undefined>(undefined);
  const [dispenseOpen, setDispenseOpen] = useState(false);
  const [csvOpen, setCsvOpen] = useState(false);

  useEffect(() => {
    const q = searchParams.get("q");
    if (q !== null) setSearch(q);
  }, [searchParams]);

  useEffect(() => {
    setDepartmentId("ALL");
    setExpandedMedIds(new Set());
  }, [session?.active_hospital.id]);

  // Load static reference data once per hospital/session
  useEffect(() => {
    if (!session) return;
    let cancelled = false;
    Promise.all([
      api.getActiveHospitalDetail(session.access_token),
      api.getMedicines(session.access_token),
      api.getSuppliers(session.access_token),
    ])
      .then(([hospRes, medRes, supRes]) => {
        if (cancelled) return;
        setDepartments(hospRes.departments);
        setMedicines(medRes);
        setSuppliers(supRes);
      })
      .catch(() => {
        // Non-blocking; loadData handles primary error banner
      });
    return () => {
      cancelled = true;
    };
  }, [session]);

  const loadData = useCallback(async () => {
    if (!session) return;
    setLoading(true);
    setError(null);
    try {
      const deptNum = departmentId === "ALL" ? undefined : Number(departmentId);
      const [sumRes, batchRes] = await Promise.all([
        api.getHospitalInventorySummary(session.access_token, {
          search: debouncedSearch.trim() || undefined,
          category: category === "ALL" ? undefined : category,
          status: statusFilter === "ALL" ? undefined : statusFilter,
          departmentId: deptNum,
          sortBy,
          sortDir,
        }),
        api.getInventoryBatches(session.access_token, {
          departmentId: deptNum,
          search: debouncedSearch.trim() || undefined,
        }),
      ]);
      setSummary(sumRes);
      setAllBatches(batchRes);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load hospital inventory.");
    } finally {
      setLoading(false);
    }
  }, [session, debouncedSearch, category, statusFilter, departmentId, sortBy, sortDir]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const toggleExpand = (medId: number) => {
    setExpandedMedIds((prev) => {
      const next = new Set(prev);
      if (next.has(medId)) next.delete(medId);
      else next.add(medId);
      return next;
    });
  };

  const handleOpenAdd = (medicineId?: number) => {
    setBatchModalMode("create");
    setEditingBatch(null);
    setDefaultMedId(medicineId);
    setBatchModalOpen(true);
  };

  const handleOpenEdit = (
    batch: FefoBatchSummary,
    medicineId: number,
    medicineName: string,
    minSafetyStock?: number
  ) => {
    setBatchModalMode("edit");
    setEditingBatch({
      ...batch,
      medicine_id: medicineId,
      medicine_name: medicineName,
      min_safety_stock: minSafetyStock,
    });
    setBatchModalOpen(true);
  };

  const handleDeleteBatch = async (batchId: number, batchNumber: string) => {
    if (!session) return;
    if (!window.confirm(`Delete batch ${batchNumber}? This persists immediately in SQLite.`)) {
      return;
    }
    try {
      await api.deleteInventoryBatch(session.access_token, batchId);
      setActionMessage(`Deleted batch ${batchNumber}.`);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete batch.");
    }
  };

  const handleExportCsv = async () => {
    if (!session) return;
    try {
      const csvBody = await api.exportInventoryCsv(session.access_token);
      const blob = new Blob([csvBody], { type: "text/csv;charset=utf-8;" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `vitalmesh-${session.active_hospital.code.toLowerCase()}-inventory.csv`;
      a.click();
      URL.revokeObjectURL(url);
      setActionMessage(`Exported ${session.active_hospital.code} FEFO inventory CSV.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "CSV export failed.");
    }
  };

  const hasFilters =
    search.trim() !== "" ||
    category !== "ALL" ||
    statusFilter !== "ALL" ||
    departmentId !== "ALL";

  const resetFilters = () => {
    setSearch("");
    setCategory("ALL");
    setStatusFilter("ALL");
    setDepartmentId("ALL");
    if (searchParams.has("q")) setSearchParams({});
  };

  if (loading && !summary) return <PageLoadingSkeleton />;
  if (error && !summary) return <ErrorBanner message={error} onRetry={() => void loadData()} />;
  if (!summary || !session) return null;

  return (
    <div className="space-y-5">
      {/* Header & Functional Actions */}
      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-xl font-semibold tracking-tight text-foreground">My Inventory</h1>
            <Badge variant="teal">{summary.hospital_code}</Badge>
          </div>
          <p className="mt-0.5 text-sm text-muted-foreground">
            Medicine stock across all 6 departments at{" "}
            <span className="font-medium text-foreground">{summary.hospital_name}</span>, ordered
            by earliest expiry first.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button variant="outline" size="sm" onClick={() => void handleExportCsv()}>
            <Download className="h-3.5 w-3.5" />
            Export CSV
          </Button>
          {canWrite && (
            <>
              <Button variant="outline" size="sm" onClick={() => setCsvOpen(true)}>
                <Upload className="h-3.5 w-3.5" />
                Import CSV
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  setDefaultMedId(undefined);
                  setDispenseOpen(true);
                }}
              >
                <Syringe className="h-3.5 w-3.5" />
                FEFO Dispense
              </Button>
              <Button size="sm" onClick={() => handleOpenAdd()}>
                <Plus className="h-3.5 w-3.5" />
                Add Inventory
              </Button>
            </>
          )}
        </div>
      </div>

      {error && <ErrorBanner message={error} onRetry={() => void loadData()} />}

      {actionMessage && (
        <div className="flex items-center justify-between rounded-md border border-emerald-200 bg-emerald-50/70 px-3.5 py-2 text-xs text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950/50 dark:text-emerald-300">
          <span>{actionMessage}</span>
          <button
            type="button"
            onClick={() => setActionMessage(null)}
            className="text-[11px] font-medium underline"
          >
            Dismiss
          </button>
        </div>
      )}

      {!canWrite && (
        <div className="rounded-md border border-border bg-muted/50 px-3.5 py-2 text-xs text-muted-foreground">
          Read-only access for role <strong className="text-foreground">{session.user.role}</strong>.
          Switch to a Hospital Admin or Pharmacy Director to add, edit, dispense, or import CSV
          inventory.
        </div>
      )}

      {/* Status Summary KPIs */}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Total Hospital Quantity"
          value={formatNumber(summary.total_units)}
          sublabel={`${formatCurrency(summary.total_value_usd)} · ${summary.total_batches} FEFO batches`}
          icon={Package}
          tone="teal"
        />
        <StatCard
          label="Surplus & Healthy"
          value={(summary.status_counts.SURPLUS ?? 0) + (summary.status_counts.HEALTHY ?? 0)}
          sublabel={`${summary.status_counts.SURPLUS ?? 0} surplus · ${summary.status_counts.HEALTHY ?? 0} healthy`}
          icon={CheckCircle2}
          tone="default"
        />
        <StatCard
          label="At-Risk Medicines"
          value={summary.status_counts.AT_RISK ?? 0}
          sublabel="Near safety stock or expiry threshold"
          icon={AlertTriangle}
          tone="warning"
        />
        <StatCard
          label="Shortage Medicines"
          value={summary.status_counts.SHORTAGE ?? 0}
          sublabel="Below 60% safety stock or <6d cover"
          icon={TrendingDown}
          tone={(summary.status_counts.SHORTAGE ?? 0) > 0 ? "critical" : "default"}
        />
      </div>

      {/* Filters & Sorting Bar */}
      <Card>
        <CardContent className="p-4">
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative min-w-[210px] flex-1">
              <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-muted-foreground" />
              <Input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search medicine, category, strength, batch..."
                className="h-8 pl-8"
              />
            </div>

            <Select value={departmentId} onValueChange={setDepartmentId}>
              <SelectTrigger className="w-[165px]" aria-label="Filter by department">
                <SelectValue placeholder="All departments" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="ALL">All 6 Departments</SelectItem>
                {departments.map((d) => (
                  <SelectItem key={d.id} value={String(d.id)}>
                    {d.name} ({d.code})
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>

            <Select value={category} onValueChange={setCategory}>
              <SelectTrigger className="w-[165px]" aria-label="Filter by medicine category">
                <SelectValue placeholder="All categories" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="ALL">All Categories</SelectItem>
                {summary.categories.map((cat) => (
                  <SelectItem key={cat} value={cat}>
                    {cat}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>

            <Select value={statusFilter} onValueChange={setStatusFilter}>
              <SelectTrigger className="w-[135px]" aria-label="Filter by stock status">
                <SelectValue placeholder="All statuses" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="ALL">All Statuses</SelectItem>
                <SelectItem value="SHORTAGE">Shortage</SelectItem>
                <SelectItem value="AT_RISK">At-Risk</SelectItem>
                <SelectItem value="HEALTHY">Healthy</SelectItem>
                <SelectItem value="SURPLUS">Surplus</SelectItem>
              </SelectContent>
            </Select>

            <Select value={sortBy} onValueChange={setSortBy}>
              <SelectTrigger className="w-[165px]" aria-label="Sort inventory by">
                <SelectValue placeholder="Sort by" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="medicine_name">Sort: Medicine Name</SelectItem>
                <SelectItem value="total_quantity">Sort: Total Quantity</SelectItem>
                <SelectItem value="expiry_date">Sort: Expiry (FEFO)</SelectItem>
                <SelectItem value="avg_daily_consumption">Sort: Avg Daily Use</SelectItem>
                <SelectItem value="predicted_days_remaining">Sort: Days Remaining</SelectItem>
                <SelectItem value="min_safety_stock">Sort: Safety Stock</SelectItem>
                <SelectItem value="status">Sort: Risk Status</SelectItem>
              </SelectContent>
            </Select>

            <Button
              variant="outline"
              size="sm"
              onClick={() => setSortDir((d) => (d === "asc" ? "desc" : "asc"))}
              title="Toggle sort direction"
            >
              <ArrowDownUp className="h-3.5 w-3.5" />
              {sortDir.toUpperCase()}
            </Button>

            {hasFilters && (
              <Button variant="ghost" size="sm" onClick={resetFilters}>
                <RotateCcw className="h-3.5 w-3.5" />
                Reset
              </Button>
            )}
          </div>
        </CardContent>
      </Card>

      {/* Main Inventory Views */}
      <Tabs defaultValue="medicines">
        <TabsList>
          <TabsTrigger value="medicines">
            Hospital Summary by Medicine ({summary.items.length})
          </TabsTrigger>
          <TabsTrigger value="batches">FEFO Batch Ledger ({allBatches.length})</TabsTrigger>
        </TabsList>

        <TabsContent value="medicines">
          <Card>
            <CardHeader className="pb-3">
              <CardTitle>Medicine Inventory Across Departments</CardTitle>
              <CardDescription>
                Each row sums all department batches without duplication. Click a row to expand
                FEFO batches and per-department balances.
              </CardDescription>
            </CardHeader>
            <CardContent className="px-0 pb-2">
              {summary.items.length === 0 ? (
                <EmptyState
                  title="No medicines match your filters"
                  description="Clear or adjust your search, department, category, or status filters."
                  actionLabel={hasFilters ? "Reset filters" : undefined}
                  onAction={hasFilters ? resetFilters : undefined}
                />
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead className="w-8"></TableHead>
                      <TableHead>Medicine &amp; Category</TableHead>
                      <TableHead>Strength &amp; Form</TableHead>
                      <TableHead className="text-right">Total Qty</TableHead>
                      <TableHead>FEFO Batches</TableHead>
                      <TableHead>Earliest Expiry</TableHead>
                      <TableHead className="text-right">Avg Daily Use</TableHead>
                      <TableHead className="text-right">Days Left</TableHead>
                      <TableHead className="text-right">Min Safety</TableHead>
                      <TableHead>Status</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {summary.items.map((item) => {
                      const isExpanded = expandedMedIds.has(item.medicine_id);
                      return (
                        <Fragment key={item.medicine_id}>
                          <TableRow
                            className="cursor-pointer"
                            onClick={() => toggleExpand(item.medicine_id)}
                          >
                            <TableCell className="pr-0">
                              {isExpanded ? (
                                <ChevronDown className="h-4 w-4 text-muted-foreground" />
                              ) : (
                                <ChevronRight className="h-4 w-4 text-muted-foreground" />
                              )}
                            </TableCell>
                            <TableCell>
                              <p className="font-medium text-foreground">{item.medicine_name}</p>
                              <p className="text-[11px] text-muted-foreground">
                                {item.category} &middot;{" "}
                                <span className="font-mono">{item.ndc_code}</span>
                              </p>
                            </TableCell>
                            <TableCell>
                              <p className="font-mono text-xs text-foreground">{item.strength}</p>
                              <p className="text-[11px] text-muted-foreground">
                                {item.dosage_form}
                              </p>
                            </TableCell>
                            <TableCell className="text-right font-mono tabular-nums">
                              <p className="font-semibold text-foreground">
                                {formatNumber(item.total_quantity)}
                              </p>
                              <p className="text-[10px] text-muted-foreground">
                                {item.departments.length} dept(s)
                                {item.expired_quantity > 0 && ` · ${item.expired_quantity} exp`}
                              </p>
                            </TableCell>
                            <TableCell>
                              <div className="flex flex-wrap gap-1">
                                {item.batch_numbers.slice(0, 2).map((bn) => (
                                  <span
                                    key={bn}
                                    className="rounded border border-border bg-muted/60 px-1.5 py-0.5 font-mono text-[10px] text-foreground"
                                  >
                                    {bn}
                                  </span>
                                ))}
                                {item.batch_numbers.length > 2 && (
                                  <span className="text-[10px] text-muted-foreground">
                                    +{item.batch_numbers.length - 2} more
                                  </span>
                                )}
                              </div>
                            </TableCell>
                            <TableCell className="font-mono text-xs tabular-nums">
                              {item.earliest_expiry_date ? (
                                <>
                                  <p>{formatShortDate(item.earliest_expiry_date)}</p>
                                  <p
                                    className={
                                      (item.earliest_days_until_expiry ?? 999) <= 0
                                        ? "text-[10px] font-semibold text-rose-600 dark:text-rose-400"
                                        : (item.earliest_days_until_expiry ?? 999) <= 30
                                          ? "text-[10px] font-semibold text-amber-700 dark:text-amber-300"
                                          : "text-[10px] text-muted-foreground"
                                    }
                                  >
                                    {(item.earliest_days_until_expiry ?? 0) <= 0
                                      ? "Expired"
                                      : `${item.earliest_days_until_expiry}d left`}
                                  </p>
                                </>
                              ) : (
                                "—"
                              )}
                            </TableCell>
                            <TableCell className="text-right font-mono tabular-nums">
                              {item.avg_daily_consumption.toFixed(1)}/d
                            </TableCell>
                            <TableCell className="text-right font-mono font-semibold tabular-nums">
                              {item.predicted_days_remaining !== null
                                ? `${item.predicted_days_remaining.toFixed(1)}d`
                                : "—"}
                            </TableCell>
                            <TableCell className="text-right font-mono tabular-nums">
                              {formatNumber(item.min_safety_stock)}
                            </TableCell>
                            <TableCell>
                              <StockStatusBadge status={item.status} />
                            </TableCell>
                          </TableRow>

                          {isExpanded && (
                            <TableRow className="bg-muted/25 hover:bg-muted/25">
                              <TableCell colSpan={10} className="px-6 py-4">
                                <div className="space-y-4">
                                  {/* Department breakdown */}
                                  <div>
                                    <div className="mb-2 flex items-center justify-between">
                                      <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                                        Department Breakdown (Sum = {formatNumber(item.total_quantity)}{" "}
                                        units · Safety Stock Sum ={" "}
                                        {formatNumber(item.min_safety_stock)})
                                      </p>
                                      {canWrite && (
                                        <div className="flex items-center gap-2">
                                          <Button
                                            variant="outline"
                                            size="sm"
                                            onClick={(e) => {
                                              e.stopPropagation();
                                              setDefaultMedId(item.medicine_id);
                                              setDispenseOpen(true);
                                            }}
                                          >
                                            <Syringe className="h-3 w-3" />
                                            Dispense FEFO
                                          </Button>
                                          <Button
                                            variant="outline"
                                            size="sm"
                                            onClick={(e) => {
                                              e.stopPropagation();
                                              handleOpenAdd(item.medicine_id);
                                            }}
                                          >
                                            <Plus className="h-3 w-3" />
                                            Add Batch
                                          </Button>
                                        </div>
                                      )}
                                    </div>
                                    <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                                      {item.departments.map((ds) => (
                                        <div
                                          key={ds.department_id}
                                          className="flex items-center justify-between rounded-md border border-border bg-card px-3 py-2 text-xs"
                                        >
                                          <div>
                                            <p className="font-medium text-foreground">
                                              {ds.department_name}
                                            </p>
                                            <p className="font-mono text-[10px] text-muted-foreground">
                                              Safety: {ds.min_safety_stock} &middot;{" "}
                                              {ds.avg_daily_consumption.toFixed(1)}/d
                                            </p>
                                          </div>
                                          <div className="text-right">
                                            <p className="font-mono font-semibold text-foreground tabular-nums">
                                              {formatNumber(ds.total_quantity)}
                                            </p>
                                            <StockStatusBadge status={ds.status} />
                                          </div>
                                        </div>
                                      ))}
                                    </div>
                                  </div>

                                  {/* FEFO Ordered Batches */}
                                  <div>
                                    <p className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                                      FEFO Ordered Batches (First Expiry, First Out)
                                    </p>
                                    <div className="overflow-hidden rounded-md border border-border bg-card">
                                      <Table>
                                        <TableHeader>
                                          <TableRow>
                                            <TableHead>FEFO Rank &amp; Batch</TableHead>
                                            <TableHead>Department</TableHead>
                                            <TableHead>Supplier</TableHead>
                                            <TableHead className="text-right">Qty</TableHead>
                                            <TableHead>Expiry Date</TableHead>
                                            <TableHead>Batch Status</TableHead>
                                            {canWrite && (
                                              <TableHead className="text-right">Actions</TableHead>
                                            )}
                                          </TableRow>
                                        </TableHeader>
                                        <TableBody>
                                          {item.batches.map((b, bIdx) => (
                                            <TableRow key={b.id}>
                                              <TableCell className="font-mono text-xs font-medium">
                                                <span className="mr-2 text-muted-foreground">
                                                  Lot {bIdx + 1}
                                                </span>
                                                {b.batch_number}
                                              </TableCell>
                                              <TableCell>{b.department_name}</TableCell>
                                              <TableCell className="text-muted-foreground">
                                                {b.supplier_name}
                                              </TableCell>
                                              <TableCell className="text-right font-mono font-semibold tabular-nums">
                                                {formatNumber(b.quantity_on_hand)}
                                              </TableCell>
                                              <TableCell className="font-mono text-xs tabular-nums">
                                                {formatShortDate(b.expiry_date)} (
                                                {b.days_until_expiry <= 0
                                                  ? "Expired"
                                                  : `${b.days_until_expiry}d`}
                                                )
                                              </TableCell>
                                              <TableCell>
                                                <BatchStatusBadge status={b.status} />
                                              </TableCell>
                                              {canWrite && (
                                                <TableCell className="text-right">
                                                  <div className="inline-flex items-center gap-1">
                                                    <Button
                                                      variant="ghost"
                                                      size="sm"
                                                      onClick={(e) => {
                                                        e.stopPropagation();
                                                        const deptPolicy = item.departments.find(
                                                          (d) => d.department_id === b.department_id
                                                        );
                                                        handleOpenEdit(
                                                          b,
                                                          item.medicine_id,
                                                          item.medicine_name,
                                                          deptPolicy?.min_safety_stock
                                                        );
                                                      }}
                                                    >
                                                      <Pencil className="h-3.5 w-3.5" />
                                                      Edit
                                                    </Button>
                                                    <Button
                                                      variant="ghost"
                                                      size="sm"
                                                      onClick={(e) => {
                                                        e.stopPropagation();
                                                        void handleDeleteBatch(
                                                          b.id,
                                                          b.batch_number
                                                        );
                                                      }}
                                                    >
                                                      <Trash2 className="h-3.5 w-3.5 text-rose-600" />
                                                    </Button>
                                                  </div>
                                                </TableCell>
                                              )}
                                            </TableRow>
                                          ))}
                                        </TableBody>
                                      </Table>
                                    </div>
                                  </div>
                                </div>
                              </TableCell>
                            </TableRow>
                          )}
                        </Fragment>
                      );
                    })}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="batches">
          <Card>
            <CardHeader className="pb-3">
              <CardTitle>Complete FEFO Batch Ledger ({allBatches.length})</CardTitle>
              <CardDescription>
                Every active batch across all 6 departments sorted by earliest expiry date first
              </CardDescription>
            </CardHeader>
            <CardContent className="px-0 pb-2">
              {allBatches.length === 0 ? (
                <EmptyState
                  title="No batches match your filter"
                  description="Adjust your department or search filters to view batches."
                />
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Batch &amp; Medicine</TableHead>
                      <TableHead>Strength &amp; Form</TableHead>
                      <TableHead>Department</TableHead>
                      <TableHead className="text-right">Quantity</TableHead>
                      <TableHead className="text-right">Value</TableHead>
                      <TableHead>Expiry (FEFO)</TableHead>
                      <TableHead>Status</TableHead>
                      {canWrite && <TableHead className="text-right">Actions</TableHead>}
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {allBatches.map((b) => (
                      <TableRow key={b.id}>
                        <TableCell>
                          <p className="font-medium text-foreground">{b.medicine_name}</p>
                          <p className="font-mono text-[11px] text-muted-foreground">
                            {b.batch_number} &middot; {b.therapeutic_class}
                          </p>
                        </TableCell>
                        <TableCell className="text-xs">
                          <span className="font-mono">{b.strength}</span>
                          <p className="text-[11px] text-muted-foreground">{b.dosage_form}</p>
                        </TableCell>
                        <TableCell>
                          <Badge variant="outline">{b.department_name}</Badge>
                        </TableCell>
                        <TableCell className="text-right font-mono font-semibold tabular-nums">
                          {formatNumber(b.quantity_on_hand)}
                        </TableCell>
                        <TableCell className="text-right font-mono tabular-nums">
                          {formatCurrency(b.total_value_usd)}
                        </TableCell>
                        <TableCell className="font-mono text-xs tabular-nums">
                          <p>{formatShortDate(b.expiry_date)}</p>
                          <p className="text-[10px] text-muted-foreground">
                            {b.days_until_expiry <= 0
                              ? `Expired ${Math.abs(b.days_until_expiry)}d ago`
                              : `${b.days_until_expiry}d left`}
                          </p>
                        </TableCell>
                        <TableCell>
                          <BatchStatusBadge status={b.status} />
                        </TableCell>
                        {canWrite && (
                          <TableCell className="text-right">
                            <div className="inline-flex items-center gap-1">
                              <Button
                                variant="ghost"
                                size="sm"
                                onClick={() =>
                                  handleOpenEdit(
                                    {
                                      id: b.id,
                                      batch_number: b.batch_number,
                                      department_id: b.department_id,
                                      department_code: b.department_code,
                                      department_name: b.department_name,
                                      supplier_id: b.supplier_id,
                                      supplier_name: b.supplier_name,
                                      quantity_on_hand: b.quantity_on_hand,
                                      unit_cost_usd: b.unit_cost_usd,
                                      manufactured_date: b.manufactured_date,
                                      expiry_date: b.expiry_date,
                                      days_until_expiry: b.days_until_expiry,
                                      is_expired: b.days_until_expiry <= 0,
                                      status: b.status,
                                    },
                                    b.medicine_id,
                                    b.medicine_name,
                                    b.reorder_threshold
                                  )
                                }
                              >
                                <Pencil className="h-3.5 w-3.5" />
                                Edit
                              </Button>
                              <Button
                                variant="ghost"
                                size="sm"
                                onClick={() => void handleDeleteBatch(b.id, b.batch_number)}
                              >
                                <Trash2 className="h-3.5 w-3.5 text-rose-600" />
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
        </TabsContent>
      </Tabs>

      {/* Modals */}
      <BatchFormModal
        open={batchModalOpen}
        token={session.access_token}
        mode={batchModalMode}
        departments={departments}
        medicines={medicines}
        suppliers={suppliers}
        initialBatch={editingBatch}
        defaultDepartmentId={departmentId === "ALL" ? undefined : Number(departmentId)}
        defaultMedicineId={defaultMedId}
        onClose={() => setBatchModalOpen(false)}
        onSaved={() => {
          setActionMessage(
            batchModalMode === "create"
              ? "New batch persisted and hospital totals recalculated."
              : "Batch updated and persisted."
          );
          void loadData();
        }}
      />

      <FefoDispenseModal
        open={dispenseOpen}
        token={session.access_token}
        departments={departments}
        medicines={medicines}
        defaultDepartmentId={departmentId === "ALL" ? undefined : Number(departmentId)}
        defaultMedicineId={defaultMedId}
        onClose={() => setDispenseOpen(false)}
        onDispensed={() => {
          setActionMessage("FEFO dispense persisted to batches and daily consumption history.");
          void loadData();
        }}
      />

      <CsvImportModal
        open={csvOpen}
        token={session.access_token}
        onClose={() => setCsvOpen(false)}
        onImported={() => {
          setActionMessage("CSV inventory batches validated and persisted.");
          void loadData();
        }}
      />
    </div>
  );
}
