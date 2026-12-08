"""
VitalMesh AI — Phase 6: Smart Inter-Hospital Medicine Exchange & Transfer Workflow Service.

Design guarantees:
- Reuses intra-hospital redistribution logic (`redistribution_service`) and deterministic forecasting (`forecasting.py`).
- Prioritizes feasible internal redistribution BEFORE proposing external hospital donors.
- Only exposes transferable surplus (never raw internal stock, shortages, or valuation) to external hospitals.
- Protects every external donor's forecast demand, safety stock, emergency reserve, and existing reservations.
- Validates exact medicine identity/strength/dosage form, expiry after transit, transit time, and cold-chain capability.
- Explains why every peer hospital was selected or rejected.
- Supports partial fulfilment, multi-hospital split fulfilment, automatic rematch on rejection,
  hospital-scoped authorization, atomic transactions, reservations, double-allocation prevention,
  and post-transfer forecast recalculation.
"""

from __future__ import annotations

import math
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from statistics import mean

from fastapi import HTTPException, status
from sqlalchemy import func, or_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, joinedload

from app.models import (
    AuditLog,
    DailyConsumption,
    Department,
    DepartmentSafetyStock,
    Hospital,
    InventoryBatch,
    Medicine,
    PurchaseOrder,
    Supplier,
    TransferRequest,
    UserAccount,
)
from app.schemas.inter_hospital import (
    ExternalApproveRequest,
    ExternalCompleteRequest,
    ExternalDispatchRequest,
    ExternalDonorProposal,
    ExternalForecastImpact,
    ExternalReceiveRequest,
    ExternalRejectRequest,
    ExternalSplitTransferCreateRequest,
    ExternalTransferActionResponse,
    ExternalTransferCreateRequest,
    ExternalTransferRead,
    HospitalNetworkDirectoryResponse,
    NetworkHospitalDirectoryNode,
    RejectedDonorExplanation,
    ShareableMedicineSurplus,
    SmartMedicineExchangeResponse,
    UnresolvedShortageExchangePlan,
)
from app.services import cache_service
from app.services import redistribution_service as intra
from app.services.forecasting import (
    FefoLot,
    ForecastAnalysisResult,
    ScheduledDelivery,
    run_medicine_forecast,
)
from app.services.geo import estimate_transit_hours, estimate_transport_cost_usd, haversine_km
from app.services.inventory_service import compute_batch_status
from app.services.txn import claim_status_transition

COLD_CHAIN_CLASSES = {"REFRIGERATED_2_8C", "FROZEN_MINUS_20C"}
PLANNING_HORIZON_DAYS = intra.PLANNING_HORIZON_DAYS


def _is_cold_chain(med: Medicine) -> bool:
    return med.storage_requirement in COLD_CHAIN_CLASSES


def _get_all_hospital_reliabilities(db: Session) -> dict[int, tuple[float, int]]:
    """Preload reliability scores & completed transfer counts for all hospitals in 1 query."""
    rows = (
        db.query(
            TransferRequest.source_hospital_id,
            TransferRequest.status,
            func.count(TransferRequest.id),
        )
        .group_by(TransferRequest.source_hospital_id, TransferRequest.status)
        .all()
    )
    by_hosp: dict[int, dict[str, int]] = defaultdict(dict)
    for hid, st, cnt in rows:
        by_hosp[int(hid)][st] = int(cnt)
    out: dict[int, tuple[float, int]] = {}
    for hid, counts in by_hosp.items():
        completed = counts.get("COMPLETED", 0) + counts.get("RECEIVED", 0) + counts.get("DISPATCHED", 0)
        rejected = counts.get("REJECTED", 0)
        reliability = ((completed + 15.0) / (completed + rejected + 16.0)) * 100.0
        out[hid] = (round(min(99.5, max(70.0, reliability)), 1), counts.get("COMPLETED", 0))
    return out


def _compute_hospital_reliability(db: Session, hospital_id: int) -> tuple[float, int]:
    """Deterministic reliability score derived from historical transfer completion vs rejection."""
    return _get_all_hospital_reliabilities(db).get(hospital_id, (round((15.0 / 16.0) * 100.0, 1), 0))


def _compute_freshness(last_ts: datetime | None, now: datetime) -> str:
    if last_ts is None:
        return "No recent sync"
    ts_utc = last_ts if last_ts.tzinfo else last_ts.replace(tzinfo=timezone.utc)
    delta_hours = max(0.0, (now - ts_utc).total_seconds() / 3600.0)
    if delta_hours < 2:
        return "Live (< 2h)"
    if delta_hours < 24:
        return f"Updated {int(delta_hours)}h ago"
    days = int(delta_hours // 24)
    return f"Updated {days}d ago"


def _compute_hospital_medicine_forecast(
    db: Session,
    *,
    hospital: Hospital,
    medicine: Medicine,
    today: date,
    exclude_external_transfer_id: int | None = None,
) -> tuple[ForecastAnalysisResult, int]:
    """Run hospital-wide deterministic forecast accounting for reservations & confirmed incoming."""
    cutoff_90d = today - timedelta(days=89)
    reserved_by_batch = intra._get_active_reservations_by_batch(
        db, hospital.id, exclude_external_transfer_id=exclude_external_transfer_id
    )

    batches = (
        db.query(InventoryBatch)
        .options(joinedload(InventoryBatch.supplier))
        .filter(
            InventoryBatch.hospital_id == hospital.id,
            InventoryBatch.medicine_id == medicine.id,
        )
        .order_by(InventoryBatch.expiry_date.asc(), InventoryBatch.id.asc())
        .all()
    )
    fefo_lots: list[FefoLot] = []
    lt_pairs: list[tuple[float, float]] = []
    for b in batches:
        usable = max(0.0, float(b.quantity_on_hand) - float(reserved_by_batch.get(b.id, 0)))
        fefo_lots.append(FefoLot(expiry_date=b.expiry_date, quantity=usable))
        lt_std = max(0.3, (b.supplier.max_lead_time_days - b.supplier.min_lead_time_days) / 4.0)
        lt_pairs.append((float(b.supplier.avg_lead_time_days), lt_std))

    configured_safety = (
        db.query(func.coalesce(func.sum(DepartmentSafetyStock.min_safety_stock), 0))
        .filter(
            DepartmentSafetyStock.hospital_id == hospital.id,
            DepartmentSafetyStock.medicine_id == medicine.id,
        )
        .scalar()
        or 0
    )

    cons_rows = (
        db.query(
            DailyConsumption.record_date.label("record_date"),
            func.coalesce(func.sum(DailyConsumption.units_consumed), 0).label("units"),
        )
        .filter(
            DailyConsumption.hospital_id == hospital.id,
            DailyConsumption.medicine_id == medicine.id,
            DailyConsumption.record_date >= cutoff_90d,
        )
        .group_by(DailyConsumption.record_date)
        .all()
    )
    cons_map = {r.record_date: int(r.units or 0) for r in cons_rows}

    deliveries: list[ScheduledDelivery] = []
    for po in (
        db.query(PurchaseOrder)
        .filter(
            PurchaseOrder.hospital_id == hospital.id,
            PurchaseOrder.medicine_id == medicine.id,
            PurchaseOrder.status.in_(["SUBMITTED", "IN_TRANSIT", "DELAYED"]),
        )
        .all()
    ):
        eta = po.expected_delivery_date
        if eta <= today:
            eta = today + timedelta(days=max(2, po.lead_time_days // 2))
        deliveries.append(
            ScheduledDelivery(
                delivery_date=eta,
                quantity=float(po.quantity_ordered),
                shelf_life_days=medicine.shelf_life_days,
                source_label=po.po_number,
            )
        )

    tr_q = db.query(TransferRequest).filter(
        TransferRequest.destination_hospital_id == hospital.id,
        TransferRequest.medicine_id == medicine.id,
        TransferRequest.status.in_(["APPROVED", "DISPATCHED", "IN_TRANSIT"]),
    )
    if exclude_external_transfer_id is not None:
        tr_q = tr_q.filter(TransferRequest.id != exclude_external_transfer_id)
    for tr in tr_q.all():
        in_qty = tr.quantity_dispatched if tr.quantity_dispatched > 0 else tr.quantity_approved
        if in_qty > 0:
            eta_days = max(1, math.ceil(tr.estimated_transit_hours / 24.0))
            deliveries.append(
                ScheduledDelivery(
                    delivery_date=today + timedelta(days=eta_days),
                    quantity=float(in_qty),
                    shelf_life_days=medicine.shelf_life_days,
                    source_label=tr.transfer_code,
                )
            )

    avg_lt = mean(p[0] for p in lt_pairs) if lt_pairs else 3.0
    lt_std = mean(p[1] for p in lt_pairs) if lt_pairs else 0.75
    fc = run_medicine_forecast(
        consumption_by_date=cons_map,
        fefo_lots=fefo_lots,
        scheduled_deliveries=deliveries,
        criticality=medicine.criticality,
        supplier_lead_time_days=avg_lt,
        lead_time_std_days=lt_std,
        configured_safety_stock=int(configured_safety),
        today=today,
        horizon_days=PLANNING_HORIZON_DAYS,
    )
    return fc, int(configured_safety)


def _compute_peer_transferable_surplus_for_medicine(
    db: Session,
    *,
    donor_hospital: Hospital,
    medicine: Medicine,
    today: date,
    exclude_external_transfer_id: int | None = None,
    snapshot: intra.HospitalForecastSnapshot | None = None,
) -> tuple[int, list[tuple[Department, InventoryBatch, int, intra.DonorProtectionBreakdown]]]:
    """
    Reuse intra-hospital donor protection logic to compute strictly safe transferable surplus
    for `medicine` at `donor_hospital` without ever risking a donor shortage.
    Returns (total_hospital_shareable_surplus, [(dept, batch, safe_qty, protection), ...]).
    """
    if snapshot is not None and snapshot.hospital_id == donor_hospital.id:
        reserved_by_batch = snapshot.reserved_by_batch
        reserved_by_dept_med = snapshot.reserved_by_dept_med
        depts = snapshot.departments
    else:
        reserved_by_batch = intra._get_active_reservations_by_batch(
            db, donor_hospital.id, exclude_external_transfer_id=exclude_external_transfer_id
        )
        reserved_by_dept_med = intra._get_active_reservations_by_dept_med(
            db, donor_hospital.id, exclude_external_transfer_id=exclude_external_transfer_id
        )
        depts = (
            db.query(Department)
            .filter(Department.hospital_id == donor_hospital.id)
            .order_by(Department.id.asc())
            .all()
        )

    eligible_lots: list[tuple[Department, InventoryBatch, int, intra.DonorProtectionBreakdown]] = []
    total_surplus = 0

    for dept in depts:
        if snapshot is not None and not snapshot.batches_by_dept_med.get((dept.id, medicine.id)):
            continue
        d_fc, d_batches, d_conf_safety = intra._compute_department_forecast(
            db,
            hospital_id=donor_hospital.id,
            department=dept,
            medicine=medicine,
            today=today,
            reserved_by_batch=reserved_by_batch,
            snapshot=snapshot,
        )
        if not d_batches:
            continue

        existing_res = reserved_by_dept_med.get((dept.id, medicine.id), 0)
        protection = intra.calculate_donor_protection(
            donor_dept=dept,
            medicine=medicine,
            donor_forecast=d_fc,
            donor_configured_safety=d_conf_safety,
            donor_batches=d_batches,
            existing_reservations=existing_res,
            today=today,
        )
        if protection.transferable_surplus <= 0:
            continue

        remaining = protection.transferable_surplus
        for batch in d_batches:
            if remaining <= 0:
                break
            days_left = (batch.expiry_date - today).days
            if days_left <= 3:
                continue
            unreserved = max(0, batch.quantity_on_hand - reserved_by_batch.get(batch.id, 0))
            if unreserved <= 0:
                continue

            safe_qty = intra._max_safe_transfer_without_donor_shortage(
                db,
                hospital_id=donor_hospital.id,
                donor_dept=dept,
                medicine=medicine,
                batch=batch,
                candidate_qty=min(remaining, unreserved),
                protection=protection,
                reserved_by_batch=reserved_by_batch,
                today=today,
                snapshot=snapshot,
            )
            if safe_qty > 0:
                eligible_lots.append((dept, batch, safe_qty, protection))
                total_surplus += safe_qty
                remaining -= safe_qty

    # FEFO sort across donor departments (earliest expiry first)
    eligible_lots.sort(key=lambda item: (item[1].expiry_date, -item[2]))
    return total_surplus, eligible_lots


def get_hospital_network_directory(
    db: Session,
    *,
    active_hospital: Hospital,
    medicine_query: str | None = None,
    max_distance_km: float | None = None,
    only_available: bool = False,
    cold_chain_only: bool = False,
) -> HospitalNetworkDirectoryResponse:
    """
    Phase 6 Hospital Network Directory:
    - Shows registered hospitals, locations, cold-chain hub capability, reliability, freshness,
      simulated transport time & cost, and ONLY shareable transferable surplus!
    - Supports filtering by medicine, max distance, availability, and cold-chain capability.
    """
    cache_key = (
        medicine_query.strip().lower() if medicine_query else None,
        max_distance_km,
        only_available,
        cold_chain_only,
    )
    cached = cache_service.get_cached("network_directory", active_hospital.id, cache_key)
    if cached is not None:
        return cached

    today = date.today()
    now_utc = datetime.now(timezone.utc)
    hospitals = db.query(Hospital).order_by(Hospital.id.asc()).all()
    medicines = db.query(Medicine).order_by(Medicine.name.asc()).all()
    reliability_map = _get_all_hospital_reliabilities(db)

    med_filter_needle = medicine_query.strip().lower() if medicine_query else None
    target_medicines = (
        [
            m
            for m in medicines
            if med_filter_needle in m.name.lower()
            or med_filter_needle in m.generic_name.lower()
            or med_filter_needle in m.therapeutic_class.lower()
            or med_filter_needle in m.strength.lower()
            or med_filter_needle in m.ndc_code.lower()
        ]
        if med_filter_needle
        else medicines
    )

    # Pick one primary demo account per hospital for seamless simulated hospital account switching
    demo_users = (
        db.query(UserAccount)
        .filter(UserAccount.is_active.is_(True), UserAccount.role != "NETWORK_ADMIN")
        .order_by(UserAccount.id.asc())
        .all()
    )
    demo_by_hosp: dict[int, UserAccount] = {}
    for u in demo_users:
        if u.hospital_id not in demo_by_hosp or u.role == "HOSPITAL_ADMIN":
            demo_by_hosp[u.hospital_id] = u

    # Inventory freshness from latest batch receipt or audit activity per hospital
    latest_batch_ts = {
        r.hospital_id: r.ts
        for r in db.query(
            InventoryBatch.hospital_id.label("hospital_id"),
            func.max(InventoryBatch.received_at).label("ts"),
        )
        .group_by(InventoryBatch.hospital_id)
        .all()
    }
    latest_audit_ts = {
        r.hospital_id: r.ts
        for r in db.query(
            AuditLog.hospital_id.label("hospital_id"),
            func.max(AuditLog.created_at).label("ts"),
        )
        .filter(AuditLog.hospital_id.isnot(None))
        .group_by(AuditLog.hospital_id)
        .all()
    }

    nodes: list[NetworkHospitalDirectoryNode] = []
    total_shareable_network = 0

    for h in hospitals:
        is_self = h.id == active_hospital.id
        dist = 0.0 if is_self else haversine_km(active_hospital.latitude, active_hospital.longitude, h.latitude, h.longitude)
        if max_distance_km is not None and not is_self and dist > max_distance_km:
            continue
        if cold_chain_only and not h.is_cold_chain_hub:
            continue

        eta_hrs = 0.0 if is_self else estimate_transit_hours(dist, cold_chain=h.is_cold_chain_hub)
        amb_cost = 0.0 if is_self else estimate_transport_cost_usd(dist, cold_chain=False)
        cold_cost = 0.0 if is_self else estimate_transport_cost_usd(dist, cold_chain=True)
        rel_pct, comp_cnt = reliability_map.get(h.id, (93.8, 0))

        ts_candidates = [t for t in (latest_batch_ts.get(h.id), latest_audit_ts.get(h.id)) if t is not None]
        last_ts = max(ts_candidates) if ts_candidates else None
        freshness = _compute_freshness(last_ts, now_utc)

        hosp_snapshot = intra.load_hospital_forecast_snapshot(db, h.id, today)
        shareable_items: list[ShareableMedicineSurplus] = []
        for med in target_medicines:
            cold_req = _is_cold_chain(med)
            if cold_req and not h.is_cold_chain_hub:
                continue  # Non-cold-chain node cannot share cold-chain biologics externally
            surplus_qty, lots = _compute_peer_transferable_surplus_for_medicine(
                db, donor_hospital=h, medicine=med, today=today, snapshot=hosp_snapshot
            )
            if surplus_qty > 0:
                shareable_items.append(
                    ShareableMedicineSurplus(
                        medicine_id=med.id,
                        ndc_code=med.ndc_code,
                        medicine_name=med.name,
                        strength=med.strength,
                        dosage_form=med.dosage_form,
                        category=med.therapeutic_class,
                        criticality=med.criticality,
                        storage_requirement=med.storage_requirement,
                        cold_chain_required=cold_req,
                        shareable_surplus_units=surplus_qty,
                        earliest_expiry_date=lots[0][1].expiry_date if lots else None,
                    )
                )

        shareable_items.sort(key=lambda s: -s.shareable_surplus_units)
        hosp_shareable_total = sum(s.shareable_surplus_units for s in shareable_items)

        if only_available and hosp_shareable_total == 0:
            continue

        total_shareable_network += hosp_shareable_total
        demo_acct = demo_by_hosp.get(h.id)

        nodes.append(
            NetworkHospitalDirectoryNode(
                id=h.id,
                code=h.code,
                name=h.name,
                tier=h.tier,
                city=h.city,
                state=h.state,
                region=h.region,
                latitude=h.latitude,
                longitude=h.longitude,
                bed_capacity=h.bed_capacity,
                is_cold_chain_hub=h.is_cold_chain_hub,
                is_active_hospital=is_self,
                distance_from_active_km=dist,
                estimated_transit_hours=eta_hrs,
                ambient_transport_cost_usd=amb_cost,
                cold_chain_transport_cost_usd=cold_cost,
                reliability_score_pct=rel_pct,
                completed_transfers_count=comp_cnt,
                inventory_last_updated_at=last_ts,
                freshness_label=freshness,
                shareable_medicines_count=len(shareable_items),
                total_shareable_surplus_units=hosp_shareable_total,
                shareable_medicines=shareable_items,
                demo_account_id=demo_acct.id if demo_acct else None,
                demo_account_name=demo_acct.full_name if demo_acct else None,
                demo_account_role=demo_acct.role if demo_acct else None,
            )
        )

    res = HospitalNetworkDirectoryResponse(
        active_hospital_code=active_hospital.code,
        active_hospital_name=active_hospital.name,
        total_hospitals=len(nodes),
        total_network_beds=sum(n.bed_capacity for n in nodes),
        cold_chain_hubs=sum(1 for n in nodes if n.is_cold_chain_hub),
        total_network_shareable_units=total_shareable_network,
        nodes=nodes,
    )
    cache_service.set_cached("network_directory", active_hospital.id, cache_key, res)
    return res


def build_exchange_plan_for_medicine(
    db: Session,
    *,
    active_hospital: Hospital,
    medicine: Medicine,
    internal_coverable_units: int,
    excluded_donor_hospital_ids: set[int] | None = None,
    override_deficit_units: int | None = None,
    peer_snapshots: dict[int, intra.HospitalForecastSnapshot] | None = None,
    reliability_map: dict[int, tuple[float, int]] | None = None,
) -> UnresolvedShortageExchangePlan | None:
    """
    Build a ranked, explainable external donor matching plan (supporting partial & multi-hospital
    split fulfilment) for an unresolved shortage after prioritizing feasible internal redistribution.
    """
    today = date.today()
    excluded = excluded_donor_hospital_ids or set()
    cold_req = _is_cold_chain(medicine)

    rec_fc, rec_conf_safety = _compute_hospital_medicine_forecast(
        db, hospital=active_hospital, medicine=medicine, today=today
    )
    target_buffer = math.ceil(rec_fc.projected_horizon_demand) + max(
        rec_conf_safety, rec_fc.calculated_safety_stock
    )
    net_usable = (
        rec_fc.current_usable_stock
        + rec_fc.confirmed_incoming_units
        - rec_fc.expiring_within_horizon_units
    )
    total_deficit = (
        override_deficit_units
        if override_deficit_units is not None
        else max(0, target_buffer - net_usable)
    )

    if override_deficit_units is None:
        is_shortage = (
            rec_fc.stockout_within_horizon
            or rec_fc.urgency_score >= 35
            or (total_deficit >= 6 and net_usable < max(rec_conf_safety, rec_fc.calculated_safety_stock))
        )
        if not is_shortage or total_deficit < 5:
            return None

    # Prioritize feasible internal redistribution FIRST
    unresolved_deficit = (
        override_deficit_units
        if override_deficit_units is not None
        else max(0, total_deficit - internal_coverable_units)
    )

    peers = (
        db.query(Hospital)
        .filter(Hospital.id != active_hospital.id)
        .order_by(Hospital.id.asc())
        .all()
    )

    eligible_proposals: list[ExternalDonorProposal] = []
    rejected_explanations: list[RejectedDonorExplanation] = []

    for peer in peers:
        dist = haversine_km(active_hospital.latitude, active_hospital.longitude, peer.latitude, peer.longitude)
        eta_hrs = estimate_transit_hours(dist, cold_chain=cold_req)
        cost_usd = estimate_transport_cost_usd(dist, cold_chain=cold_req)

        if peer.id in excluded:
            rejected_explanations.append(
                RejectedDonorExplanation(
                    hospital_id=peer.id,
                    hospital_code=peer.code,
                    hospital_name=peer.name,
                    city=peer.city,
                    distance_km=dist,
                    reason_code="PREVIOUSLY_REJECTED",
                    explanation="Excluded during automatic rematch because this donor previously rejected the request.",
                )
            )
            continue

        # 1. Cold-chain validation
        if cold_req and not peer.is_cold_chain_hub:
            rejected_explanations.append(
                RejectedDonorExplanation(
                    hospital_id=peer.id,
                    hospital_code=peer.code,
                    hospital_name=peer.name,
                    city=peer.city,
                    distance_km=dist,
                    reason_code="COLD_CHAIN_INCOMPATIBLE",
                    explanation=f"{peer.code} is not a certified cold-chain hub required for {medicine.storage_requirement.replace('_', ' ')} transport.",
                )
            )
            continue

        # 2. Transport time validation vs urgency / stockout window
        max_transit_hrs = 12.0 if medicine.criticality == "CRITICAL" else 24.0
        if eta_hrs > max_transit_hrs:
            rejected_explanations.append(
                RejectedDonorExplanation(
                    hospital_id=peer.id,
                    hospital_code=peer.code,
                    hospital_name=peer.name,
                    city=peer.city,
                    distance_km=dist,
                    reason_code="TRANSIT_TOO_SLOW",
                    explanation=f"Estimated transit ({eta_hrs}h) exceeds maximum {max_transit_hrs:.0f}h window for {medicine.criticality} medicines.",
                )
            )
            continue

        # 3. Protected transferable surplus check (reuses intra-hospital donor protection!)
        surplus_total, lots = _compute_peer_transferable_surplus_for_medicine(
            db,
            donor_hospital=peer,
            medicine=medicine,
            today=today,
            snapshot=peer_snapshots.get(peer.id) if peer_snapshots else None,
        )
        if surplus_total <= 0 or not lots:
            rejected_explanations.append(
                RejectedDonorExplanation(
                    hospital_id=peer.id,
                    hospital_code=peer.code,
                    hospital_name=peer.name,
                    city=peer.city,
                    distance_km=dist,
                    reason_code="NO_PROTECTED_SURPLUS",
                    explanation="No transferable surplus remains after protecting peer forecast demand, safety stock, emergency reserves, and reservations.",
                )
            )
            continue

        # 4. Select best FEFO lot surviving transit + safe recipient consumption
        transit_days = math.ceil(eta_hrs / 24.0)
        chosen = None
        expiry_rejected = False
        for dept, batch, safe_qty, prot in lots:
            days_left = (batch.expiry_date - today).days
            post_transit_days = days_left - transit_days
            if post_transit_days < 3:
                expiry_rejected = True
                continue

            is_near_expiry = days_left <= 45
            if is_near_expiry and rec_fc.forecast_daily_avg > 0:
                safe_cap = math.floor(rec_fc.forecast_daily_avg * max(0, post_transit_days - 2))
                if safe_cap <= 0:
                    expiry_rejected = True
                    continue
                usable_from_lot = min(safe_qty, safe_cap)
            else:
                usable_from_lot = safe_qty

            if usable_from_lot > 0:
                chosen = (dept, batch, usable_from_lot, days_left, is_near_expiry, prot)
                break

        if chosen is None:
            rejected_explanations.append(
                RejectedDonorExplanation(
                    hospital_id=peer.id,
                    hospital_code=peer.code,
                    hospital_name=peer.name,
                    city=peer.city,
                    distance_km=dist,
                    reason_code="EXPIRY_INCOMPATIBLE",
                    explanation=(
                        "Available surplus batches cannot survive courier transit plus safe recipient consumption before expiry."
                        if expiry_rejected
                        else "No eligible FEFO batches available."
                    ),
                )
            )
            continue

        dept, batch, usable_lot_qty, days_left, is_near_expiry, prot = chosen
        if reliability_map is not None:
            rel_pct, _ = reliability_map.get(peer.id, (93.8, 0))
        else:
            rel_pct, _ = _compute_hospital_reliability(db, peer.id)

        # Multi-factor ranking reusing exact optimization dimensions
        need_denom = max(unresolved_deficit, 1)
        surplus_pts = round(min(1.0, usable_lot_qty / need_denom) * 30.0, 1)
        urgency_pts = round((rec_fc.urgency_score / 100.0) * 20.0, 1)
        expiry_pts = (
            round(min(18.0, 9.0 + ((45 - days_left) / 42.0) * 9.0), 1) if is_near_expiry else 0.0
        )
        transit_pts = round(max(2.0, (1.0 - min(eta_hrs, 12.0) / 14.0) * 14.0), 1)
        safety_rel_pts = round(((rel_pct - 70.0) / 30.0) * 10.0 + min(8.0, (surplus_total / max(need_denom, 1)) * 8.0), 1)
        match_score = round(min(100.0, surplus_pts + urgency_pts + expiry_pts + transit_pts + safety_rel_pts), 1)

        sel_reason = (
            f"FEFO expiry rescue ({days_left}d left) with {usable_lot_qty} safe surplus units · "
            f"{dist} km (~{eta_hrs}h, ${cost_usd:.0f}) · {rel_pct}% reliability"
            if is_near_expiry
            else f"{usable_lot_qty} protected surplus units · {dist} km (~{eta_hrs}h, ${cost_usd:.0f}) · {rel_pct}% reliability"
        )

        eligible_proposals.append(
            ExternalDonorProposal(
                source_hospital_id=peer.id,
                source_hospital_code=peer.code,
                source_hospital_name=peer.name,
                source_city=peer.city,
                source_department_id=dept.id,
                source_department_code=dept.code,
                batch_id=batch.id,
                batch_number=batch.batch_number,
                donor_expiry_date=batch.expiry_date,
                days_until_expiry=days_left,
                transferable_surplus_units=surplus_total,
                allocated_units=usable_lot_qty,
                distance_km=dist,
                estimated_transit_hours=eta_hrs,
                transport_cost_usd=cost_usd,
                cold_chain_required=cold_req,
                cold_chain_compatible=True,
                expiry_rescue_flag=is_near_expiry,
                hospital_reliability_pct=rel_pct,
                match_score=match_score,
                score_breakdown={
                    "transferable_surplus": surplus_pts,
                    "recipient_urgency": urgency_pts,
                    "expiry_rescue": expiry_pts,
                    "transport_time": transit_pts,
                    "reliability_and_safety": safety_rel_pts,
                },
                selection_reason=sel_reason,
            )
        )

    eligible_proposals.sort(key=lambda p: (-p.match_score, p.estimated_transit_hours))

    # Allocate across top ranked donors (multi-hospital split fulfilment when needed)
    selected_donors: list[ExternalDonorProposal] = []
    remaining_need = unresolved_deficit
    for prop in eligible_proposals:
        if remaining_need <= 0:
            rejected_explanations.append(
                RejectedDonorExplanation(
                    hospital_id=prop.source_hospital_id,
                    hospital_code=prop.source_hospital_code,
                    hospital_name=prop.source_hospital_name,
                    city=prop.source_city,
                    distance_km=prop.distance_km,
                    reason_code="HIGHER_RANKED_DONOR_SUFFICIENT",
                    explanation=f"Eligible ({prop.transferable_surplus_units} surplus, score {prop.match_score}/100) but higher-ranked closer donor(s) already covered the deficit.",
                )
            )
            continue
        take = min(remaining_need, prop.allocated_units)
        if take <= 0:
            continue
        remaining_need -= take
        selected_donors.append(prop.model_copy(update={"allocated_units": take}))

    ext_coverable = sum(d.allocated_units for d in selected_donors)
    cov_pct = (
        100.0
        if unresolved_deficit == 0
        else round(min(100.0, (ext_coverable / max(unresolved_deficit, 1)) * 100.0), 1)
    )
    if internal_coverable_units > 0 and unresolved_deficit == 0:
        priority_note = f"Fully resolvable via intra-hospital redistribution ({internal_coverable_units} units) — prioritize Internal Transfers before external exchange."
    elif internal_coverable_units > 0:
        priority_note = f"Prioritize {internal_coverable_units} internal units first; {unresolved_deficit} units remain unresolved and require external donors."
    else:
        priority_note = "No safe intra-hospital surplus available — external network exchange recommended."

    return UnresolvedShortageExchangePlan(
        id=f"explan-{medicine.id}",
        medicine_id=medicine.id,
        ndc_code=medicine.ndc_code,
        medicine_name=medicine.name,
        strength=medicine.strength,
        dosage_form=medicine.dosage_form,
        criticality=medicine.criticality,
        storage_requirement=medicine.storage_requirement,
        cold_chain_required=cold_req,
        active_hospital_usable_stock=rec_fc.current_usable_stock,
        active_hospital_days_of_supply=rec_fc.days_of_usable_supply,
        predicted_stockout_date=rec_fc.predicted_stockout_date,
        urgency_score=rec_fc.urgency_score,
        total_hospital_deficit_units=total_deficit,
        internal_redistribution_coverable_units=internal_coverable_units,
        unresolved_external_deficit_units=unresolved_deficit,
        external_coverable_units=ext_coverable,
        coverage_pct=cov_pct,
        requires_split_fulfilment=len(selected_donors) > 1,
        internal_priority_note=priority_note,
        selected_donors=selected_donors,
        rejected_donors=rejected_explanations,
    )


def get_smart_medicine_exchange(
    db: Session,
    *,
    active_hospital: Hospital,
    only_unresolved: bool = False,
) -> SmartMedicineExchangeResponse:
    """
    Find external donors for unresolved shortages AFTER checking feasible internal redistribution first.
    Excludes donors that recently rejected an active shortage request for the same medicine.
    """
    cached = cache_service.get_cached("medicine_exchange", active_hospital.id, only_unresolved)
    if cached is not None:
        return cached

    # Step 1: Run intra-hospital redistribution engine FIRST
    intra_recs = intra.generate_redistribution_recommendations(db, active_hospital)
    internal_by_med: dict[int, int] = defaultdict(int)
    for r in intra_recs:
        internal_by_med[r.medicine_id] += r.total_coverable_internally

    # Track recently rejected external donor hospitals per medicine (last 7 days) for automatic rematch exclusion
    recent_cutoff = datetime.now(timezone.utc) - timedelta(days=7)
    rejected_by_med: dict[int, set[int]] = defaultdict(set)
    for tr in (
        db.query(TransferRequest)
        .filter(
            TransferRequest.destination_hospital_id == active_hospital.id,
            TransferRequest.status == "REJECTED",
            TransferRequest.updated_at >= recent_cutoff,
        )
        .all()
    ):
        rejected_by_med[tr.medicine_id].add(tr.source_hospital_id)

    medicines = db.query(Medicine).order_by(Medicine.id.asc()).all()
    today = date.today()
    peer_hospitals = (
        db.query(Hospital)
        .filter(Hospital.id != active_hospital.id)
        .order_by(Hospital.id.asc())
        .all()
    )
    peer_snapshots = {
        p.id: intra.load_hospital_forecast_snapshot(db, p.id, today)
        for p in peer_hospitals
    }
    reliability_map = _get_all_hospital_reliabilities(db)
    plans: list[UnresolvedShortageExchangePlan] = []
    internally_resolvable_first = 0

    for med in medicines:
        int_cov = internal_by_med.get(med.id, 0)
        plan = build_exchange_plan_for_medicine(
            db,
            active_hospital=active_hospital,
            medicine=med,
            internal_coverable_units=int_cov,
            excluded_donor_hospital_ids=rejected_by_med.get(med.id, set()),
            peer_snapshots=peer_snapshots,
            reliability_map=reliability_map,
        )
        if plan is None:
            continue
        if plan.internal_redistribution_coverable_units > 0 and plan.unresolved_external_deficit_units == 0:
            internally_resolvable_first += 1
            if only_unresolved:
                continue
        plans.append(plan)

    plans.sort(
        key=lambda p: (
            -(1 if p.unresolved_external_deficit_units > 0 else 0),
            -p.urgency_score,
            -p.external_coverable_units,
        )
    )

    res = SmartMedicineExchangeResponse(
        hospital_code=active_hospital.code,
        hospital_name=active_hospital.name,
        unresolved_shortages_count=sum(1 for p in plans if p.unresolved_external_deficit_units > 0),
        internally_resolvable_first_count=internally_resolvable_first,
        external_matched_plans_count=sum(1 for p in plans if len(p.selected_donors) > 0),
        split_fulfilment_plans_count=sum(1 for p in plans if p.requires_split_fulfilment),
        total_external_coverable_units=sum(p.external_coverable_units for p in plans),
        plans=plans,
    )
    cache_service.set_cached("medicine_exchange", active_hospital.id, only_unresolved, res)
    return res


# =============================================================================
# INTER-HOSPITAL TRANSFER REQUEST LIFECYCLE (ATOMIC + HOSPITAL-SCOPED RBAC)
# =============================================================================

def _serialize_external_transfer(tr: TransferRequest, active_hospital_id: int) -> ExternalTransferRead:
    is_donor = tr.source_hospital_id == active_hospital_id
    is_recipient = tr.destination_hospital_id == active_hospital_id
    return ExternalTransferRead(
        id=tr.id,
        transfer_code=tr.transfer_code,
        parent_request_group=tr.parent_request_group,
        rematch_parent_id=tr.rematch_parent_id,
        source_hospital_id=tr.source_hospital_id,
        source_hospital_code=tr.source_hospital.code,
        source_hospital_name=tr.source_hospital.name,
        destination_hospital_id=tr.destination_hospital_id,
        destination_hospital_code=tr.destination_hospital.code,
        destination_hospital_name=tr.destination_hospital.name,
        source_department_code=tr.source_department.code if tr.source_department else None,
        destination_department_code=tr.destination_department.code if tr.destination_department else None,
        direction_for_active_hospital="OUTBOUND" if is_donor else "INBOUND",
        medicine_id=tr.medicine_id,
        medicine_name=tr.medicine.name,
        strength=tr.medicine.strength,
        dosage_form=tr.medicine.dosage_form,
        ndc_code=tr.medicine.ndc_code,
        criticality=tr.medicine.criticality,
        batch_id=tr.batch_id,
        batch_number=tr.batch.batch_number if tr.batch else None,
        recipient_batch_id=tr.recipient_batch_id,
        quantity_requested=tr.quantity_requested,
        quantity_approved=tr.quantity_approved,
        quantity_reserved=tr.quantity_reserved,
        quantity_dispatched=tr.quantity_dispatched,
        quantity_received=tr.quantity_received,
        status=tr.status,
        urgency=tr.urgency,
        distance_km=tr.distance_km,
        estimated_transit_hours=tr.estimated_transit_hours,
        transport_cost_usd=tr.transport_cost_usd,
        cold_chain_required=tr.cold_chain_required,
        donor_expiry_date=tr.donor_expiry_date,
        requested_by_email=tr.requested_by_email,
        approved_by_email=tr.approved_by_email,
        dispatched_by_email=tr.dispatched_by_email,
        received_by_email=tr.received_by_email,
        requested_at=tr.requested_at,
        updated_at=tr.updated_at,
        reason=tr.reason,
        rejection_reason=tr.rejection_reason,
        status_history=intra._parse_history(tr.status_history_json),
        can_approve_or_dispatch=is_donor,
        can_receive_or_complete=is_recipient,
    )


def _load_external_transfer_or_404(db: Session, transfer_id: int) -> TransferRequest:
    tr = (
        db.query(TransferRequest)
        .options(
            joinedload(TransferRequest.source_hospital),
            joinedload(TransferRequest.destination_hospital),
            joinedload(TransferRequest.source_department),
            joinedload(TransferRequest.destination_department),
            joinedload(TransferRequest.medicine),
            joinedload(TransferRequest.batch),
        )
        .filter(TransferRequest.id == transfer_id)
        .first()
    )
    if not tr:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Inter-hospital transfer request not found.",
        )
    return tr


def list_external_transfers(
    db: Session,
    *,
    active_hospital: Hospital,
    direction: str | None = None,
    status_filter: str | None = None,
) -> list[ExternalTransferRead]:
    active_id = active_hospital.id
    query = (
        db.query(TransferRequest)
        .options(
            joinedload(TransferRequest.source_hospital),
            joinedload(TransferRequest.destination_hospital),
            joinedload(TransferRequest.source_department),
            joinedload(TransferRequest.destination_department),
            joinedload(TransferRequest.medicine),
            joinedload(TransferRequest.batch),
        )
    )
    if direction and direction.upper() == "INCOMING":
        # Requests arriving at our hospital to supply our surplus (we are the donor!)
        query = query.filter(TransferRequest.source_hospital_id == active_id)
    elif direction and direction.upper() == "OUTGOING":
        # Requests we sent out to peer hospitals for stock we need (we are the requester!)
        query = query.filter(TransferRequest.destination_hospital_id == active_id)
    else:
        query = query.filter(
            or_(
                TransferRequest.source_hospital_id == active_id,
                TransferRequest.destination_hospital_id == active_id,
            )
        )

    if status_filter:
        query = query.filter(TransferRequest.status == status_filter.upper())

    rows = query.order_by(TransferRequest.updated_at.desc(), TransferRequest.id.desc()).all()
    return [_serialize_external_transfer(tr, active_id) for tr in rows]


def _build_external_forecast_impact(
    db: Session, tr: TransferRequest
) -> ExternalForecastImpact:
    today = date.today()
    src_fc, _ = _compute_hospital_medicine_forecast(
        db, hospital=tr.source_hospital, medicine=tr.medicine, today=today
    )
    dst_fc, _ = _compute_hospital_medicine_forecast(
        db, hospital=tr.destination_hospital, medicine=tr.medicine, today=today
    )
    return ExternalForecastImpact(
        source_hospital_code=tr.source_hospital.code,
        source_usable_stock=src_fc.current_usable_stock,
        source_days_of_supply=src_fc.days_of_usable_supply,
        source_stockout_within_horizon=src_fc.stockout_within_horizon,
        destination_hospital_code=tr.destination_hospital.code,
        destination_usable_stock=dst_fc.current_usable_stock,
        destination_days_of_supply=dst_fc.days_of_usable_supply,
        destination_urgency_score=dst_fc.urgency_score,
        destination_stockout_within_horizon=dst_fc.stockout_within_horizon,
    )


def _validate_external_donor_leg(
    db: Session,
    *,
    source_hospital: Hospital,
    destination_hospital: Hospital,
    medicine: Medicine,
    qty: int,
    batch_id: int | None,
    exclude_external_transfer_id: int | None = None,
) -> tuple[Department, InventoryBatch, float, float, float]:
    """
    Validate cold-chain compatibility, transit time, exact medicine/strength/dosage form,
    donor surplus protection, and unreserved FEFO batch availability.
    """
    if source_hospital.id == destination_hospital.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Inter-hospital transfer requires two different hospitals. Use Internal Transfers for same-hospital moves.",
        )

    cold_req = _is_cold_chain(medicine)
    if cold_req and not source_hospital.is_cold_chain_hub:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cold-chain incompatibility: {source_hospital.code} is not a certified cold-chain hub for {medicine.name}.",
        )

    dist = haversine_km(
        source_hospital.latitude,
        source_hospital.longitude,
        destination_hospital.latitude,
        destination_hospital.longitude,
    )
    eta_hrs = estimate_transit_hours(dist, cold_chain=cold_req)
    cost_usd = estimate_transport_cost_usd(dist, cold_chain=cold_req)
    max_hrs = 12.0 if medicine.criticality == "CRITICAL" else 24.0
    if eta_hrs > max_hrs:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Transit time ({eta_hrs}h) exceeds maximum {max_hrs:.0f}h window for {medicine.criticality} medicines.",
        )

    today = date.today()
    surplus_total, lots = _compute_peer_transferable_surplus_for_medicine(
        db,
        donor_hospital=source_hospital,
        medicine=medicine,
        today=today,
        exclude_external_transfer_id=exclude_external_transfer_id,
    )
    if qty > surplus_total:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Donor shortage prevented: {source_hospital.code} has only {surplus_total} "
                f"protected transferable surplus unit(s) for {medicine.name}."
            ),
        )

    selected_entry = None
    if batch_id is not None:
        for entry in lots:
            if entry[1].id == batch_id:
                selected_entry = entry
                break
        if selected_entry is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Selected donor batch is no longer eligible, does not match medicine identity, or is already reserved.",
            )
        if qty > selected_entry[2]:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Double-allocation or donor-shortage prevented: batch {selected_entry[1].batch_number} "
                    f"can safely allocate at most {selected_entry[2]} unreserved unit(s) (requested {qty})."
                ),
            )
    else:
        for entry in lots:
            if entry[2] >= qty:
                selected_entry = entry
                break
        if selected_entry is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"No single FEFO batch at {source_hospital.code} holds {qty} safe unreserved units.",
            )

    dept, batch, _, _ = selected_entry
    days_left = (batch.expiry_date - today).days
    if days_left - math.ceil(eta_hrs / 24.0) < 3:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Batch {batch.batch_number} expiry ({batch.expiry_date}) is too short for {eta_hrs}h transport.",
        )
    return dept, batch, dist, eta_hrs, cost_usd


def create_external_transfer(
    db: Session,
    *,
    active_hospital: Hospital,
    actor_email: str,
    actor_role: str,
    payload: ExternalTransferCreateRequest,
    parent_request_group: str | None = None,
    commit: bool = True,
) -> ExternalTransferRead:
    source_hosp = db.get(Hospital, payload.source_hospital_id)
    if not source_hosp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Donor hospital not found.")
    med = db.get(Medicine, payload.medicine_id)
    if not med:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Medicine not found.")

    src_dept, batch, dist, eta_hrs, cost_usd = _validate_external_donor_leg(
        db,
        source_hospital=source_hosp,
        destination_hospital=active_hospital,
        medicine=med,
        qty=payload.quantity_requested,
        batch_id=payload.batch_id,
    )

    dest_pharm = (
        db.query(Department)
        .filter(Department.hospital_id == active_hospital.id, Department.code == "PHARM")
        .first()
    )

    now = datetime.now(timezone.utc)
    code = f"XTRF-{active_hospital.code[-2:]}-{uuid.uuid4().hex[:6].upper()}"
    history = intra._append_history(
        "[]",
        new_status="REQUESTED",
        actor_email=actor_email,
        actor_role=actor_role,
        note=(
            f"Requested {payload.quantity_requested} units of {med.name} ({med.strength}) from "
            f"{source_hosp.code} ({dist} km, ~{eta_hrs}h, ${cost_usd:.0f})."
        ),
    )

    tr = TransferRequest(
        transfer_code=code,
        parent_request_group=parent_request_group,
        rematch_parent_id=payload.rematch_parent_id,
        source_hospital_id=source_hosp.id,
        destination_hospital_id=active_hospital.id,
        source_department_id=src_dept.id,
        destination_department_id=dest_pharm.id if dest_pharm else None,
        medicine_id=med.id,
        batch_id=batch.id,
        quantity_requested=payload.quantity_requested,
        quantity_approved=0,
        quantity_reserved=0,
        quantity_dispatched=0,
        quantity_received=0,
        status="REQUESTED",
        urgency=payload.urgency.upper(),
        distance_km=dist,
        estimated_transit_hours=eta_hrs,
        transport_cost_usd=cost_usd,
        cold_chain_required=_is_cold_chain(med),
        donor_expiry_date=batch.expiry_date,
        requested_by_email=actor_email,
        requested_at=now,
        updated_at=now,
        reason=payload.reason.strip(),
        status_history_json=history,
    )
    db.add(tr)
    db.flush()

    db.add(
        AuditLog(
            hospital_id=active_hospital.id,
            actor_email=actor_email,
            actor_role=actor_role,
            action="EXTERNAL_TRANSFER_REQUESTED",
            resource_type="transfer_request",
            resource_id=tr.transfer_code,
            status="SUCCESS",
            details=(
                f"Requested {payload.quantity_requested} units of {med.name} from "
                f"{source_hosp.code} -> {active_hospital.code}."
            ),
            created_at=now,
        )
    )
    if commit:
        db.commit()
        cache_service.invalidate_all()

    loaded = _load_external_transfer_or_404(db, tr.id)
    return _serialize_external_transfer(loaded, active_hospital.id)


def create_split_external_transfers(
    db: Session,
    *,
    active_hospital: Hospital,
    actor_email: str,
    actor_role: str,
    payload: ExternalSplitTransferCreateRequest,
) -> list[ExternalTransferRead]:
    """Atomically create multi-hospital split-fulfilment proposals requiring human donor approval."""
    group_code = f"XSPLIT-{uuid.uuid4().hex[:6].upper()}"
    created: list[ExternalTransferRead] = []
    try:
        for leg in payload.allocations:
            item = create_external_transfer(
                db,
                active_hospital=active_hospital,
                actor_email=actor_email,
                actor_role=actor_role,
                payload=ExternalTransferCreateRequest(
                    source_hospital_id=leg.source_hospital_id,
                    medicine_id=payload.medicine_id,
                    batch_id=leg.batch_id,
                    quantity_requested=leg.quantity_requested,
                    urgency=payload.urgency,
                    reason=payload.reason,
                    rematch_parent_id=payload.rematch_parent_id,
                ),
                parent_request_group=group_code,
                commit=False,
            )
            created.append(item)
        db.commit()
        cache_service.invalidate_all()
    except (SQLAlchemyError, HTTPException):
        db.rollback()
        raise
    return created


def approve_external_transfer(
    db: Session,
    *,
    active_hospital: Hospital,
    transfer_id: int,
    actor_email: str,
    actor_role: str,
    payload: ExternalApproveRequest,
) -> ExternalTransferActionResponse:
    """Only the SOURCE (donor) hospital may approve (full or partial) and reserve its stock."""
    tr = _load_external_transfer_or_404(db, transfer_id)
    if tr.source_hospital_id != active_hospital.id:
        db.add(
            AuditLog(
                hospital_id=active_hospital.id,
                actor_email=actor_email,
                actor_role=actor_role,
                action="EXTERNAL_TRANSFER_APPROVE_DENIED",
                resource_type="transfer_request",
                resource_id=tr.transfer_code,
                status="DENIED",
                details=f"Hospital {active_hospital.code} attempted to approve transfer owned by donor {tr.source_hospital.code}.",
                created_at=datetime.now(timezone.utc),
            )
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Hospital-scoped authorization: only donor hospital {tr.source_hospital.code} may approve this request.",
        )

    if tr.status not in {"REQUESTED", "PENDING_APPROVAL"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot approve transfer in status '{tr.status}'. Must be REQUESTED.",
        )
    claim_status_transition(db, TransferRequest, tr.id, {"REQUESTED", "PENDING_APPROVAL"}, "APPROVED")

    approve_qty = payload.quantity_approved if payload.quantity_approved is not None else tr.quantity_requested
    if approve_qty > tr.quantity_requested:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Approved quantity ({approve_qty}) cannot exceed requested quantity ({tr.quantity_requested}).",
        )

    # Atomic re-validation of unreserved FEFO batch & donor surplus protection
    src_dept, batch, _, _, _ = _validate_external_donor_leg(
        db,
        source_hospital=tr.source_hospital,
        destination_hospital=tr.destination_hospital,
        medicine=tr.medicine,
        qty=approve_qty,
        batch_id=tr.batch_id,
        exclude_external_transfer_id=tr.id,
    )

    now = datetime.now(timezone.utc)
    partial_tag = " (partial approval)" if approve_qty < tr.quantity_requested else ""
    note = payload.note or f"Donor {tr.source_hospital.code} approved & reserved {approve_qty} unit(s){partial_tag} on batch {batch.batch_number}."

    tr.source_department_id = src_dept.id
    tr.batch_id = batch.id
    tr.donor_expiry_date = batch.expiry_date
    tr.quantity_approved = approve_qty
    tr.quantity_reserved = approve_qty
    tr.status = "APPROVED"
    tr.approved_by_email = actor_email
    tr.updated_at = now
    tr.status_history_json = intra._append_history(
        tr.status_history_json,
        new_status="APPROVED",
        actor_email=actor_email,
        actor_role=actor_role,
        note=note,
    )

    db.add(
        AuditLog(
            hospital_id=active_hospital.id,
            actor_email=actor_email,
            actor_role=actor_role,
            action="EXTERNAL_TRANSFER_APPROVED",
            resource_type="transfer_request",
            resource_id=tr.transfer_code,
            status="SUCCESS",
            details=f"Approved & reserved {approve_qty}/{tr.quantity_requested} units on {batch.batch_number} for {tr.destination_hospital.code}.",
            created_at=now,
        )
    )
    db.commit()
    cache_service.invalidate_all()

    refreshed = _load_external_transfer_or_404(db, tr.id)
    return ExternalTransferActionResponse(
        transfer=_serialize_external_transfer(refreshed, active_hospital.id),
        forecast_impact=_build_external_forecast_impact(db, refreshed),
    )


def reject_external_transfer(
    db: Session,
    *,
    active_hospital: Hospital,
    transfer_id: int,
    actor_email: str,
    actor_role: str,
    payload: ExternalRejectRequest,
) -> ExternalTransferActionResponse:
    """
    Donor (or requester cancelling REQUESTED) rejects transfer, releases reservations,
    and AUTOMATICALLY runs rematch calculation excluding all rejected donor hospitals.
    """
    tr = _load_external_transfer_or_404(db, transfer_id)
    if tr.source_hospital_id != active_hospital.id and not (
        tr.destination_hospital_id == active_hospital.id and tr.status in {"REQUESTED", "PENDING_APPROVAL"}
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the donor hospital (or requester before approval) may reject/cancel this transfer.",
        )

    if tr.status not in {"REQUESTED", "PENDING_APPROVAL", "APPROVED"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot reject transfer in status '{tr.status}'.",
        )
    claim_status_transition(
        db, TransferRequest, tr.id, {"REQUESTED", "PENDING_APPROVAL", "APPROVED"}, "REJECTED"
    )

    now = datetime.now(timezone.utc)
    released = tr.quantity_reserved
    tr.quantity_reserved = 0
    tr.status = "REJECTED"
    tr.rejection_reason = payload.rejection_reason.strip()
    tr.updated_at = now
    tr.status_history_json = intra._append_history(
        tr.status_history_json,
        new_status="REJECTED",
        actor_email=actor_email,
        actor_role=actor_role,
        note=(
            f"Rejected by {active_hospital.code}: {tr.rejection_reason}"
            + (f" (released {released} reserved units)" if released > 0 else "")
        ),
    )

    db.add(
        AuditLog(
            hospital_id=active_hospital.id,
            actor_email=actor_email,
            actor_role=actor_role,
            action="EXTERNAL_TRANSFER_REJECTED",
            resource_type="transfer_request",
            resource_id=tr.transfer_code,
            status="SUCCESS",
            details=f"Rejected {tr.transfer_code}: {tr.rejection_reason}. Triggered automatic rematch.",
            created_at=now,
        )
    )
    db.commit()
    cache_service.invalidate_all()

    refreshed = _load_external_transfer_or_404(db, tr.id)

    # Automatic Rematch: exclude all recently rejected donor hospitals for this destination & medicine
    rejected_donors = {
        row[0]
        for row in db.query(TransferRequest.source_hospital_id)
        .filter(
            TransferRequest.destination_hospital_id == refreshed.destination_hospital_id,
            TransferRequest.medicine_id == refreshed.medicine_id,
            TransferRequest.status == "REJECTED",
        )
        .all()
    }
    rejected_donors.add(refreshed.source_hospital_id)

    rematch_plan = build_exchange_plan_for_medicine(
        db,
        active_hospital=refreshed.destination_hospital,
        medicine=refreshed.medicine,
        internal_coverable_units=0,
        excluded_donor_hospital_ids=rejected_donors,
        override_deficit_units=refreshed.quantity_requested,
    )

    return ExternalTransferActionResponse(
        transfer=_serialize_external_transfer(refreshed, active_hospital.id),
        forecast_impact=_build_external_forecast_impact(db, refreshed),
        rematch_plan=rematch_plan,
    )


def submit_rematch_for_rejected_transfer(
    db: Session,
    *,
    active_hospital: Hospital,
    transfer_id: int,
    actor_email: str,
    actor_role: str,
) -> list[ExternalTransferRead]:
    """
    Requesting hospital approves submitting the automatically rematched replacement proposal(s)
    for a previously rejected transfer (maintaining human-in-the-loop approval).
    """
    tr = _load_external_transfer_or_404(db, transfer_id)
    if tr.destination_hospital_id != active_hospital.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Only requesting hospital {tr.destination_hospital.code} may submit a rematch request.",
        )
    if tr.status != "REJECTED":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Automatic rematch is only available for REJECTED transfers.",
        )

    rejected_donors = {
        row[0]
        for row in db.query(TransferRequest.source_hospital_id)
        .filter(
            TransferRequest.destination_hospital_id == active_hospital.id,
            TransferRequest.medicine_id == tr.medicine_id,
            TransferRequest.status == "REJECTED",
        )
        .all()
    }
    rematch_plan = build_exchange_plan_for_medicine(
        db,
        active_hospital=active_hospital,
        medicine=tr.medicine,
        internal_coverable_units=0,
        excluded_donor_hospital_ids=rejected_donors,
        override_deficit_units=tr.quantity_requested,
    )
    if not rematch_plan or not rematch_plan.selected_donors:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No alternative eligible external donor hospitals have safe surplus for rematch.",
        )

    from app.schemas.inter_hospital import ExternalSplitLeg

    return create_split_external_transfers(
        db,
        active_hospital=active_hospital,
        actor_email=actor_email,
        actor_role=actor_role,
        payload=ExternalSplitTransferCreateRequest(
            medicine_id=tr.medicine_id,
            allocations=[
                ExternalSplitLeg(
                    source_hospital_id=d.source_hospital_id,
                    batch_id=d.batch_id,
                    quantity_requested=d.allocated_units,
                )
                for d in rematch_plan.selected_donors
            ],
            urgency=tr.urgency,
            reason=f"Automatic rematch for rejected transfer {tr.transfer_code}: {tr.reason}",
            rematch_parent_id=tr.id,
        ),
    )


def dispatch_external_transfer(
    db: Session,
    *,
    active_hospital: Hospital,
    transfer_id: int,
    actor_email: str,
    actor_role: str,
    payload: ExternalDispatchRequest,
) -> ExternalTransferActionResponse:
    """Only donor hospital may dispatch; atomically deducts donor batch & releases reservation."""
    tr = _load_external_transfer_or_404(db, transfer_id)
    if tr.source_hospital_id != active_hospital.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Hospital-scoped authorization: only donor hospital {tr.source_hospital.code} may dispatch.",
        )
    if tr.status != "APPROVED":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot dispatch transfer in status '{tr.status}'. Must be APPROVED.",
        )
    claim_status_transition(db, TransferRequest, tr.id, {"APPROVED"}, "DISPATCHED")

    batch = tr.batch
    if not batch:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Transfer has no assigned donor batch.")
    dispatch_qty = tr.quantity_approved
    if batch.quantity_on_hand < dispatch_qty:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Donor batch {batch.batch_number} has only {batch.quantity_on_hand} units (negative stock prevented).",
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
    tr.status_history_json = intra._append_history(
        tr.status_history_json,
        new_status="DISPATCHED",
        actor_email=actor_email,
        actor_role=actor_role,
        note=(
            payload.note
            or f"Deducted {dispatch_qty} unit(s) from {tr.source_hospital.code} ({batch.batch_number}) and dispatched simulated courier (~{tr.estimated_transit_hours}h)."
        ),
    )

    db.add(
        AuditLog(
            hospital_id=active_hospital.id,
            actor_email=actor_email,
            actor_role=actor_role,
            action="EXTERNAL_TRANSFER_DISPATCHED",
            resource_type="transfer_request",
            resource_id=tr.transfer_code,
            status="SUCCESS",
            details=f"Dispatched {dispatch_qty} units from {tr.source_hospital.code} ({batch.batch_number}) to {tr.destination_hospital.code}.",
            created_at=now,
        )
    )
    db.commit()
    cache_service.invalidate_all()

    refreshed = _load_external_transfer_or_404(db, tr.id)
    return ExternalTransferActionResponse(
        transfer=_serialize_external_transfer(refreshed, active_hospital.id),
        forecast_impact=_build_external_forecast_impact(db, refreshed),
    )


def receive_external_transfer(
    db: Session,
    *,
    active_hospital: Hospital,
    transfer_id: int,
    actor_email: str,
    actor_role: str,
    payload: ExternalReceiveRequest,
) -> ExternalTransferActionResponse:
    """Only recipient hospital may confirm receipt; atomically credits recipient department inventory."""
    tr = _load_external_transfer_or_404(db, transfer_id)
    if tr.destination_hospital_id != active_hospital.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Hospital-scoped authorization: only recipient hospital {tr.destination_hospital.code} may confirm receipt.",
        )
    if tr.status not in {"DISPATCHED", "IN_TRANSIT"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot confirm receipt for transfer in status '{tr.status}'. Must be DISPATCHED.",
        )
    claim_status_transition(db, TransferRequest, tr.id, {"DISPATCHED", "IN_TRANSIT"}, "RECEIVED")

    max_recv = tr.quantity_dispatched if tr.quantity_dispatched > 0 else tr.quantity_requested
    recv_qty = payload.quantity_received if payload.quantity_received is not None else max_recv
    if recv_qty > max_recv:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Received quantity ({recv_qty}) cannot exceed dispatched quantity ({max_recv}).",
        )

    # Target department at recipient hospital (default Central Pharmacy)
    dest_dept = None
    if payload.destination_department_id is not None:
        dest_dept = (
            db.query(Department)
            .filter(
                Department.id == payload.destination_department_id,
                Department.hospital_id == active_hospital.id,
            )
            .first()
        )
    if dest_dept is None and tr.destination_department_id:
        dest_dept = db.get(Department, tr.destination_department_id)
    if dest_dept is None:
        dest_dept = (
            db.query(Department)
            .filter(Department.hospital_id == active_hospital.id, Department.code == "PHARM")
            .first()
            or db.query(Department).filter(Department.hospital_id == active_hospital.id).first()
        )
    if dest_dept is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Recipient hospital has no departments.")

    today = date.today()
    now = datetime.now(timezone.utc)
    donor_batch = tr.batch
    supplier_id = (
        donor_batch.supplier_id
        if donor_batch
        else (db.query(Supplier.id).order_by(Supplier.id.asc()).scalar() or 1)
    )
    expiry_date = (
        tr.donor_expiry_date
        or (donor_batch.expiry_date if donor_batch else today + timedelta(days=180))
    )
    mfg_date = (
        donor_batch.manufactured_date
        if donor_batch
        else expiry_date - timedelta(days=tr.medicine.shelf_life_days)
    )
    unit_cost = donor_batch.unit_cost_usd if donor_batch else tr.medicine.unit_cost_usd

    recip_policy = (
        db.query(DepartmentSafetyStock)
        .filter(
            DepartmentSafetyStock.department_id == dest_dept.id,
            DepartmentSafetyStock.medicine_id == tr.medicine_id,
        )
        .first()
    )
    if not recip_policy:
        recip_policy = DepartmentSafetyStock(
            hospital_id=active_hospital.id,
            department_id=dest_dept.id,
            medicine_id=tr.medicine_id,
            min_safety_stock=max(10, recv_qty),
            par_level=max(20, recv_qty * 2),
            updated_at=now,
        )
        db.add(recip_policy)
        db.flush()

    base_code = donor_batch.batch_number if donor_batch else tr.transfer_code
    recip_batch_num = f"X-{base_code[:24]}-{active_hospital.code[-2:]}-{tr.id}"
    recip_batch = InventoryBatch(
        hospital_id=active_hospital.id,
        department_id=dest_dept.id,
        medicine_id=tr.medicine_id,
        supplier_id=supplier_id,
        batch_number=recip_batch_num[:48],
        quantity_on_hand=recv_qty,
        initial_quantity=recv_qty,
        reorder_threshold=recip_policy.min_safety_stock,
        par_level=recip_policy.par_level,
        unit_cost_usd=unit_cost,
        manufactured_date=mfg_date,
        expiry_date=expiry_date,
        received_at=now,
        status=compute_batch_status(
            recv_qty, recip_policy.min_safety_stock, expiry_date, today
        ),
    )
    db.add(recip_batch)
    db.flush()

    tr.destination_department_id = dest_dept.id
    tr.recipient_batch_id = recip_batch.id
    tr.quantity_received = recv_qty
    tr.status = "RECEIVED"
    tr.received_by_email = actor_email
    tr.updated_at = now
    tr.status_history_json = intra._append_history(
        tr.status_history_json,
        new_status="RECEIVED",
        actor_email=actor_email,
        actor_role=actor_role,
        note=(
            payload.note
            or f"Confirmed receipt of {recv_qty} unit(s) into {active_hospital.code} {dest_dept.name} (batch {recip_batch.batch_number}, exp {expiry_date.isoformat()})."
        ),
    )

    db.add(
        AuditLog(
            hospital_id=active_hospital.id,
            actor_email=actor_email,
            actor_role=actor_role,
            action="EXTERNAL_TRANSFER_RECEIVED",
            resource_type="transfer_request",
            resource_id=tr.transfer_code,
            status="SUCCESS",
            details=f"Credited {recv_qty} units into {active_hospital.code} {dest_dept.code} ({recip_batch.batch_number}).",
            created_at=now,
        )
    )
    db.commit()
    cache_service.invalidate_all()

    refreshed = _load_external_transfer_or_404(db, tr.id)
    return ExternalTransferActionResponse(
        transfer=_serialize_external_transfer(refreshed, active_hospital.id),
        forecast_impact=_build_external_forecast_impact(db, refreshed),
    )


def complete_external_transfer(
    db: Session,
    *,
    active_hospital: Hospital,
    transfer_id: int,
    actor_email: str,
    actor_role: str,
    payload: ExternalCompleteRequest,
) -> ExternalTransferActionResponse:
    """Only recipient hospital may close out a RECEIVED transfer."""
    tr = _load_external_transfer_or_404(db, transfer_id)
    if tr.destination_hospital_id != active_hospital.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Hospital-scoped authorization: only recipient hospital {tr.destination_hospital.code} may complete this transfer.",
        )
    if tr.status != "RECEIVED":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot complete transfer in status '{tr.status}'. Must be RECEIVED.",
        )
    claim_status_transition(db, TransferRequest, tr.id, {"RECEIVED"}, "COMPLETED")

    now = datetime.now(timezone.utc)
    tr.status = "COMPLETED"
    tr.updated_at = now
    tr.status_history_json = intra._append_history(
        tr.status_history_json,
        new_status="COMPLETED",
        actor_email=actor_email,
        actor_role=actor_role,
        note=payload.note or f"Completed inter-hospital exchange ({tr.quantity_received} units reconciled & forecasts updated).",
    )

    db.add(
        AuditLog(
            hospital_id=active_hospital.id,
            actor_email=actor_email,
            actor_role=actor_role,
            action="EXTERNAL_TRANSFER_COMPLETED",
            resource_type="transfer_request",
            resource_id=tr.transfer_code,
            status="SUCCESS",
            details=f"Completed {tr.transfer_code} ({tr.quantity_received} units {tr.source_hospital.code} -> {tr.destination_hospital.code}).",
            created_at=now,
        )
    )
    db.commit()
    cache_service.invalidate_all()

    refreshed = _load_external_transfer_or_404(db, tr.id)
    return ExternalTransferActionResponse(
        transfer=_serialize_external_transfer(refreshed, active_hospital.id),
        forecast_impact=_build_external_forecast_impact(db, refreshed),
    )
