import { useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, Download, Upload } from "lucide-react";

import { ModalShell } from "@/components/shared/ModalShell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { api } from "@/lib/api";
import { formatShortDate } from "@/lib/utils";
import type {
  CsvImportResponse,
  DepartmentSummary,
  FefoBatchSummary,
  FefoDispenseResponse,
  MedicineCatalogItem,
  SupplierRead,
} from "@/types/api";

interface BatchFormModalProps {
  open: boolean;
  token: string;
  mode: "create" | "edit";
  departments: DepartmentSummary[];
  medicines: MedicineCatalogItem[];
  suppliers: SupplierRead[];
  initialBatch?: (FefoBatchSummary & { medicine_id: number; medicine_name: string; min_safety_stock?: number }) | null;
  defaultDepartmentId?: number;
  defaultMedicineId?: number;
  onClose: () => void;
  onSaved: () => void;
}

export function BatchFormModal({
  open,
  token,
  mode,
  departments,
  medicines,
  suppliers,
  initialBatch,
  defaultDepartmentId,
  defaultMedicineId,
  onClose,
  onSaved,
}: BatchFormModalProps) {
  const todayIso = new Date().toISOString().slice(0, 10);
  const nextYearIso = new Date(Date.now() + 240 * 86400 * 1000).toISOString().slice(0, 10);

  const [departmentId, setDepartmentId] = useState("");
  const [medicineId, setMedicineId] = useState("");
  const [supplierId, setSupplierId] = useState("");
  const [batchNumber, setBatchNumber] = useState("");
  const [quantity, setQuantity] = useState("50");
  const [unitCost, setUnitCost] = useState("15.00");
  const [mfgDate, setMfgDate] = useState(todayIso);
  const [expDate, setExpDate] = useState(nextYearIso);
  const [safetyStock, setSafetyStock] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    if (mode === "edit" && initialBatch) {
      setDepartmentId(String(initialBatch.department_id));
      setMedicineId(String(initialBatch.medicine_id));
      setSupplierId(String(initialBatch.supplier_id));
      setBatchNumber(initialBatch.batch_number);
      setQuantity(String(initialBatch.quantity_on_hand));
      setUnitCost(String(initialBatch.unit_cost_usd));
      setMfgDate(initialBatch.manufactured_date);
      setExpDate(initialBatch.expiry_date);
      setSafetyStock(
        initialBatch.min_safety_stock !== undefined ? String(initialBatch.min_safety_stock) : ""
      );
    } else {
      const firstDept = defaultDepartmentId ?? departments[0]?.id ?? "";
      const firstMed =
        medicines.find((m) => m.id === defaultMedicineId) ?? medicines[0];
      const firstSup = suppliers[0]?.id ?? "";
      setDepartmentId(String(firstDept));
      setMedicineId(firstMed ? String(firstMed.id) : "");
      setSupplierId(String(firstSup));
      setBatchNumber(`VM-NEW-${Math.floor(10000 + Math.random() * 89999)}`);
      setQuantity("40");
      setUnitCost(firstMed ? firstMed.unit_cost_usd.toFixed(2) : "15.00");
      setMfgDate(todayIso);
      setExpDate(nextYearIso);
      setSafetyStock("");
    }
  }, [open, mode, initialBatch, defaultDepartmentId, defaultMedicineId, departments, medicines, suppliers, todayIso, nextYearIso]);

  const handleMedicineChange = (val: string) => {
    setMedicineId(val);
    const med = medicines.find((m) => String(m.id) === val);
    if (med && mode === "create") {
      setUnitCost(med.unit_cost_usd.toFixed(2));
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    const qtyNum = Number(quantity);
    const costNum = Number(unitCost);
    const safetyNum = safetyStock.trim() === "" ? null : Number(safetyStock);

    if (!Number.isInteger(qtyNum) || qtyNum < 0) {
      setError("Quantity must be a non-negative integer (negative inventory is prohibited).");
      return;
    }
    if (Number.isNaN(costNum) || costNum <= 0) {
      setError("Unit cost must be greater than 0.");
      return;
    }
    if (safetyNum !== null && (!Number.isInteger(safetyNum) || safetyNum < 0)) {
      setError("Minimum safety stock must be a non-negative integer.");
      return;
    }
    if (expDate <= mfgDate) {
      setError("Expiry date must be after manufactured date.");
      return;
    }

    setSubmitting(true);
    try {
      if (mode === "create") {
        await api.createInventoryBatch(token, {
          department_id: Number(departmentId),
          medicine_id: Number(medicineId),
          supplier_id: Number(supplierId),
          batch_number: batchNumber.trim(),
          quantity_on_hand: qtyNum,
          unit_cost_usd: costNum,
          manufactured_date: mfgDate,
          expiry_date: expDate,
          min_safety_stock: safetyNum,
        });
      } else if (initialBatch) {
        await api.updateInventoryBatch(token, initialBatch.id, {
          department_id: Number(departmentId),
          supplier_id: Number(supplierId),
          batch_number: batchNumber.trim(),
          quantity_on_hand: qtyNum,
          unit_cost_usd: costNum,
          manufactured_date: mfgDate,
          expiry_date: expDate,
          min_safety_stock: safetyNum,
        });
      }
      onSaved();
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save inventory batch.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      title={mode === "create" ? "Add Inventory Batch" : `Edit Batch ${initialBatch?.batch_number ?? ""}`}
      description={
        mode === "create"
          ? "Record a new department batch. Hospital totals recalculate automatically without duplication."
          : "Update batch stock quantity, expiry date, department assignment, or safety stock."
      }
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {error && (
          <div className="flex items-start gap-2 rounded-md border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700 dark:border-rose-900 dark:bg-rose-950/60 dark:text-rose-300">
            <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1">
            <label className="text-[11px] font-medium text-muted-foreground">Department</label>
            <Select value={departmentId} onValueChange={setDepartmentId}>
              <SelectTrigger aria-label="Batch department">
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
            <label className="text-[11px] font-medium text-muted-foreground">Medicine</label>
            <Select
              value={medicineId}
              onValueChange={handleMedicineChange}
              disabled={mode === "edit"}
            >
              <SelectTrigger aria-label="Batch medicine">
                <SelectValue placeholder="Select medicine" />
              </SelectTrigger>
              <SelectContent>
                {medicines.map((m) => (
                  <SelectItem key={m.id} value={String(m.id)}>
                    {m.name} ({m.strength})
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1">
            <label className="text-[11px] font-medium text-muted-foreground">
              Unique Batch Number
            </label>
            <Input
              value={batchNumber}
              onChange={(e) => setBatchNumber(e.target.value)}
              required
              placeholder="e.g. VM-01-ICU-4821"
            />
          </div>

          <div className="space-y-1">
            <label className="text-[11px] font-medium text-muted-foreground">Supplier</label>
            <Select value={supplierId} onValueChange={setSupplierId}>
              <SelectTrigger aria-label="Batch supplier">
                <SelectValue placeholder="Select supplier" />
              </SelectTrigger>
              <SelectContent>
                {suppliers.map((s) => (
                  <SelectItem key={s.id} value={String(s.id)}>
                    {s.name} ({s.code})
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </div>

        <div className="grid gap-3 sm:grid-cols-3">
          <div className="space-y-1">
            <label className="text-[11px] font-medium text-muted-foreground">
              Quantity on Hand
            </label>
            <Input
              type="number"
              min={0}
              step={1}
              value={quantity}
              onChange={(e) => setQuantity(e.target.value)}
              required
            />
          </div>

          <div className="space-y-1">
            <label className="text-[11px] font-medium text-muted-foreground">
              Unit Cost (USD)
            </label>
            <Input
              type="number"
              min={0.01}
              step={0.01}
              value={unitCost}
              onChange={(e) => setUnitCost(e.target.value)}
              required
            />
          </div>

          <div className="space-y-1">
            <label className="text-[11px] font-medium text-muted-foreground">
              Dept Safety Stock (opt)
            </label>
            <Input
              type="number"
              min={0}
              step={1}
              value={safetyStock}
              onChange={(e) => setSafetyStock(e.target.value)}
              placeholder="Keep policy"
            />
          </div>
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1">
            <label className="text-[11px] font-medium text-muted-foreground">
              Manufactured Date
            </label>
            <Input
              type="date"
              value={mfgDate}
              onChange={(e) => setMfgDate(e.target.value)}
              required
            />
          </div>

          <div className="space-y-1">
            <label className="text-[11px] font-medium text-muted-foreground">Expiry Date</label>
            <Input
              type="date"
              value={expDate}
              onChange={(e) => setExpDate(e.target.value)}
              required
            />
          </div>
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-border pt-4">
          <Button type="button" variant="outline" size="sm" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" size="sm" disabled={submitting}>
            {submitting ? "Saving..." : mode === "create" ? "Add Batch" : "Save Changes"}
          </Button>
        </div>
      </form>
    </ModalShell>
  );
}

interface FefoDispenseModalProps {
  open: boolean;
  token: string;
  departments: DepartmentSummary[];
  medicines: MedicineCatalogItem[];
  defaultDepartmentId?: number;
  defaultMedicineId?: number;
  onClose: () => void;
  onDispensed: () => void;
}

export function FefoDispenseModal({
  open,
  token,
  departments,
  medicines,
  defaultDepartmentId,
  defaultMedicineId,
  onClose,
  onDispensed,
}: FefoDispenseModalProps) {
  const [departmentId, setDepartmentId] = useState("");
  const [medicineId, setMedicineId] = useState("");
  const [units, setUnits] = useState("5");
  const [notes, setNotes] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<FefoDispenseResponse | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    setResult(null);
    setDepartmentId(String(defaultDepartmentId ?? departments[0]?.id ?? ""));
    setMedicineId(String(defaultMedicineId ?? medicines[0]?.id ?? ""));
    setUnits("5");
    setNotes("");
  }, [open, defaultDepartmentId, defaultMedicineId, departments, medicines]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setResult(null);

    const qty = Number(units);
    if (!Number.isInteger(qty) || qty <= 0) {
      setError("Units to dispense must be a positive integer.");
      return;
    }

    setSubmitting(true);
    try {
      const res = await api.dispenseFefo(token, {
        department_id: Number(departmentId),
        medicine_id: Number(medicineId),
        units: qty,
        notes: notes.trim() || undefined,
      });
      setResult(res);
      onDispensed();
    } catch (err) {
      setError(err instanceof Error ? err.message : "FEFO dispense failed.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      title="FEFO Dispense (First Expiry, First Out)"
      description="Automatically deducts from earliest-expiring non-expired department batches and records consumption."
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {error && (
          <div className="flex items-start gap-2 rounded-md border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700 dark:border-rose-900 dark:bg-rose-950/60 dark:text-rose-300">
            <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {result && (
          <div className="space-y-2 rounded-md border border-emerald-200 bg-emerald-50/70 p-3 text-xs dark:border-emerald-900 dark:bg-emerald-950/50">
            <div className="flex items-center gap-1.5 font-semibold text-emerald-800 dark:text-emerald-300">
              <CheckCircle2 className="h-4 w-4" />
              Dispensed {result.units_dispensed} units of {result.medicine_name} ({result.department_code})
            </div>
            <ul className="space-y-1 font-mono text-[11px] text-foreground">
              {result.deductions.map((line) => (
                <li key={line.batch_id} className="flex items-center justify-between">
                  <span>
                    {line.batch_number} (exp {formatShortDate(line.expiry_date)})
                  </span>
                  <span>
                    -{line.units_deducted} &rarr; {line.remaining_quantity} left
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}

        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1">
            <label className="text-[11px] font-medium text-muted-foreground">Department</label>
            <Select value={departmentId} onValueChange={setDepartmentId}>
              <SelectTrigger aria-label="Batch department">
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
            <label className="text-[11px] font-medium text-muted-foreground">Medicine</label>
            <Select value={medicineId} onValueChange={setMedicineId}>
              <SelectTrigger aria-label="Dispense medicine">
                <SelectValue placeholder="Select medicine" />
              </SelectTrigger>
              <SelectContent>
                {medicines.map((m) => (
                  <SelectItem key={m.id} value={String(m.id)}>
                    {m.name} ({m.strength})
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1">
            <label className="text-[11px] font-medium text-muted-foreground">Units to Dispense</label>
            <Input
              type="number"
              min={1}
              step={1}
              value={units}
              onChange={(e) => setUnits(e.target.value)}
              required
            />
          </div>

          <div className="space-y-1">
            <label className="text-[11px] font-medium text-muted-foreground">Clinical Note (opt)</label>
            <Input
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="e.g. Shift replenishment"
            />
          </div>
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-border pt-4">
          <Button type="button" variant="outline" size="sm" onClick={onClose}>
            Close
          </Button>
          <Button type="submit" size="sm" disabled={submitting}>
            {submitting ? "Dispensing..." : "Dispense via FEFO"}
          </Button>
        </div>
      </form>
    </ModalShell>
  );
}

interface CsvImportModalProps {
  open: boolean;
  token: string;
  onClose: () => void;
  onImported: () => void;
}

const SAMPLE_CSV_TEMPLATE = [
  "batch_number,department_code,ndc_code,quantity_on_hand,min_safety_stock,unit_cost_usd,manufactured_date,expiry_date,supplier_code",
  "VM-IMP-2026-001,PHARM,0409-3375-04,35,40,18.50,2026-10-01,2027-10-01,SUP-01",
  "VM-IMP-2026-002,CARD,0409-4902-34,24,30,15.90,2026-10-15,2027-09-15,SUP-01",
].join("\n");

export function CsvImportModal({ open, token, onClose, onImported }: CsvImportModalProps) {
  const [csvText, setCsvText] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<CsvImportResponse | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    setResult(null);
  }, [open]);

  const handleFilePick = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const text = await file.text();
    setCsvText(text);
    setError(null);
    setResult(null);
  };

  const downloadTemplate = () => {
    const blob = new Blob([SAMPLE_CSV_TEMPLATE], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "vitalmesh-import-template.csv";
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setResult(null);
    if (!csvText.trim()) {
      setError("Select a CSV file or paste CSV rows first.");
      return;
    }

    setSubmitting(true);
    try {
      const res = await api.importInventoryCsv(token, csvText);
      setResult(res);
      if (res.created_count > 0) {
        onImported();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "CSV import failed.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      maxWidthClass="max-w-xl"
      title="Import Inventory CSV"
      description="Upload or paste department batches. Negative quantities and duplicate batch numbers are rejected automatically."
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-input bg-card px-3 py-1.5 text-xs font-medium text-foreground hover:bg-muted">
            <Upload className="h-3.5 w-3.5" />
            Choose CSV File
            <input
              type="file"
              accept=".csv,text/csv"
              onChange={(e) => void handleFilePick(e)}
              className="hidden"
            />
          </label>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => setCsvText(SAMPLE_CSV_TEMPLATE)}
            >
              Load Sample Rows
            </Button>
            <Button type="button" variant="outline" size="sm" onClick={downloadTemplate}>
              <Download className="h-3.5 w-3.5" />
              Template CSV
            </Button>
          </div>
        </div>

        <textarea
          value={csvText}
          onChange={(e) => setCsvText(e.target.value)}
          rows={7}
          placeholder="batch_number,department_code,ndc_code,quantity_on_hand,min_safety_stock,unit_cost_usd,manufactured_date,expiry_date,supplier_code"
          className="w-full rounded-md border border-input bg-background p-2.5 font-mono text-[11px] text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-ring"
        />

        {error && (
          <div className="flex items-start gap-2 rounded-md border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700 dark:border-rose-900 dark:bg-rose-950/60 dark:text-rose-300">
            <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {result && (
          <div className="space-y-2 rounded-md border border-border bg-muted/40 p-3 text-xs">
            <div className="flex items-center gap-2">
              <Badge variant="success">{result.created_count} imported</Badge>
              <Badge variant={result.skipped_count > 0 ? "warning" : "outline"}>
                {result.skipped_count} skipped
              </Badge>
            </div>
            {result.errors.length > 0 && (
              <ul className="max-h-32 space-y-1 overflow-y-auto text-[11px] text-rose-700 dark:text-rose-300">
                {result.errors.map((err, idx) => (
                  <li key={idx}>
                    Row {err.row_number}
                    {err.batch_number ? ` (${err.batch_number})` : ""}: {err.error}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}

        <div className="flex items-center justify-end gap-2 border-t border-border pt-4">
          <Button type="button" variant="outline" size="sm" onClick={onClose}>
            Close
          </Button>
          <Button type="submit" size="sm" disabled={submitting}>
            {submitting ? "Importing..." : "Run Validated Import"}
          </Button>
        </div>
      </form>
    </ModalShell>
  );
}
