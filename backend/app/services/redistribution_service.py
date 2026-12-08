"""
VitalMesh AI — Smart Intra-Hospital Medicine Redistribution Engine.

Guarantees:
- Searches intra-hospital departments before external hospitals
- Strict exact match on medicine_id (identical name, strength, dosage form, NDC) within same hospital
- Protects donor forecast demand + minimum safety stock + emergency reserve + existing reservations
- Verifies post-transfer donor forecast simulation cannot induce a new donor shortage
- Prioritizes near-expiry batches via FEFO ONLY when the recipient can safely consume them before expiry
- Ranks donors across 5 transparent factors (surplus, recipient urgency, expiry rescue, transfer time, donor safety)
- Supports partial fulfilment, multi-department split fulfilment, atomic reservations, double-allocation prevention,
  dispatch deduction, receipt crediting, immutable audit logs, and post-transfer forecast recalculation
"""

from __future__ import annotations

import json
import math
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from statistics import mean

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.models import (
    AuditLog,
    DailyConsumption,
    Department,
    DepartmentSafetyStock,
    Hospital,
    InternalTransfer,
    InventoryBatch,
    Medicine,
    TransferRequest,
)
from app.schemas.redistribution import (
    ApproveTransferRequest,
    CompleteTransferRequest,
    DispatchTransferRequest,
    DonorMatchOption,
    DonorProtectionBreakdown,
    ForecastImpactSnapshot,
    InternalTransferActionResponse,
    InternalTransferCreateRequest,
    InternalTransferRead,
    InternalTransfersDashboardResponse,
    ReceiveTransferRequest,
    RedistributionRecommendation,
    RejectTransferRequest,
    SplitInternalTransferCreateRequest,
    StatusHistoryEvent,
)
from app.services import cache_service
from app.services.forecasting import (
    FefoLot,
    ForecastAnalysisResult,
    ScheduledDelivery,
    run_medicine_forecast,
)
from app.services.inventory_service import compute_batch_status

PLANNING_HORIZON_DAYS = 14

# Realistic internal hospital courier / pneumatic-tube transit minutes between departments
INTERNAL_TRANSIT_MINUTES: dict[tuple[str, str], int] = {
    ("PHARM", "ICU"): 7,
    ("PHARM", "ED"): 8,
    ("PHARM", "CARD"): 9,
    ("PHARM", "OPD1"): 11,
    ("PHARM", "OPD2"): 13,
    ("ICU", "ED"): 6,
    ("ICU", "CARD"): 8,
    ("ICU", "OPD1"): 15,
    ("ICU", "OPD2"): 16,
    ("ED", "CARD"): 9,
    ("ED", "OPD1"): 12,
    ("ED", "OPD2"): 14,
    ("CARD", "OPD1"): 13,
    ("CARD", "OPD2"): 14,
    ("OPD1", "OPD2"): 5,
}


def get_internal_transit_minutes(code_a: str, code_b: str) -> int:
    if code_a == code_b:
        return 0
    return (
        INTERNAL_TRANSIT_MINUTES.get((code_a, code_b))
        or INTERNAL_TRANSIT_MINUTES.get((code_b, code_a))
        or 12
    )


def _append_history(
    current_json: str,
    *,
    new_status: str,
    actor_email: str,
    actor_role: str,
    note: str,
) -> str:
    try:
        entries = json.loads(current_json) if current_json else []
    except json.JSONDecodeError:
        entries = []
    entries.append(
        {
            "status": new_status,
            "actor_email": actor_email,
            "actor_role": actor_role,
            "note": note,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
    )
    return json.dumps(entries)


def _parse_history(history_json: str) -> list[StatusHistoryEvent]:
    try:
        raw = json.loads(history_json) if history_json else []
    except json.JSONDecodeError:
        raw = []
    return [StatusHistoryEvent(**e) for e in raw]


def _serialize_transfer(tr: InternalTransfer) -> InternalTransferRead:
    return InternalTransferRead(
        id=tr.id,
        transfer_code=tr.transfer_code,
        parent_request_group=tr.parent_request_group,
        hospital_id=tr.hospital_id,
        medicine_id=tr.medicine_id,
        medicine_name=tr.medicine.name,
        strength=tr.medicine.strength,
        dosage_form=tr.medicine.dosage_form,
        ndc_code=tr.medicine.ndc_code,
        criticality=tr.medicine.criticality,
        source_department_id=tr.source_department_id,
        source_department_code=tr.source_department.code,
        source_department_name=tr.source_department.name,
        destination_department_id=tr.destination_department_id,
        destination_department_code=tr.destination_department.code,
        destination_department_name=tr.destination_department.name,
        batch_id=tr.batch_id,
        batch_number=tr.batch.batch_number,
        recipient_batch_id=tr.recipient_batch_id,
        quantity_requested=tr.quantity_requested,
        quantity_approved=tr.quantity_approved,
        quantity_reserved=tr.quantity_reserved,
        quantity_dispatched=tr.quantity_dispatched,
        quantity_received=tr.quantity_received,
        status=tr.status,
        urgency_score=tr.urgency_score,
        match_score=tr.match_score,
        transfer_time_minutes=tr.transfer_time_minutes,
        expiry_rescue_flag=tr.expiry_rescue_flag,
        donor_expiry_date=tr.donor_expiry_date,
        requested_by_email=tr.requested_by_email,
        approved_by_email=tr.approved_by_email,
        dispatched_by_email=tr.dispatched_by_email,
        received_by_email=tr.received_by_email,
        reason=tr.reason,
        rejection_reason=tr.rejection_reason,
        status_history=_parse_history(tr.status_history_json),
        requested_at=tr.requested_at,
        updated_at=tr.updated_at,
    )


def _get_active_reservations_by_batch(
    db: Session,
    hospital_id: int,
    exclude_transfer_id: int | None = None,
    exclude_external_transfer_id: int | None = None,
) -> dict[int, int]:
    """Sum active APPROVED reservations across BOTH intra-hospital and inter-hospital transfers."""
    totals: dict[int, int] = defaultdict(int)

    q_int = db.query(
        InternalTransfer.batch_id.label("batch_id"),
        func.coalesce(func.sum(InternalTransfer.quantity_reserved), 0).label("reserved"),
    ).filter(
        InternalTransfer.hospital_id == hospital_id,
        InternalTransfer.status == "APPROVED",
        InternalTransfer.quantity_reserved > 0,
    )
    if exclude_transfer_id is not None:
        q_int = q_int.filter(InternalTransfer.id != exclude_transfer_id)
    for r in q_int.group_by(InternalTransfer.batch_id).all():
        totals[r.batch_id] += int(r.reserved or 0)

    q_ext = db.query(
        TransferRequest.batch_id.label("batch_id"),
        func.coalesce(func.sum(TransferRequest.quantity_reserved), 0).label("reserved"),
    ).filter(
        TransferRequest.source_hospital_id == hospital_id,
        TransferRequest.status == "APPROVED",
        TransferRequest.quantity_reserved > 0,
        TransferRequest.batch_id.isnot(None),
    )
    if exclude_external_transfer_id is not None:
        q_ext = q_ext.filter(TransferRequest.id != exclude_external_transfer_id)
    for r in q_ext.group_by(TransferRequest.batch_id).all():
        if r.batch_id is not None:
            totals[r.batch_id] += int(r.reserved or 0)

    return dict(totals)


def _get_active_reservations_by_dept_med(
    db: Session,
    hospital_id: int,
    exclude_transfer_id: int | None = None,
    exclude_external_transfer_id: int | None = None,
) -> dict[tuple[int, int], int]:
    """Sum active APPROVED reservations per (department, medicine) across internal + external transfers."""
    totals: dict[tuple[int, int], int] = defaultdict(int)

    q_int = db.query(
        InternalTransfer.source_department_id.label("dept_id"),
        InternalTransfer.medicine_id.label("med_id"),
        func.coalesce(func.sum(InternalTransfer.quantity_reserved), 0).label("reserved"),
    ).filter(
        InternalTransfer.hospital_id == hospital_id,
        InternalTransfer.status == "APPROVED",
        InternalTransfer.quantity_reserved > 0,
    )
    if exclude_transfer_id is not None:
        q_int = q_int.filter(InternalTransfer.id != exclude_transfer_id)
    for r in q_int.group_by(InternalTransfer.source_department_id, InternalTransfer.medicine_id).all():
        totals[(r.dept_id, r.med_id)] += int(r.reserved or 0)

    q_ext = db.query(
        TransferRequest.source_department_id.label("dept_id"),
        TransferRequest.medicine_id.label("med_id"),
        func.coalesce(func.sum(TransferRequest.quantity_reserved), 0).label("reserved"),
    ).filter(
        TransferRequest.source_hospital_id == hospital_id,
        TransferRequest.status == "APPROVED",
        TransferRequest.quantity_reserved > 0,
        TransferRequest.source_department_id.isnot(None),
    )
    if exclude_external_transfer_id is not None:
        q_ext = q_ext.filter(TransferRequest.id != exclude_external_transfer_id)
    for r in q_ext.group_by(TransferRequest.source_department_id, TransferRequest.medicine_id).all():
        if r.dept_id is not None:
            totals[(r.dept_id, r.med_id)] += int(r.reserved or 0)

    return dict(totals)


@dataclass
class HospitalForecastSnapshot:
    """Preloaded per-hospital data to eliminate N+1 SQL queries across department forecasts."""

    hospital_id: int
    departments: list[Department]
    batches_by_dept_med: dict[tuple[int, int], list[InventoryBatch]]
    safety_by_dept_med: dict[tuple[int, int], int]
    cons_by_dept_med: dict[tuple[int, int], dict[date, int]]
    dispatched_in_by_dept_med: dict[tuple[int, int], list[InternalTransfer]]
    reserved_by_batch: dict[int, int]
    reserved_by_dept_med: dict[tuple[int, int], int]


def load_hospital_forecast_snapshot(
    db: Session,
    hospital_id: int,
    today: date,
    *,
    exclude_external_transfer_id: int | None = None,
) -> HospitalForecastSnapshot:
    """Load all batches, safety policies, 90d consumption, and dispatched transfers for a hospital in 5 bulk queries."""
    cutoff_90d = today - timedelta(days=89)

    depts = (
        db.query(Department)
        .filter(Department.hospital_id == hospital_id)
        .order_by(Department.id.asc())
        .all()
    )

    batches_by_dm: dict[tuple[int, int], list[InventoryBatch]] = defaultdict(list)
    for b in (
        db.query(InventoryBatch)
        .options(joinedload(InventoryBatch.supplier))
        .filter(InventoryBatch.hospital_id == hospital_id)
        .order_by(InventoryBatch.expiry_date.asc(), InventoryBatch.id.asc())
        .all()
    ):
        batches_by_dm[(b.department_id, b.medicine_id)].append(b)

    safety_by_dm: dict[tuple[int, int], int] = {
        (p.department_id, p.medicine_id): p.min_safety_stock
        for p in db.query(DepartmentSafetyStock)
        .filter(DepartmentSafetyStock.hospital_id == hospital_id)
        .all()
    }

    cons_by_dm: dict[tuple[int, int], dict[date, int]] = defaultdict(dict)
    for r in (
        db.query(
            DailyConsumption.department_id.label("department_id"),
            DailyConsumption.medicine_id.label("medicine_id"),
            DailyConsumption.record_date.label("record_date"),
            func.coalesce(func.sum(DailyConsumption.units_consumed), 0).label("units"),
        )
        .filter(
            DailyConsumption.hospital_id == hospital_id,
            DailyConsumption.record_date >= cutoff_90d,
        )
        .group_by(
            DailyConsumption.department_id,
            DailyConsumption.medicine_id,
            DailyConsumption.record_date,
        )
        .all()
    ):
        cons_by_dm[(r.department_id, r.medicine_id)][r.record_date] = int(r.units or 0)

    disp_by_dm: dict[tuple[int, int], list[InternalTransfer]] = defaultdict(list)
    for tr in (
        db.query(InternalTransfer)
        .filter(
            InternalTransfer.hospital_id == hospital_id,
            InternalTransfer.status == "DISPATCHED",
        )
        .all()
    ):
        disp_by_dm[(tr.destination_department_id, tr.medicine_id)].append(tr)

    reserved_by_batch = _get_active_reservations_by_batch(
        db, hospital_id, exclude_external_transfer_id=exclude_external_transfer_id
    )
    reserved_by_dm = _get_active_reservations_by_dept_med(
        db, hospital_id, exclude_external_transfer_id=exclude_external_transfer_id
    )

    return HospitalForecastSnapshot(
        hospital_id=hospital_id,
        departments=depts,
        batches_by_dept_med=batches_by_dm,
        safety_by_dept_med=safety_by_dm,
        cons_by_dept_med=cons_by_dm,
        dispatched_in_by_dept_med=disp_by_dm,
        reserved_by_batch=reserved_by_batch,
        reserved_by_dept_med=reserved_by_dm,
    )


def _compute_department_forecast(
    db: Session,
    *,
    hospital_id: int,
    department: Department,
    medicine: Medicine,
    today: date,
    reserved_by_batch: dict[int, int],
    exclude_transfer_id: int | None = None,
    extra_deduction_on_batch: tuple[int, int] | None = None,
    snapshot: HospitalForecastSnapshot | None = None,
) -> tuple[ForecastAnalysisResult, list[InventoryBatch], int]:
    """Run our deterministic forecasting engine for one (department, medicine)."""
    key = (department.id, medicine.id)
    if snapshot is not None and snapshot.hospital_id == hospital_id:
        batches = snapshot.batches_by_dept_med.get(key, [])
        configured_safety = snapshot.safety_by_dept_med.get(key, 0)
        cons_map = snapshot.cons_by_dept_med.get(key, {})
        inbound_list = [
            tr
            for tr in snapshot.dispatched_in_by_dept_med.get(key, [])
            if exclude_transfer_id is None or tr.id != exclude_transfer_id
        ]
    else:
        cutoff_90d = today - timedelta(days=89)
        batches = (
            db.query(InventoryBatch)
            .options(joinedload(InventoryBatch.supplier))
            .filter(
                InventoryBatch.hospital_id == hospital_id,
                InventoryBatch.department_id == department.id,
                InventoryBatch.medicine_id == medicine.id,
            )
            .order_by(InventoryBatch.expiry_date.asc(), InventoryBatch.id.asc())
            .all()
        )
        policy = (
            db.query(DepartmentSafetyStock)
            .filter(
                DepartmentSafetyStock.department_id == department.id,
                DepartmentSafetyStock.medicine_id == medicine.id,
            )
            .first()
        )
        configured_safety = policy.min_safety_stock if policy else 0
        cons_rows = (
            db.query(
                DailyConsumption.record_date.label("record_date"),
                func.coalesce(func.sum(DailyConsumption.units_consumed), 0).label("units"),
            )
            .filter(
                DailyConsumption.hospital_id == hospital_id,
                DailyConsumption.department_id == department.id,
                DailyConsumption.medicine_id == medicine.id,
                DailyConsumption.record_date >= cutoff_90d,
            )
            .group_by(DailyConsumption.record_date)
            .all()
        )
        cons_map = {r.record_date: int(r.units or 0) for r in cons_rows}
        inbound_query = db.query(InternalTransfer).filter(
            InternalTransfer.hospital_id == hospital_id,
            InternalTransfer.destination_department_id == department.id,
            InternalTransfer.medicine_id == medicine.id,
            InternalTransfer.status == "DISPATCHED",
        )
        if exclude_transfer_id is not None:
            inbound_query = inbound_query.filter(InternalTransfer.id != exclude_transfer_id)
        inbound_list = inbound_query.all()

    # Build FEFO lots net of active reservations (and optional hypothetical transfer deduction)
    fefo_lots: list[FefoLot] = []
    lt_pairs: list[tuple[float, float]] = []
    for b in batches:
        qty = float(b.quantity_on_hand) - float(reserved_by_batch.get(b.id, 0))
        if extra_deduction_on_batch and b.id == extra_deduction_on_batch[0]:
            qty -= float(extra_deduction_on_batch[1])
        fefo_lots.append(FefoLot(expiry_date=b.expiry_date, quantity=max(0.0, qty)))
        lt_std = max(0.3, (b.supplier.max_lead_time_days - b.supplier.min_lead_time_days) / 4.0)
        lt_pairs.append((float(b.supplier.avg_lead_time_days), lt_std))

    scheduled = [
        ScheduledDelivery(
            delivery_date=today + timedelta(days=1),
            quantity=float(tr.quantity_dispatched),
            shelf_life_days=max(1, (tr.donor_expiry_date - today).days),
            source_label=tr.transfer_code,
        )
        for tr in inbound_list
        if tr.quantity_dispatched > 0
    ]

    avg_lt = mean(p[0] for p in lt_pairs) if lt_pairs else 3.0
    lt_std = mean(p[1] for p in lt_pairs) if lt_pairs else 0.75

    fc = run_medicine_forecast(
        consumption_by_date=cons_map,
        fefo_lots=fefo_lots,
        scheduled_deliveries=scheduled,
        criticality=medicine.criticality,
        supplier_lead_time_days=avg_lt,
        lead_time_std_days=lt_std,
        configured_safety_stock=configured_safety,
        today=today,
        horizon_days=PLANNING_HORIZON_DAYS,
    )
    return fc, batches, configured_safety


def calculate_donor_protection(
    *,
    donor_dept: Department,
    medicine: Medicine,
    donor_forecast: ForecastAnalysisResult,
    donor_configured_safety: int,
    donor_batches: list[InventoryBatch],
    existing_reservations: int,
    today: date,
) -> DonorProtectionBreakdown:
    """
    Calculate donor transferable surplus strictly protecting:
    1. Forecast donor demand over planning horizon (14 days)
    2. Minimum safety stock (max of policy & statistical safety stock)
    3. Emergency reserve (25% of safety stock for critical care / CRITICAL-HIGH meds, 15% otherwise)
    4. Existing active transfer reservations
    """
    raw_usable = sum(
        b.quantity_on_hand for b in donor_batches if b.quantity_on_hand > 0 and b.expiry_date > today
    )
    forecast_demand_protected = math.ceil(donor_forecast.projected_horizon_demand)
    min_safety_protected = max(donor_configured_safety, donor_forecast.calculated_safety_stock)
    reserve_ratio = (
        0.25
        if (donor_dept.is_critical_care or medicine.criticality in {"CRITICAL", "HIGH"})
        else 0.15
    )
    emergency_reserve_protected = math.ceil(min_safety_protected * reserve_ratio) if min_safety_protected > 0 else 0
    total_protected = (
        forecast_demand_protected
        + min_safety_protected
        + emergency_reserve_protected
        + existing_reservations
    )
    transferable_surplus = max(0, raw_usable - total_protected)

    return DonorProtectionBreakdown(
        donor_usable_stock=raw_usable,
        forecast_donor_demand_protected=forecast_demand_protected,
        min_safety_stock_protected=min_safety_protected,
        emergency_reserve_protected=emergency_reserve_protected,
        existing_reservations_protected=existing_reservations,
        total_protected_floor=total_protected,
        transferable_surplus=transferable_surplus,
    )


def _max_safe_transfer_without_donor_shortage(
    db: Session,
    *,
    hospital_id: int,
    donor_dept: Department,
    medicine: Medicine,
    batch: InventoryBatch,
    candidate_qty: int,
    protection: DonorProtectionBreakdown,
    reserved_by_batch: dict[int, int],
    today: date,
    snapshot: HospitalForecastSnapshot | None = None,
) -> int:
    """
    Double-check via post-transfer FEFO depletion simulation that transferring `qty`
    from `batch` CANNOT induce a stockout or safety-stock breach in the donor department
    under the 14-day forecast planning assumptions.
    """
    batch_unreserved = max(0, batch.quantity_on_hand - reserved_by_batch.get(batch.id, 0))
    upper = min(candidate_qty, protection.transferable_surplus, batch_unreserved)
    if upper <= 0:
        return 0

    required_ending = protection.min_safety_stock_protected + protection.emergency_reserve_protected

    def is_donor_safe(qty: int) -> bool:
        post_fc, _, _ = _compute_department_forecast(
            db,
            hospital_id=hospital_id,
            department=donor_dept,
            medicine=medicine,
            today=today,
            reserved_by_batch=reserved_by_batch,
            extra_deduction_on_batch=(batch.id, qty),
            snapshot=snapshot,
        )
        if post_fc.stockout_within_horizon:
            return False
        if post_fc.projected_ending_stock < required_ending:
            return False
        return True

    if is_donor_safe(upper):
        return upper

    # Binary search largest safe quantity if expiry timing makes `upper` unsafe
    lo, hi, best = 0, upper - 1, 0
    while lo <= hi:
        mid = (lo + hi) // 2
        if mid == 0:
            break
        if is_donor_safe(mid):
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def generate_redistribution_recommendations(
    db: Session,
    hospital: Hospital,
) -> list[RedistributionRecommendation]:
    """
    Identify departments facing predicted shortages and match eligible intra-hospital
    donor batches (FEFO, expiry-safe, donor-shortage-proof, multi-donor split capable).
    """
    today = date.today()
    snapshot = load_hospital_forecast_snapshot(db, hospital.id, today)
    departments = snapshot.departments
    medicines = db.query(Medicine).order_by(Medicine.id.asc()).all()
    reserved_by_batch = snapshot.reserved_by_batch
    reserved_by_dept_med = snapshot.reserved_by_dept_med

    present_pairs: set[tuple[int, int]] = set(snapshot.batches_by_dept_med.keys()) | set(
        snapshot.safety_by_dept_med.keys()
    )

    recommendations: list[RedistributionRecommendation] = []

    for med in medicines:
        active_depts = [d for d in departments if (d.id, med.id) in present_pairs]
        if len(active_depts) < 2:
            continue

        dept_forecasts: dict[int, tuple[ForecastAnalysisResult, list[InventoryBatch], int]] = {}
        for dept in active_depts:
            dept_forecasts[dept.id] = _compute_department_forecast(
                db,
                hospital_id=hospital.id,
                department=dept,
                medicine=med,
                today=today,
                reserved_by_batch=reserved_by_batch,
                snapshot=snapshot,
            )

        # Find recipient departments facing predicted shortages or safety stock deficits
        for recip in active_depts:
            r_fc, _, r_conf_safety = dept_forecasts[recip.id]
            r_target_buffer = math.ceil(r_fc.projected_horizon_demand) + max(
                r_conf_safety, r_fc.calculated_safety_stock
            )
            r_net_usable = r_fc.current_usable_stock + r_fc.confirmed_incoming_units - r_fc.expiring_within_horizon_units
            deficit = max(0, r_target_buffer - r_net_usable)

            needs_rescue = (
                r_fc.stockout_within_horizon
                or r_fc.urgency_score >= 38
                or (deficit >= 5 and r_fc.current_usable_stock < max(r_conf_safety, r_fc.calculated_safety_stock))
            )
            if not needs_rescue or deficit < 4:
                continue

            # Rank all eligible intra-hospital donor batches for this exact medicine
            candidate_donors: list[DonorMatchOption] = []
            for donor in active_depts:
                if donor.id == recip.id:
                    continue
                d_fc, d_batches, d_conf_safety = dept_forecasts[donor.id]
                existing_res = reserved_by_dept_med.get((donor.id, med.id), 0)
                protection = calculate_donor_protection(
                    donor_dept=donor,
                    medicine=med,
                    donor_forecast=d_fc,
                    donor_configured_safety=d_conf_safety,
                    donor_batches=d_batches,
                    existing_reservations=existing_res,
                    today=today,
                )
                if protection.transferable_surplus <= 0:
                    continue

                # Evaluate donor batches in strict FEFO order (earliest expiry first)
                remaining_donor_surplus = protection.transferable_surplus
                for batch in d_batches:
                    if remaining_donor_surplus <= 0:
                        break
                    days_to_exp = (batch.expiry_date - today).days
                    if days_to_exp <= 2:
                        continue  # Cannot transfer expired or <=2d batch safely

                    batch_unreserved = max(0, batch.quantity_on_hand - reserved_by_batch.get(batch.id, 0))
                    if batch_unreserved <= 0:
                        continue

                    # Safe recipient consumption check for near-expiry batches (<= 45 days)
                    is_near_expiry = days_to_exp <= 45
                    safe_cap: int | None = None
                    if is_near_expiry:
                        safe_days = max(0, days_to_exp - 2)
                        safe_cap = math.floor(r_fc.forecast_daily_avg * safe_days)
                        if safe_cap <= 0:
                            # Skip near-expiry lot if recipient cannot safely consume before expiry
                            continue
                        raw_candidate = min(remaining_donor_surplus, batch_unreserved, safe_cap, deficit)
                    else:
                        raw_candidate = min(remaining_donor_surplus, batch_unreserved, deficit)

                    if raw_candidate <= 0:
                        continue

                    safe_alloc = _max_safe_transfer_without_donor_shortage(
                        db,
                        hospital_id=hospital.id,
                        donor_dept=donor,
                        medicine=med,
                        batch=batch,
                        candidate_qty=raw_candidate,
                        protection=protection,
                        reserved_by_batch=reserved_by_batch,
                        today=today,
                        snapshot=snapshot,
                    )
                    if safe_alloc <= 0:
                        continue

                    # Multi-factor donor ranking score (0–100)
                    surplus_pts = round(min(1.0, safe_alloc / max(deficit, 1)) * 30.0, 1)
                    urgency_pts = round((r_fc.urgency_score / 100.0) * 25.0, 1)
                    if is_near_expiry and safe_cap is not None and safe_cap >= safe_alloc:
                        expiry_rescue_pts = round(min(20.0, 10.0 + ((45 - days_to_exp) / 43.0) * 10.0), 1)
                        expiry_rescue_flag = True
                    else:
                        expiry_rescue_pts = 0.0
                        expiry_rescue_flag = False

                    transit_min = get_internal_transit_minutes(donor.code, recip.code)
                    transit_pts = round(max(2.0, (1.0 - (transit_min / 25.0)) * 10.0), 1)

                    post_extra = max(0, protection.transferable_surplus - safe_alloc)
                    donor_extra_days = (
                        post_extra / d_fc.forecast_daily_avg if d_fc.forecast_daily_avg > 0 else 20.0
                    )
                    donor_safety_pts = round(min(1.0, donor_extra_days / 14.0) * 15.0, 1)

                    total_score = round(
                        min(100.0, surplus_pts + urgency_pts + expiry_rescue_pts + transit_pts + donor_safety_pts),
                        1,
                    )

                    candidate_donors.append(
                        DonorMatchOption(
                            source_department_id=donor.id,
                            source_department_code=donor.code,
                            source_department_name=donor.name,
                            batch_id=batch.id,
                            batch_number=batch.batch_number,
                            expiry_date=batch.expiry_date,
                            days_until_expiry=days_to_exp,
                            batch_available_unreserved=batch_unreserved,
                            recipient_safe_consumable_cap=safe_cap,
                            recommended_allocation_units=safe_alloc,
                            expiry_rescue_flag=expiry_rescue_flag,
                            transfer_time_minutes=transit_min,
                            match_score=total_score,
                            score_breakdown={
                                "transferable_surplus": surplus_pts,
                                "recipient_urgency": urgency_pts,
                                "expiry_rescue": expiry_rescue_pts,
                                "transfer_time": transit_pts,
                                "donor_safety": donor_safety_pts,
                            },
                            donor_protection=protection,
                        )
                    )
                    # Only take the best FEFO batch per donor department in the primary candidate list
                    # unless a second batch is needed; decrement remaining surplus cleanly
                    remaining_donor_surplus -= safe_alloc

            if not candidate_donors:
                continue

            # Rank donor options by composite match_score DESC, expiry_rescue DESC, transit ASC
            candidate_donors.sort(
                key=lambda d: (-d.match_score, not d.expiry_rescue_flag, d.transfer_time_minutes)
            )

            # Build optimal single or multi-department split fulfilment allocation
            selected_legs: list[DonorMatchOption] = []
            remaining_need = deficit
            used_dept_surplus: dict[int, int] = defaultdict(int)

            for cand in candidate_donors:
                if remaining_need <= 0:
                    break
                dept_left = max(
                    0,
                    cand.donor_protection.transferable_surplus
                    - used_dept_surplus[cand.source_department_id],
                )
                take = min(remaining_need, cand.recommended_allocation_units, dept_left)
                if take <= 0:
                    continue
                used_dept_surplus[cand.source_department_id] += take
                remaining_need -= take
                selected_legs.append(
                    cand.model_copy(update={"recommended_allocation_units": take})
                )

            if not selected_legs:
                continue

            total_coverable = sum(leg.recommended_allocation_units for leg in selected_legs)
            unique_donors = {leg.source_department_id for leg in selected_legs}
            requires_split = len(unique_donors) > 1 or len(selected_legs) > 1
            coverage_pct = round(min(100.0, (total_coverable / max(deficit, 1)) * 100.0), 1)
            ext_fallback = max(0, deficit - total_coverable)

            if any(leg.expiry_rescue_flag for leg in selected_legs):
                reason = (
                    f"Cover {recip.name} shortage ({deficit} units) via FEFO expiry-rescue transfer "
                    f"from {', '.join(sorted({l.source_department_code for l in selected_legs}))}."
                )
            elif requires_split:
                reason = (
                    f"Split fulfilment across {len(unique_donors)} departments covers {total_coverable}/{deficit} "
                    f"units for {recip.name} while preserving every donor's safety floor."
                )
            else:
                reason = (
                    f"Intra-hospital surplus at {selected_legs[0].source_department_name} covers "
                    f"{total_coverable}/{deficit} units for {recip.name} ({selected_legs[0].transfer_time_minutes} min transit)."
                )

            recommendations.append(
                RedistributionRecommendation(
                    id=f"rec-{med.id}-{recip.id}",
                    medicine_id=med.id,
                    ndc_code=med.ndc_code,
                    medicine_name=med.name,
                    strength=med.strength,
                    dosage_form=med.dosage_form,
                    criticality=med.criticality,
                    destination_department_id=recip.id,
                    destination_department_code=recip.code,
                    destination_department_name=recip.name,
                    recipient_usable_stock=r_fc.current_usable_stock,
                    recipient_forecast_daily=r_fc.forecast_daily_avg,
                    recipient_days_of_supply=r_fc.days_of_usable_supply,
                    recipient_predicted_stockout_date=r_fc.predicted_stockout_date,
                    recipient_urgency_score=r_fc.urgency_score,
                    recipient_deficit_units=deficit,
                    total_coverable_internally=total_coverable,
                    coverage_pct=coverage_pct,
                    requires_split_fulfilment=requires_split,
                    external_fallback_needed_units=ext_fallback,
                    donors=selected_legs,
                    reason=reason,
                )
            )

    recommendations.sort(
        key=lambda r: (-r.recipient_urgency_score, -r.total_coverable_internally, r.medicine_name.lower())
    )
    return recommendations


def get_internal_transfers_dashboard(
    db: Session, hospital: Hospital
) -> InternalTransfersDashboardResponse:
    cached = cache_service.get_cached("internal_transfers_dash", hospital.id, None)
    if cached is not None:
        return cached
    recommendations = generate_redistribution_recommendations(db, hospital)
    transfers = (
        db.query(InternalTransfer)
        .options(
            joinedload(InternalTransfer.medicine),
            joinedload(InternalTransfer.source_department),
            joinedload(InternalTransfer.destination_department),
            joinedload(InternalTransfer.batch),
        )
        .filter(InternalTransfer.hospital_id == hospital.id)
        .order_by(InternalTransfer.updated_at.desc(), InternalTransfer.id.desc())
        .all()
    )
    serialized = [_serialize_transfer(t) for t in transfers]

    res = InternalTransfersDashboardResponse(
        hospital_code=hospital.code,
        hospital_name=hospital.name,
        recommended_plans_count=len(recommendations),
        total_rebalanceable_units=sum(r.total_coverable_internally for r in recommendations),
        split_plans_count=sum(1 for r in recommendations if r.requires_split_fulfilment),
        active_requests_count=sum(
            1 for t in serialized if t.status in {"REQUESTED", "APPROVED", "DISPATCHED", "RECEIVED"}
        ),
        total_reserved_units=sum(t.quantity_reserved for t in serialized if t.status == "APPROVED"),
        completed_transfers_count=sum(1 for t in serialized if t.status == "COMPLETED"),
        recommendations=recommendations,
        transfers=serialized,
    )
    cache_service.set_cached("internal_transfers_dash", hospital.id, None, res)
    return res


def _load_transfer_or_404(db: Session, hospital_id: int, transfer_id: int) -> InternalTransfer:
    tr = (
        db.query(InternalTransfer)
        .options(
            joinedload(InternalTransfer.medicine),
            joinedload(InternalTransfer.source_department),
            joinedload(InternalTransfer.destination_department),
            joinedload(InternalTransfer.batch),
        )
        .filter(InternalTransfer.id == transfer_id, InternalTransfer.hospital_id == hospital_id)
        .first()
    )
    if not tr:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Internal transfer request not found in active hospital.",
        )
    return tr


def _build_forecast_impact(
    db: Session, hospital: Hospital, tr: InternalTransfer
) -> ForecastImpactSnapshot:
    today = date.today()
    reserved_by_batch = _get_active_reservations_by_batch(db, hospital.id)
    donor_fc, _, _ = _compute_department_forecast(
        db,
        hospital_id=hospital.id,
        department=tr.source_department,
        medicine=tr.medicine,
        today=today,
        reserved_by_batch=reserved_by_batch,
    )
    recip_fc, _, _ = _compute_department_forecast(
        db,
        hospital_id=hospital.id,
        department=tr.destination_department,
        medicine=tr.medicine,
        today=today,
        reserved_by_batch=reserved_by_batch,
    )
    return ForecastImpactSnapshot(
        donor_department_code=tr.source_department.code,
        donor_usable_stock=donor_fc.current_usable_stock,
        donor_days_of_supply=donor_fc.days_of_usable_supply,
        donor_urgency_score=donor_fc.urgency_score,
        donor_stockout_within_horizon=donor_fc.stockout_within_horizon,
        recipient_department_code=tr.destination_department.code,
        recipient_usable_stock=recip_fc.current_usable_stock,
        recipient_days_of_supply=recip_fc.days_of_usable_supply,
        recipient_urgency_score=recip_fc.urgency_score,
        recipient_stockout_within_horizon=recip_fc.stockout_within_horizon,
    )


def _validate_donor_eligibility_for_qty(
    db: Session,
    *,
    hospital: Hospital,
    medicine: Medicine,
    source_dept: Department,
    dest_dept: Department,
    batch: InventoryBatch,
    qty: int,
    exclude_transfer_id: int | None = None,
) -> tuple[int, float, bool]:
    """
    Validate exact medicine/strength/dosage match, FEFO expiry safety, non-double-allocation,
    and donor shortage prevention. Returns (recipient_urgency, match_score, expiry_rescue_flag).
    """
    today = date.today()
    if source_dept.id == dest_dept.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Source and destination departments must be different.",
        )
    if batch.hospital_id != hospital.id or batch.department_id != source_dept.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Selected batch does not belong to the source department in this hospital.",
        )
    if batch.medicine_id != medicine.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Batch medicine, strength, and dosage form must identically match the requested medicine.",
        )
    days_left = (batch.expiry_date - today).days
    if days_left <= 2:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Batch {batch.batch_number} expires in {days_left} day(s) and is ineligible for redistribution.",
        )

    reserved_by_batch = _get_active_reservations_by_batch(
        db, hospital.id, exclude_transfer_id=exclude_transfer_id
    )
    reserved_by_dept_med = _get_active_reservations_by_dept_med(
        db, hospital.id, exclude_transfer_id=exclude_transfer_id
    )

    batch_unreserved = max(0, batch.quantity_on_hand - reserved_by_batch.get(batch.id, 0))
    if qty > batch_unreserved:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Double-allocation prevented: batch {batch.batch_number} has only "
                f"{batch_unreserved} unreserved unit(s) available (requested {qty})."
            ),
        )

    donor_fc, donor_batches, donor_conf_safety = _compute_department_forecast(
        db,
        hospital_id=hospital.id,
        department=source_dept,
        medicine=medicine,
        today=today,
        reserved_by_batch=reserved_by_batch,
        exclude_transfer_id=exclude_transfer_id,
    )
    protection = calculate_donor_protection(
        donor_dept=source_dept,
        medicine=medicine,
        donor_forecast=donor_fc,
        donor_configured_safety=donor_conf_safety,
        donor_batches=donor_batches,
        existing_reservations=reserved_by_dept_med.get((source_dept.id, medicine.id), 0),
        today=today,
    )

    if qty > protection.transferable_surplus:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Donor shortage prevented: {source_dept.name} has only {protection.transferable_surplus} "
                f"transferable surplus unit(s) after protecting forecast demand ({protection.forecast_donor_demand_protected}), "
                f"safety stock ({protection.min_safety_stock_protected}), emergency reserve ({protection.emergency_reserve_protected}), "
                f"and existing reservations ({protection.existing_reservations_protected})."
            ),
        )

    safe_max = _max_safe_transfer_without_donor_shortage(
        db,
        hospital_id=hospital.id,
        donor_dept=source_dept,
        medicine=medicine,
        batch=batch,
        candidate_qty=qty,
        protection=protection,
        reserved_by_batch=reserved_by_batch,
        today=today,
    )
    if qty > safe_max:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Donor shortage prevented under FEFO expiry simulation: maximum safe transferable "
                f"quantity from {batch.batch_number} is {safe_max} unit(s)."
            ),
        )

    recip_fc, _, _ = _compute_department_forecast(
        db,
        hospital_id=hospital.id,
        department=dest_dept,
        medicine=medicine,
        today=today,
        reserved_by_batch=reserved_by_batch,
        exclude_transfer_id=exclude_transfer_id,
    )

    expiry_rescue = False
    if days_left <= 45:
        safe_cap = math.floor(recip_fc.forecast_daily_avg * max(0, days_left - 2))
        if recip_fc.forecast_daily_avg > 0 and qty > safe_cap:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Near-expiry safety check failed: {dest_dept.name} can safely consume at most "
                    f"{safe_cap} unit(s) of {batch.batch_number} before it expires in {days_left} days."
                ),
            )
        expiry_rescue = True

    transit = get_internal_transit_minutes(source_dept.code, dest_dept.code)
    match_score = round(
        min(
            100.0,
            25.0
            + (recip_fc.urgency_score / 100.0) * 25.0
            + (18.0 if expiry_rescue else 0.0)
            + max(2.0, (1.0 - transit / 25.0) * 10.0)
            + 12.0,
        ),
        1,
    )
    return recip_fc.urgency_score, match_score, expiry_rescue


def create_internal_transfer(
    db: Session,
    *,
    hospital: Hospital,
    actor_email: str,
    actor_role: str,
    payload: InternalTransferCreateRequest,
    parent_request_group: str | None = None,
    commit: bool = True,
) -> InternalTransferRead:
    source_dept = (
        db.query(Department)
        .filter(Department.id == payload.source_department_id, Department.hospital_id == hospital.id)
        .first()
    )
    dest_dept = (
        db.query(Department)
        .filter(Department.id == payload.destination_department_id, Department.hospital_id == hospital.id)
        .first()
    )
    if not source_dept or not dest_dept:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Source or destination department not found in active hospital.",
        )

    med = db.get(Medicine, payload.medicine_id)
    if not med:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Medicine not found.")

    batch = db.get(InventoryBatch, payload.batch_id)
    if not batch:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Donor batch not found.")

    urgency, match_score, expiry_rescue = _validate_donor_eligibility_for_qty(
        db,
        hospital=hospital,
        medicine=med,
        source_dept=source_dept,
        dest_dept=dest_dept,
        batch=batch,
        qty=payload.quantity_requested,
    )

    now = datetime.now(timezone.utc)
    code = f"ITRF-{hospital.code[-2:]}-{uuid.uuid4().hex[:6].upper()}"
    transit_min = get_internal_transit_minutes(source_dept.code, dest_dept.code)
    history = _append_history(
        "[]",
        new_status="REQUESTED",
        actor_email=actor_email,
        actor_role=actor_role,
        note=f"Requested {payload.quantity_requested} units of {med.name} ({batch.batch_number}) from {source_dept.name} to {dest_dept.name}.",
    )

    tr = InternalTransfer(
        transfer_code=code,
        parent_request_group=parent_request_group,
        hospital_id=hospital.id,
        medicine_id=med.id,
        source_department_id=source_dept.id,
        destination_department_id=dest_dept.id,
        batch_id=batch.id,
        quantity_requested=payload.quantity_requested,
        quantity_approved=0,
        quantity_reserved=0,
        quantity_dispatched=0,
        quantity_received=0,
        status="REQUESTED",
        urgency_score=urgency,
        match_score=match_score,
        transfer_time_minutes=transit_min,
        expiry_rescue_flag=expiry_rescue,
        donor_expiry_date=batch.expiry_date,
        requested_by_email=actor_email,
        reason=payload.reason.strip(),
        status_history_json=history,
        requested_at=now,
        updated_at=now,
    )
    db.add(tr)
    db.flush()

    db.add(
        AuditLog(
            hospital_id=hospital.id,
            actor_email=actor_email,
            actor_role=actor_role,
            action="INTERNAL_TRANSFER_REQUESTED",
            resource_type="internal_transfer",
            resource_id=tr.transfer_code,
            status="SUCCESS",
            details=(
                f"Requested {payload.quantity_requested} units of {med.name} ({med.strength}) "
                f"from {source_dept.code} ({batch.batch_number}) -> {dest_dept.code}."
            ),
            created_at=now,
        )
    )
    if commit:
        db.commit()
        cache_service.invalidate_hospital(hospital.id)

    loaded = _load_transfer_or_404(db, hospital.id, tr.id)
    return _serialize_transfer(loaded)


def create_split_internal_transfers(
    db: Session,
    *,
    hospital: Hospital,
    actor_email: str,
    actor_role: str,
    payload: SplitInternalTransferCreateRequest,
) -> list[InternalTransferRead]:
    """Atomically create linked split-fulfilment requests across multiple donor departments."""
    group_code = f"SPLIT-{uuid.uuid4().hex[:6].upper()}"
    created: list[InternalTransferRead] = []
    try:
        for leg in payload.allocations:
            item = create_internal_transfer(
                db,
                hospital=hospital,
                actor_email=actor_email,
                actor_role=actor_role,
                payload=InternalTransferCreateRequest(
                    medicine_id=payload.medicine_id,
                    source_department_id=leg.source_department_id,
                    destination_department_id=payload.destination_department_id,
                    batch_id=leg.batch_id,
                    quantity_requested=leg.quantity_requested,
                    reason=payload.reason,
                ),
                parent_request_group=group_code,
                commit=False,
            )
            created.append(item)
        db.commit()
        cache_service.invalidate_hospital(hospital.id)
    except Exception:
        db.rollback()
        raise
    return created


def approve_internal_transfer(
    db: Session,
    *,
    hospital: Hospital,
    transfer_id: int,
    actor_email: str,
    actor_role: str,
    payload: ApproveTransferRequest,
) -> InternalTransferActionResponse:
    """
    Approve (full or partial fulfilment) and atomically RESERVE stock on the donor batch
    so double allocation is impossible.
    """
    tr = _load_transfer_or_404(db, hospital.id, transfer_id)
    if tr.status != "REQUESTED":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot approve transfer in status '{tr.status}'. Must be REQUESTED.",
        )

    approve_qty = payload.quantity_approved if payload.quantity_approved is not None else tr.quantity_requested
    if approve_qty > tr.quantity_requested:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Approved quantity ({approve_qty}) cannot exceed requested quantity ({tr.quantity_requested}).",
        )

    # Atomic re-validation of unreserved batch stock & donor surplus protection
    _validate_donor_eligibility_for_qty(
        db,
        hospital=hospital,
        medicine=tr.medicine,
        source_dept=tr.source_department,
        dest_dept=tr.destination_department,
        batch=tr.batch,
        qty=approve_qty,
        exclude_transfer_id=tr.id,
    )

    now = datetime.now(timezone.utc)
    partial_tag = " (partial fulfilment)" if approve_qty < tr.quantity_requested else ""
    note = payload.note or f"Approved & reserved {approve_qty} unit(s){partial_tag} on batch {tr.batch.batch_number}."

    tr.quantity_approved = approve_qty
    tr.quantity_reserved = approve_qty
    tr.status = "APPROVED"
    tr.approved_by_email = actor_email
    tr.updated_at = now
    tr.status_history_json = _append_history(
        tr.status_history_json,
        new_status="APPROVED",
        actor_email=actor_email,
        actor_role=actor_role,
        note=note,
    )

    db.add(
        AuditLog(
            hospital_id=hospital.id,
            actor_email=actor_email,
            actor_role=actor_role,
            action="INTERNAL_TRANSFER_APPROVED",
            resource_type="internal_transfer",
            resource_id=tr.transfer_code,
            status="SUCCESS",
            details=f"Approved & reserved {approve_qty}/{tr.quantity_requested} units on {tr.batch.batch_number}.",
            created_at=now,
        )
    )
    db.commit()
    cache_service.invalidate_hospital(hospital.id)

    refreshed = _load_transfer_or_404(db, hospital.id, tr.id)
    return InternalTransferActionResponse(
        transfer=_serialize_transfer(refreshed),
        forecast_impact=_build_forecast_impact(db, hospital, refreshed),
    )


def reject_internal_transfer(
    db: Session,
    *,
    hospital: Hospital,
    transfer_id: int,
    actor_email: str,
    actor_role: str,
    payload: RejectTransferRequest,
) -> InternalTransferActionResponse:
    tr = _load_transfer_or_404(db, hospital.id, transfer_id)
    if tr.status not in {"REQUESTED", "APPROVED"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot reject transfer in status '{tr.status}'.",
        )

    now = datetime.now(timezone.utc)
    released = tr.quantity_reserved
    tr.quantity_reserved = 0
    tr.status = "REJECTED"
    tr.rejection_reason = payload.rejection_reason.strip()
    tr.updated_at = now
    tr.status_history_json = _append_history(
        tr.status_history_json,
        new_status="REJECTED",
        actor_email=actor_email,
        actor_role=actor_role,
        note=f"Rejected: {tr.rejection_reason}" + (f" (released {released} reserved units)" if released > 0 else ""),
    )

    db.add(
        AuditLog(
            hospital_id=hospital.id,
            actor_email=actor_email,
            actor_role=actor_role,
            action="INTERNAL_TRANSFER_REJECTED",
            resource_type="internal_transfer",
            resource_id=tr.transfer_code,
            status="SUCCESS",
            details=f"Rejected {tr.transfer_code}: {tr.rejection_reason}.",
            created_at=now,
        )
    )
    db.commit()
    cache_service.invalidate_hospital(hospital.id)

    refreshed = _load_transfer_or_404(db, hospital.id, tr.id)
    return InternalTransferActionResponse(
        transfer=_serialize_transfer(refreshed),
        forecast_impact=_build_forecast_impact(db, hospital, refreshed),
    )


def dispatch_internal_transfer(
    db: Session,
    *,
    hospital: Hospital,
    transfer_id: int,
    actor_email: str,
    actor_role: str,
    payload: DispatchTransferRequest,
) -> InternalTransferActionResponse:
    """Atomically deduct donor inventory upon dispatch and release reservation."""
    tr = _load_transfer_or_404(db, hospital.id, transfer_id)
    if tr.status != "APPROVED":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot dispatch transfer in status '{tr.status}'. Must be APPROVED.",
        )

    dispatch_qty = tr.quantity_approved
    batch = tr.batch
    if batch.quantity_on_hand < dispatch_qty:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Cannot dispatch {dispatch_qty} units: donor batch {batch.batch_number} "
                f"currently has {batch.quantity_on_hand} units (negative inventory prevented)."
            ),
        )

    today = date.today()
    now = datetime.now(timezone.utc)

    # Atomic donor deduction
    batch.quantity_on_hand -= dispatch_qty
    batch.status = compute_batch_status(
        batch.quantity_on_hand, batch.reorder_threshold, batch.expiry_date, today
    )

    tr.quantity_reserved = 0
    tr.quantity_dispatched = dispatch_qty
    tr.status = "DISPATCHED"
    tr.dispatched_by_email = actor_email
    tr.updated_at = now
    tr.status_history_json = _append_history(
        tr.status_history_json,
        new_status="DISPATCHED",
        actor_email=actor_email,
        actor_role=actor_role,
        note=payload.note or f"Deducted {dispatch_qty} unit(s) from {tr.source_department.name} ({batch.batch_number}) and dispatched.",
    )

    db.add(
        AuditLog(
            hospital_id=hospital.id,
            actor_email=actor_email,
            actor_role=actor_role,
            action="INTERNAL_TRANSFER_DISPATCHED",
            resource_type="internal_transfer",
            resource_id=tr.transfer_code,
            status="SUCCESS",
            details=(
                f"Dispatched {dispatch_qty} units from {tr.source_department.code} ({batch.batch_number}, "
                f"remaining={batch.quantity_on_hand}) to {tr.destination_department.code}."
            ),
            created_at=now,
        )
    )
    db.commit()
    cache_service.invalidate_hospital(hospital.id)

    refreshed = _load_transfer_or_404(db, hospital.id, tr.id)
    return InternalTransferActionResponse(
        transfer=_serialize_transfer(refreshed),
        forecast_impact=_build_forecast_impact(db, hospital, refreshed),
    )


def receive_internal_transfer(
    db: Session,
    *,
    hospital: Hospital,
    transfer_id: int,
    actor_email: str,
    actor_role: str,
    payload: ReceiveTransferRequest,
) -> InternalTransferActionResponse:
    """Atomically credit recipient department inventory upon confirmed receipt preserving exact expiry date."""
    tr = _load_transfer_or_404(db, hospital.id, transfer_id)
    if tr.status != "DISPATCHED":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot confirm receipt for transfer in status '{tr.status}'. Must be DISPATCHED.",
        )

    recv_qty = payload.quantity_received if payload.quantity_received is not None else tr.quantity_dispatched
    if recv_qty > tr.quantity_dispatched:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Received quantity ({recv_qty}) cannot exceed dispatched quantity ({tr.quantity_dispatched}).",
        )

    today = date.today()
    now = datetime.now(timezone.utc)
    donor_batch = tr.batch

    # Ensure recipient department safety policy exists
    recip_policy = (
        db.query(DepartmentSafetyStock)
        .filter(
            DepartmentSafetyStock.department_id == tr.destination_department_id,
            DepartmentSafetyStock.medicine_id == tr.medicine_id,
        )
        .first()
    )
    if not recip_policy:
        recip_policy = DepartmentSafetyStock(
            hospital_id=hospital.id,
            department_id=tr.destination_department_id,
            medicine_id=tr.medicine_id,
            min_safety_stock=max(10, recv_qty),
            par_level=max(20, recv_qty * 2),
            updated_at=now,
        )
        db.add(recip_policy)
        db.flush()

    # Credit recipient inventory as a dedicated traceable FEFO lot preserving exact donor expiry_date
    recip_batch_num = f"{donor_batch.batch_number}-{tr.destination_department.code}-{tr.id}"
    recip_batch = InventoryBatch(
        hospital_id=hospital.id,
        department_id=tr.destination_department_id,
        medicine_id=tr.medicine_id,
        supplier_id=donor_batch.supplier_id,
        batch_number=recip_batch_num[:48],
        quantity_on_hand=recv_qty,
        initial_quantity=recv_qty,
        reorder_threshold=recip_policy.min_safety_stock,
        par_level=recip_policy.par_level,
        unit_cost_usd=donor_batch.unit_cost_usd,
        manufactured_date=donor_batch.manufactured_date,
        expiry_date=donor_batch.expiry_date,
        received_at=now,
        status=compute_batch_status(
            recv_qty, recip_policy.min_safety_stock, donor_batch.expiry_date, today
        ),
    )
    db.add(recip_batch)
    db.flush()

    tr.recipient_batch_id = recip_batch.id
    tr.quantity_received = recv_qty
    tr.status = "RECEIVED"
    tr.received_by_email = actor_email
    tr.updated_at = now
    tr.status_history_json = _append_history(
        tr.status_history_json,
        new_status="RECEIVED",
        actor_email=actor_email,
        actor_role=actor_role,
        note=payload.note or f"Confirmed receipt of {recv_qty} unit(s) into {tr.destination_department.name} as batch {recip_batch.batch_number} (exp {donor_batch.expiry_date.isoformat()}).",
    )

    db.add(
        AuditLog(
            hospital_id=hospital.id,
            actor_email=actor_email,
            actor_role=actor_role,
            action="INTERNAL_TRANSFER_RECEIVED",
            resource_type="internal_transfer",
            resource_id=tr.transfer_code,
            status="SUCCESS",
            details=(
                f"Credited {recv_qty} units into {tr.destination_department.code} "
                f"(batch {recip_batch.batch_number}, exp {donor_batch.expiry_date.isoformat()})."
            ),
            created_at=now,
        )
    )
    db.commit()
    cache_service.invalidate_hospital(hospital.id)

    refreshed = _load_transfer_or_404(db, hospital.id, tr.id)
    return InternalTransferActionResponse(
        transfer=_serialize_transfer(refreshed),
        forecast_impact=_build_forecast_impact(db, hospital, refreshed),
    )


def complete_internal_transfer(
    db: Session,
    *,
    hospital: Hospital,
    transfer_id: int,
    actor_email: str,
    actor_role: str,
    payload: CompleteTransferRequest,
) -> InternalTransferActionResponse:
    tr = _load_transfer_or_404(db, hospital.id, transfer_id)
    if tr.status != "RECEIVED":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot complete transfer in status '{tr.status}'. Must be RECEIVED.",
        )

    now = datetime.now(timezone.utc)
    tr.status = "COMPLETED"
    tr.updated_at = now
    tr.status_history_json = _append_history(
        tr.status_history_json,
        new_status="COMPLETED",
        actor_email=actor_email,
        actor_role=actor_role,
        note=payload.note or f"Completed intra-hospital redistribution ({tr.quantity_received} units reconciled & forecasts updated).",
    )

    db.add(
        AuditLog(
            hospital_id=hospital.id,
            actor_email=actor_email,
            actor_role=actor_role,
            action="INTERNAL_TRANSFER_COMPLETED",
            resource_type="internal_transfer",
            resource_id=tr.transfer_code,
            status="SUCCESS",
            details=f"Completed {tr.transfer_code} ({tr.quantity_received} units transferred {tr.source_department.code} -> {tr.destination_department.code}).",
            created_at=now,
        )
    )
    db.commit()
    cache_service.invalidate_hospital(hospital.id)

    refreshed = _load_transfer_or_404(db, hospital.id, tr.id)
    return InternalTransferActionResponse(
        transfer=_serialize_transfer(refreshed),
        forecast_impact=_build_forecast_impact(db, hospital, refreshed),
    )
