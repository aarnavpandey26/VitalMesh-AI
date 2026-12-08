import { PackageCheck } from "lucide-react";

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
import { formatCurrency, formatNumber, formatShortDate } from "@/lib/utils";
import type {
  DepartmentBrief,
  ProcurementRecommendationItem,
  PurchaseOrder,
  SupplierOfferComparison,
} from "@/types/api";

interface DraftPurchaseOrderModalProps {
  draftTarget: ProcurementRecommendationItem;
  draftSupplierId: number | null;
  setDraftSupplierId: (id: number) => void;
  draftQty: number;
  setDraftQty: (qty: number) => void;
  draftPriority: "EMERGENCY" | "EXPEDITED" | "STANDARD";
  setDraftPriority: (priority: "EMERGENCY" | "EXPEDITED" | "STANDARD") => void;
  draftNotes: string;
  setDraftNotes: (notes: string) => void;
  draftSubmitting: boolean;
  draftModalError: string | null;
  selectedOffer: SupplierOfferComparison | null;
  urgencyBadgeVariant: (level: string) => "critical" | "warning" | "teal" | "secondary";
  onClose: () => void;
  onSubmit: (autoApprove: boolean) => void;
}

export function DraftPurchaseOrderModal({
  draftTarget,
  draftSupplierId,
  setDraftSupplierId,
  draftQty,
  setDraftQty,
  draftPriority,
  setDraftPriority,
  draftNotes,
  setDraftNotes,
  draftSubmitting,
  draftModalError,
  selectedOffer,
  urgencyBadgeVariant,
  onClose,
  onSubmit,
}: DraftPurchaseOrderModalProps) {
  return (
    <ModalShell
      open={true}
      onClose={onClose}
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
              <SelectTrigger className="h-9 text-xs" aria-label="Purchase order priority">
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
          <Button variant="outline" size="sm" disabled={draftSubmitting} onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant="outline"
            size="sm"
            disabled={draftSubmitting || draftQty <= 0}
            onClick={() => onSubmit(false)}
          >
            {draftSubmitting ? "Saving..." : "Save as Draft PO"}
          </Button>
          <Button
            size="sm"
            disabled={draftSubmitting || draftQty <= 0}
            onClick={() => onSubmit(true)}
            className="bg-teal-600 text-white hover:bg-teal-700"
          >
            {draftSubmitting ? "Submitting..." : "Create & Approve PO"}
          </Button>
        </div>
      </div>
    </ModalShell>
  );
}

interface ReceivePurchaseOrderModalProps {
  receiveTarget: PurchaseOrder;
  departments: DepartmentBrief[];
  receiveDeptId: string;
  setReceiveDeptId: (id: string) => void;
  receiveQty: number;
  setReceiveQty: (qty: number) => void;
  receiveBatchNum: string;
  setReceiveBatchNum: (batchNum: string) => void;
  receiveNotes: string;
  setReceiveNotes: (notes: string) => void;
  receiveSubmitting: boolean;
  receiveModalError: string | null;
  onClose: () => void;
  onConfirm: () => void;
}

export function ReceivePurchaseOrderModal({
  receiveTarget,
  departments,
  receiveDeptId,
  setReceiveDeptId,
  receiveQty,
  setReceiveQty,
  receiveBatchNum,
  setReceiveBatchNum,
  receiveNotes,
  setReceiveNotes,
  receiveSubmitting,
  receiveModalError,
  onClose,
  onConfirm,
}: ReceivePurchaseOrderModalProps) {
  return (
    <ModalShell
      open={true}
      onClose={onClose}
      title={`Confirm Delivery Receipt — ${receiveTarget.po_number}`}
      description="Atomically credits received units as a new FEFO inventory batch and logs an audit entry."
    >
      <div className="space-y-4 text-xs">
        <div className="rounded-md border border-border bg-muted/40 p-3 space-y-1">
          <p className="font-semibold text-foreground">
            {receiveTarget.medicine_name} · {formatNumber(receiveTarget.quantity_ordered)} units ordered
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
              <SelectTrigger className="h-9 text-xs" aria-label="Receiving department">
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
          <Button variant="outline" size="sm" disabled={receiveSubmitting} onClick={onClose}>
            Cancel
          </Button>
          <Button
            size="sm"
            disabled={receiveSubmitting || receiveQty <= 0}
            onClick={onConfirm}
            className="gap-1.5 bg-emerald-600 text-white hover:bg-emerald-700"
          >
            <PackageCheck className="h-3.5 w-3.5" />
            {receiveSubmitting ? "Crediting Inventory..." : "Confirm Receipt & Credit Stock"}
          </Button>
        </div>
      </div>
    </ModalShell>
  );
}
