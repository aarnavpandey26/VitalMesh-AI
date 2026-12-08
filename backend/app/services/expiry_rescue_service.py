"""
VitalMesh AI — Phase 7: Predictive Medicine Expiry Rescue Engine.

Reuses existing forecasting (`forecasting.py`), intra-hospital protection (`redistribution_service.py`),
and inter-hospital transfer primitives (`inter_hospital_service.py`) without duplicating logic.

Key invariants:
- Batch-level FEFO competition simulation across all batches of (department, medicine) so earlier-expiring
  batches consume forecasted demand first and never overestimate consumption of later batches.
- Strict separation between ACTUAL WASTAGE (expiry_date <= today) and PREDICTED WASTAGE (expiry_date > today).
- Rescue matching searches intra-hospital sister departments FIRST, then external peer hospitals SECOND.
- Validates exact medicine identity, donor safety stock, recipient demand & existing earlier-expiring stock,
  transport time + shelf-life buffers, cold-chain compatibility, and excludes expired/unsuitable batches.
- Prevents duplicate allocation across rescue proposals for both donor batches and recipient absorption capacity.
"""

from __future__ import annotations

import math
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy.orm import Session, joinedload

from app.models import (
    AuditLog,
    Department,
    DepartmentSafetyStock,
    Hospital,
    InventoryBatch,
    Medicine,
    TransferRequest,
)
from app.schemas.expiry_rescue import (
    BatchExpiryRiskItem,
    DepartmentExpiryBreakdown,
    ExpiryTimelineBucket,
    OutboundExpiryRescueProposalRequest,
    PredictiveExpiryRescueResponse,
    RescueRecipientRecommendation,
)
from app.schemas.inter_hospital import ExternalTransferRead
from app.services import cache_service
from app.services import inter_hospital_service as inter
from app.services import redistribution_service as intra
from app.services.geo import estimate_transit_hours, estimate_transport_cost_usd, haversine_km


@dataclass(frozen=True)
class FefoBatchSimInput:
    batch_id: int
    expiry_date: date
    quantity: int


@dataclass(frozen=True)
class FefoBatchSimResult:
    batch_id: int
    days_until_expiry: int
    earlier_competing_batches_count: int
    earlier_competing_units: int
    forecast_consumption_before_expiry: int
    predicted_unused_at_expiry: int
    actual_expired_units: int


def simulate_fefo_batch_competition(
    *,
    batches: list[FefoBatchSimInput],
    daily_demand: float,
    today: date,
) -> dict[int, FefoBatchSimResult]:
    """
    Simulate deterministic FEFO (First Expiry, First Out) consumption across all competing batches
    of the same (department, medicine) simultaneously.

    Earlier-expiring batches absorb forecasted daily demand FIRST before later-expiring batches
    receive any consumption, preventing overestimation of consumption before expiry.
    """
    ordered = sorted(batches, key=lambda b: (b.expiry_date, b.batch_id))
    results: dict[int, FefoBatchSimResult] = {}

    non_expired = [b for b in ordered if (b.expiry_date - today).days > 0 and b.quantity > 0]
    expired_or_zero = [b for b in ordered if b not in non_expired]

    # Expired or zero batches: actual wastage only (0 predicted future wastage)
    for b in expired_or_zero:
        days_left = (b.expiry_date - today).days
        results[b.batch_id] = FefoBatchSimResult(
            batch_id=b.batch_id,
            days_until_expiry=days_left,
            earlier_competing_batches_count=0,
            earlier_competing_units=0,
            forecast_consumption_before_expiry=0,
            predicted_unused_at_expiry=0,
            actual_expired_units=b.quantity if days_left <= 0 else 0,
        )

    if not non_expired:
        return results

    # Track competing earlier non-expired batches for each batch
    earlier_counts: dict[int, int] = {}
    earlier_units: dict[int, int] = {}
    running_count = 0
    running_units = 0
    for b in non_expired:
        earlier_counts[b.batch_id] = running_count
        earlier_units[b.batch_id] = running_units
        running_count += 1
        running_units += b.quantity

    max_days = max((b.expiry_date - today).days for b in non_expired)
    # Cap simulation horizon at 365 days for performance; lots beyond 365d use analytical remainder
    sim_horizon = min(max_days, 365)

    remaining_qty: dict[int, float] = {b.batch_id: float(b.quantity) for b in non_expired}
    consumed_qty: dict[int, float] = {b.batch_id: 0.0 for b in non_expired}
    unused_at_expiry: dict[int, float] = {}
    exp_map: dict[int, date] = {b.batch_id: b.expiry_date for b in non_expired}
    eff_demand = max(0.0, float(daily_demand))

    for day_idx in range(1, sim_horizon + 1):
        sim_date = today + timedelta(days=day_idx)

        # 1. Expire any lots reaching expiry_date on or before sim_date
        for b in non_expired:
            bid = b.batch_id
            if bid in unused_at_expiry:
                continue
            if exp_map[bid] <= sim_date:
                unused_at_expiry[bid] = remaining_qty[bid]
                remaining_qty[bid] = 0.0

        # 2. Consume daily_demand strictly in FEFO order from non-expired lots
        need = eff_demand
        if need > 0:
            for b in non_expired:
                if need <= 1e-9:
                    break
                bid = b.batch_id
                if bid in unused_at_expiry or remaining_qty[bid] <= 1e-9:
                    continue
                take = min(remaining_qty[bid], need)
                remaining_qty[bid] -= take
                consumed_qty[bid] += take
                need -= take

    # Finalize any batches expiring beyond sim_horizon (365d)
    for b in non_expired:
        bid = b.batch_id
        days_left = (b.expiry_date - today).days
        if bid not in unused_at_expiry:
            extra_days = max(0, days_left - sim_horizon)
            extra_consumed = min(remaining_qty[bid], eff_demand * extra_days)
            consumed_qty[bid] += extra_consumed
            unused_at_expiry[bid] = max(0.0, remaining_qty[bid] - extra_consumed)

        pred_unused = int(round(unused_at_expiry[bid]))
        pred_consumed = max(0, b.quantity - pred_unused)

        results[bid] = FefoBatchSimResult(
            batch_id=bid,
            days_until_expiry=days_left,
            earlier_competing_batches_count=earlier_counts[bid],
            earlier_competing_units=earlier_units[bid],
            forecast_consumption_before_expiry=pred_consumed,
            predicted_unused_at_expiry=pred_unused,
            actual_expired_units=0,
        )

    return results


def compute_medicine_rescue_score(
    *,
    days_until_expiry: int,
    remaining_quantity: int,
    predicted_unused: int,
    predicted_value_at_risk_usd: float,
    recoverable_units: int,
    is_internal_rescue: bool,
) -> tuple[int, dict[str, float], str]:
    """
    Transparent Medicine Rescue Score (0–100) based on:
    - Urgency (0–40 pts)
    - Wastage impact (0–35 pts)
    - Feasible rescue potential (0–25 pts)
    Returns (score, breakdown, risk_tier).
    """
    if days_until_expiry <= 0:
        return (
            0,
            {"urgency": 0.0, "wastage_impact": 0.0, "rescue_potential": 0.0},
            "CRITICAL",
        )

    # 1. Expiry urgency (0–40)
    if days_until_expiry <= 7:
        urg_pts = 40.0
    elif days_until_expiry <= 15:
        urg_pts = 34.0
    elif days_until_expiry <= 30:
        urg_pts = 26.0
    elif days_until_expiry <= 60:
        urg_pts = 16.0
    elif days_until_expiry <= 90:
        urg_pts = 8.0
    else:
        urg_pts = 3.0

    # 2. Wastage impact (0–35): unused ratio (0–18) + financial exposure (0–17)
    unused_ratio = predicted_unused / max(remaining_quantity, 1)
    wastage_pts = round((unused_ratio * 18.0) + (min(1.0, predicted_value_at_risk_usd / 1500.0) * 17.0), 1)

    # 3. Feasible rescue potential (0–25)
    if predicted_unused > 0 and recoverable_units > 0:
        recovery_ratio = min(1.0, recoverable_units / predicted_unused)
        rescue_pts = round((recovery_ratio * 20.0) + (5.0 if is_internal_rescue else 2.0), 1)
    else:
        rescue_pts = 0.0

    total = max(0, min(100, round(urg_pts + wastage_pts + rescue_pts)))

    if (predicted_unused > 0 and days_until_expiry <= 15) or total >= 72:
        tier = "CRITICAL"
    elif (predicted_unused > 0 and days_until_expiry <= 30) or total >= 50:
        tier = "HIGH"
    elif (predicted_unused > 0 and days_until_expiry <= 60) or total >= 28:
        tier = "MODERATE"
    else:
        tier = "LOW"

    return (
        total,
        {
            "urgency": round(urg_pts, 1),
            "wastage_impact": wastage_pts,
            "rescue_potential": rescue_pts,
        },
        tier,
    )


def get_predictive_expiry_rescue(
    db: Session,
    *,
    active_hospital: Hospital,
    window_days: int = 90,
    risk_filter: str | None = None,
    search: str | None = None,
) -> PredictiveExpiryRescueResponse:
    """
    Evaluate all hospital batches expiring within `window_days` (including already expired lots)
    using batch-level FEFO competition simulation, donor safety validation, internal-first /
    external-second recipient matching, and duplicate-allocation prevention across proposals.
    """
    cache_key = (
        window_days,
        risk_filter.upper() if risk_filter else None,
        search.strip().lower() if search else None,
    )
    cached = cache_service.get_cached("expiry_rescue", active_hospital.id, cache_key)
    if cached is not None:
        return cached

    today = date.today()
    cutoff_date = today + timedelta(days=window_days)

    departments = (
        db.query(Department)
        .filter(Department.hospital_id == active_hospital.id)
        .order_by(Department.id.asc())
        .all()
    )
    dept_by_id = {d.id: d for d in departments}

    # Load ALL positive batches in active hospital (needed for accurate FEFO competition & donor safety!)
    all_hosp_batches = (
        db.query(InventoryBatch)
        .options(
            joinedload(InventoryBatch.department),
            joinedload(InventoryBatch.medicine),
            joinedload(InventoryBatch.supplier),
        )
        .filter(
            InventoryBatch.hospital_id == active_hospital.id,
            InventoryBatch.quantity_on_hand > 0,
        )
        .order_by(InventoryBatch.expiry_date.asc(), InventoryBatch.id.asc())
        .all()
    )

    reserved_by_batch = intra._get_active_reservations_by_batch(db, active_hospital.id)
    policies_by_dept_med = {
        (p.department_id, p.medicine_id): p.min_safety_stock
        for p in db.query(DepartmentSafetyStock)
        .filter(DepartmentSafetyStock.hospital_id == active_hospital.id)
        .all()
    }

    # Group all hospital batches by (dept_id, med_id)
    batches_by_dept_med: dict[tuple[int, int], list[InventoryBatch]] = defaultdict(list)
    for b in all_hosp_batches:
        batches_by_dept_med[(b.department_id, b.medicine_id)].append(b)

    # Identify batches inside lookahead window (or expired)
    window_batches = [b for b in all_hosp_batches if b.expiry_date <= cutoff_date]
    involved_med_ids = {b.medicine_id for b in window_batches}

    # Cache department-level forecasts for all involved medicines across active hospital's 6 departments
    hosp_snapshot = intra.load_hospital_forecast_snapshot(db, active_hospital.id, today)
    med_by_id = {b.medicine_id: b.medicine for b in window_batches}
    reliability_map = inter._get_all_hospital_reliabilities(db)
    dept_forecasts: dict[tuple[int, int], float] = {}
    for med_id in involved_med_ids:
        med = med_by_id.get(med_id)
        if not med:
            continue
        for dept in departments:
            fc, _, _ = intra._compute_department_forecast(
                db,
                hospital_id=active_hospital.id,
                department=dept,
                medicine=med,
                today=today,
                reserved_by_batch=reserved_by_batch,
                snapshot=hosp_snapshot,
            )
            dept_forecasts[(dept.id, med_id)] = fc.forecast_daily_avg

    # Run FEFO competition simulation per (department, medicine)
    sim_results: dict[int, FefoBatchSimResult] = {}
    for (did, mid), blist in batches_by_dept_med.items():
        if mid not in involved_med_ids:
            continue
        sim_inputs = [
            FefoBatchSimInput(
                batch_id=b.id,
                expiry_date=b.expiry_date,
                quantity=max(0, b.quantity_on_hand - reserved_by_batch.get(b.id, 0)),
            )
            for b in blist
        ]
        sim_map = simulate_fefo_batch_competition(
            batches=sim_inputs,
            daily_demand=dept_forecasts.get((did, mid), 0.0),
            today=today,
        )
        sim_results.update(sim_map)

    # Preload peer hospitals & their demand/batches for involved medicines (external rescue second)
    peer_hospitals = (
        db.query(Hospital)
        .filter(Hospital.id != active_hospital.id)
        .order_by(Hospital.id.asc())
        .all()
    )
    peer_forecasts: dict[tuple[int, int], float] = {}
    peer_batches_by_hosp_med: dict[tuple[int, int], list[InventoryBatch]] = defaultdict(list)
    if involved_med_ids:
        for b in (
            db.query(InventoryBatch)
            .filter(
                InventoryBatch.hospital_id != active_hospital.id,
                InventoryBatch.medicine_id.in_(involved_med_ids),
                InventoryBatch.quantity_on_hand > 0,
            )
            .all()
        ):
            peer_batches_by_hosp_med[(b.hospital_id, b.medicine_id)].append(b)

        for peer in peer_hospitals:
            for med_id in involved_med_ids:
                med = db.get(Medicine, med_id)
                if not med:
                    continue
                fc, _ = inter._compute_hospital_medicine_forecast(
                    db, hospital=peer, medicine=med, today=today
                )
                peer_forecasts[(peer.id, med_id)] = fc.forecast_daily_avg

    # Duplicate-allocation guards across rescue proposals in this run
    allocated_recipient_units: dict[tuple[str, int, int], int] = defaultdict(int)
    allocated_donor_dept_units: dict[tuple[int, int], int] = defaultdict(int)

    # Sort window batches by earliest expiry first so most urgent batches get priority on recipient capacity
    window_batches.sort(key=lambda b: (b.expiry_date, -b.quantity_on_hand))

    all_items: list[BatchExpiryRiskItem] = []

    for b in window_batches:
        sim = sim_results.get(b.id)
        if not sim:
            continue

        med = b.medicine
        dept = b.department
        days_left = sim.days_until_expiry
        reserved = reserved_by_batch.get(b.id, 0)
        unreserved = max(0, b.quantity_on_hand - reserved)
        cold_req = inter._is_cold_chain(med)

        actual_exp_units = b.quantity_on_hand if days_left <= 0 else 0
        pred_unused = sim.predicted_unused_at_expiry if days_left > 0 else 0
        actual_val = round(actual_exp_units * b.unit_cost_usd, 2)
        pred_val = round(pred_unused * b.unit_cost_usd, 2)

        # Donor safety stock cap: ensure rescuing from donor department never leaves donor below min_safety_stock
        # unless donor's remaining non-expired stock after transferring already covers its safety floor
        min_safety = policies_by_dept_med.get((dept.id, med.id), 0)
        donor_total_unexpired = sum(
            max(0, x.quantity_on_hand - reserved_by_batch.get(x.id, 0))
            for x in batches_by_dept_med[(dept.id, med.id)]
            if (x.expiry_date - today).days > 0
        ) - allocated_donor_dept_units[(dept.id, med.id)]

        # Units beyond donor safety stock OR units that are provably expiring unused while donor holds safety stock in fresher lots
        fresher_stock = sum(
            max(0, x.quantity_on_hand - reserved_by_batch.get(x.id, 0))
            for x in batches_by_dept_med[(dept.id, med.id)]
            if x.expiry_date > b.expiry_date
        )
        if fresher_stock >= min_safety:
            donor_cap = min(pred_unused, unreserved)
        else:
            donor_cap = min(pred_unused, unreserved, max(0, donor_total_unexpired - min_safety))

        # Rescue matching: exclude expired (<=0) or unsuitable (<=2 days left or 0 predicted unused or 0 donor cap)
        recommended_recipient: RescueRecipientRecommendation | None = None
        recoverable = 0

        if days_left > 2 and pred_unused > 0 and donor_cap > 0:
            # 1. Search INTRA-HOSPITAL recipient departments FIRST
            internal_candidates: list[tuple[float, RescueRecipientRecommendation]] = []
            internal_eff_days = max(0, days_left - 2)  # 2-day clinical shelf-life buffer
            if internal_eff_days > 0:
                for cand_dept in departments:
                    if cand_dept.id == dept.id:
                        continue
                    r_daily = dept_forecasts.get((cand_dept.id, med.id), 0.0)
                    if r_daily <= 0:
                        continue
                    # Existing earlier-or-equal-expiring stock at recipient competes first under FEFO!
                    r_earlier_stock = sum(
                        x.quantity_on_hand
                        for x in batches_by_dept_med.get((cand_dept.id, med.id), [])
                        if (x.expiry_date - today).days > 0 and x.expiry_date <= b.expiry_date
                    )
                    already_alloc = allocated_recipient_units[("INTERNAL", cand_dept.id, med.id)]
                    absorption = max(
                        0,
                        math.floor((r_daily * internal_eff_days) - r_earlier_stock - already_alloc),
                    )
                    if absorption <= 0:
                        continue

                    transfer_qty = min(donor_cap, absorption)
                    transit_min = intra.get_internal_transit_minutes(dept.code, cand_dept.code)
                    # Rank by recoverable volume & speed
                    rank_val = transfer_qty * 10.0 - transit_min * 0.25 + (3.0 if cand_dept.is_critical_care else 0.0)
                    internal_candidates.append(
                        (
                            rank_val,
                            RescueRecipientRecommendation(
                                recipient_type="INTERNAL_DEPARTMENT",
                                target_hospital_id=active_hospital.id,
                                target_hospital_code=active_hospital.code,
                                target_hospital_name=active_hospital.name,
                                target_department_id=cand_dept.id,
                                target_department_code=cand_dept.code,
                                target_department_name=cand_dept.name,
                                recommended_transfer_qty=transfer_qty,
                                recipient_daily_consumption=round(r_daily, 1),
                                recipient_existing_earlier_stock=r_earlier_stock,
                                recipient_absorption_capacity=absorption,
                                transit_time_label=f"{transit_min} min internal",
                                estimated_transit_hours=round(transit_min / 60.0, 2),
                                transport_cost_usd=0.0,
                                cold_chain_compatible=True,
                                selection_reason=(
                                    f"Internal priority: {cand_dept.name} consumes {r_daily:.1f}/day with "
                                    f"{r_earlier_stock} earlier-expiring units, safely absorbing {transfer_qty} units "
                                    f"within {internal_eff_days}d buffer ({transit_min} min internal transit)."
                                ),
                            ),
                        )
                    )

            if internal_candidates:
                internal_candidates.sort(key=lambda x: -x[0])
                recommended_recipient = internal_candidates[0][1]
                recoverable = recommended_recipient.recommended_transfer_qty
                allocated_recipient_units[
                    ("INTERNAL", recommended_recipient.target_department_id or 0, med.id)
                ] += recoverable
                allocated_donor_dept_units[(dept.id, med.id)] += recoverable
            else:
                # 2. Search EXTERNAL HOSPITALS SECOND
                external_candidates: list[tuple[float, RescueRecipientRecommendation]] = []
                for peer in peer_hospitals:
                    if cold_req and (not active_hospital.is_cold_chain_hub or not peer.is_cold_chain_hub):
                        continue
                    dist = haversine_km(
                        active_hospital.latitude,
                        active_hospital.longitude,
                        peer.latitude,
                        peer.longitude,
                    )
                    eta_hrs = estimate_transit_hours(dist, cold_chain=cold_req)
                    cost_usd = estimate_transport_cost_usd(dist, cold_chain=cold_req)
                    transit_days = math.ceil(eta_hrs / 24.0)
                    ext_eff_days = days_left - transit_days - 3  # transit + 3-day external shelf-life buffer
                    if ext_eff_days <= 0:
                        continue

                    p_daily = peer_forecasts.get((peer.id, med.id), 0.0)
                    if p_daily <= 0:
                        continue
                    p_earlier_stock = sum(
                        x.quantity_on_hand
                        for x in peer_batches_by_hosp_med.get((peer.id, med.id), [])
                        if (x.expiry_date - today).days > 0 and x.expiry_date <= b.expiry_date
                    )
                    already_alloc = allocated_recipient_units[("EXTERNAL", peer.id, med.id)]
                    absorption = max(
                        0,
                        math.floor((p_daily * ext_eff_days) - p_earlier_stock - already_alloc),
                    )
                    if absorption <= 0:
                        continue

                    transfer_qty = min(donor_cap, absorption)
                    rel_pct, _ = reliability_map.get(peer.id, (93.8, 0))
                    rank_val = transfer_qty * 8.0 - eta_hrs * 2.0 + (rel_pct * 0.1)
                    external_candidates.append(
                        (
                            rank_val,
                            RescueRecipientRecommendation(
                                recipient_type="EXTERNAL_HOSPITAL",
                                target_hospital_id=peer.id,
                                target_hospital_code=peer.code,
                                target_hospital_name=peer.name,
                                recommended_transfer_qty=transfer_qty,
                                recipient_daily_consumption=round(p_daily, 1),
                                recipient_existing_earlier_stock=p_earlier_stock,
                                recipient_absorption_capacity=absorption,
                                transit_time_label=f"{dist} km (~{eta_hrs}h)",
                                estimated_transit_hours=eta_hrs,
                                transport_cost_usd=cost_usd,
                                cold_chain_compatible=True,
                                selection_reason=(
                                    f"External rescue: {peer.name} ({peer.code}) consumes {p_daily:.1f}/day with "
                                    f"{p_earlier_stock} earlier-expiring units, safely absorbing {transfer_qty} units "
                                    f"across {ext_eff_days}d post-transit window ({dist} km, ~{eta_hrs}h, ${cost_usd:.0f})."
                                ),
                            ),
                        )
                    )

                if external_candidates:
                    external_candidates.sort(key=lambda x: -x[0])
                    recommended_recipient = external_candidates[0][1]
                    recoverable = recommended_recipient.recommended_transfer_qty
                    allocated_recipient_units[
                        ("EXTERNAL", recommended_recipient.target_hospital_id, med.id)
                    ] += recoverable
                    allocated_donor_dept_units[(dept.id, med.id)] += recoverable

        rescue_score, score_breakdown, risk_tier = compute_medicine_rescue_score(
            days_until_expiry=days_left,
            remaining_quantity=b.quantity_on_hand,
            predicted_unused=pred_unused,
            predicted_value_at_risk_usd=pred_val,
            recoverable_units=recoverable,
            is_internal_rescue=(
                recommended_recipient is not None
                and recommended_recipient.recipient_type == "INTERNAL_DEPARTMENT"
            ),
        )

        if days_left <= 0:
            wastage_type = "ACTUAL_WASTAGE"
            rec_action = "Quarantine & Disposal Audit (Actual Wastage)"
        elif pred_unused > 0:
            wastage_type = "PREDICTED_WASTAGE"
            if recommended_recipient is not None:
                if recommended_recipient.recipient_type == "INTERNAL_DEPARTMENT":
                    rec_action = (
                        f"Internal rescue: transfer {recoverable} u to "
                        f"{recommended_recipient.target_department_name}"
                    )
                else:
                    rec_action = (
                        f"External rescue: propose {recoverable} u to "
                        f"{recommended_recipient.target_hospital_code}"
                    )
            elif donor_cap == 0:
                rec_action = "Retained for donor safety stock — prioritize FEFO consumption"
            else:
                rec_action = "No eligible recipient capacity — prioritize FEFO dispensing"
        else:
            wastage_type = "LOW_RISK"
            rec_action = "Expected full local FEFO consumption before expiry"

        all_items.append(
            BatchExpiryRiskItem(
                batch_id=b.id,
                batch_number=b.batch_number,
                medicine_id=med.id,
                medicine_name=med.name,
                strength=med.strength,
                dosage_form=med.dosage_form,
                ndc_code=med.ndc_code,
                criticality=med.criticality,
                storage_requirement=med.storage_requirement,
                cold_chain_required=cold_req,
                department_id=dept.id,
                department_code=dept.code,
                department_name=dept.name,
                remaining_quantity=b.quantity_on_hand,
                reserved_quantity=reserved,
                unreserved_quantity=unreserved,
                unit_cost_usd=b.unit_cost_usd,
                expiry_date=b.expiry_date,
                days_until_expiry=days_left,
                wastage_type=wastage_type,
                earlier_competing_batches_count=sim.earlier_competing_batches_count,
                earlier_competing_units=sim.earlier_competing_units,
                forecast_consumption_before_expiry=sim.forecast_consumption_before_expiry,
                predicted_unused_at_expiry=pred_unused,
                actual_expired_units=actual_exp_units,
                predicted_wastage_value_usd=pred_val,
                actual_wastage_value_usd=actual_val,
                donor_safety_stock_cap=donor_cap,
                recoverable_units=recoverable,
                rescue_feasible=recommended_recipient is not None and recoverable > 0,
                rescue_score=rescue_score,
                score_breakdown=score_breakdown,
                risk_tier=risk_tier,
                status=b.status,
                recommended_action=rec_action,
                recommended_recipient=recommended_recipient,
            )
        )

    # Sort by highest risk/rescue urgency
    tier_rank = {"CRITICAL": 0, "HIGH": 1, "MODERATE": 2, "LOW": 3}
    all_items.sort(key=lambda x: (tier_rank.get(x.risk_tier, 9), -x.rescue_score, x.days_until_expiry))

    # Build Expiry Timeline buckets
    timeline_specs = [
        ("EXPIRED", "Expired (Actual)", lambda d: d <= 0),
        ("1_15D", "1–15 Days", lambda d: 1 <= d <= 15),
        ("16_30D", "16–30 Days", lambda d: 16 <= d <= 30),
        ("31_60D", "31–60 Days", lambda d: 31 <= d <= 60),
        ("61_90D", "61–90 Days", lambda d: 61 <= d <= 90),
        ("91_PLUS", "91+ Days", lambda d: d > 90),
    ]
    timeline: list[ExpiryTimelineBucket] = []
    for key, label, pred in timeline_specs:
        bucket_items = [i for i in all_items if pred(i.days_until_expiry)]
        if key == "91_PLUS" and window_days <= 90 and not bucket_items:
            continue
        timeline.append(
            ExpiryTimelineBucket(
                bucket_key=key,
                label=label,
                batch_count=len(bucket_items),
                predicted_unused_units=sum(i.predicted_unused_at_expiry for i in bucket_items),
                actual_expired_units=sum(i.actual_expired_units for i in bucket_items),
                recoverable_units=sum(i.recoverable_units for i in bucket_items),
                value_at_risk_usd=round(
                    sum(i.predicted_wastage_value_usd + i.actual_wastage_value_usd for i in bucket_items),
                    2,
                ),
            )
        )

    # Build Department-wise Expiry Breakdown across all 6 departments
    dept_breakdown: list[DepartmentExpiryBreakdown] = []
    for dept in departments:
        d_items = [i for i in all_items if i.department_id == dept.id]
        dept_breakdown.append(
            DepartmentExpiryBreakdown(
                department_id=dept.id,
                department_code=dept.code,
                department_name=dept.name,
                batches_flagged=len(d_items),
                predicted_unused_units=sum(i.predicted_unused_at_expiry for i in d_items),
                actual_expired_units=sum(i.actual_expired_units for i in d_items),
                recoverable_units=sum(i.recoverable_units for i in d_items),
                predicted_value_at_risk_usd=round(sum(i.predicted_wastage_value_usd for i in d_items), 2),
                actual_wastage_value_usd=round(sum(i.actual_wastage_value_usd for i in d_items), 2),
            )
        )

    risk_counts = {
        "CRITICAL": sum(1 for i in all_items if i.risk_tier == "CRITICAL"),
        "HIGH": sum(1 for i in all_items if i.risk_tier == "HIGH"),
        "MODERATE": sum(1 for i in all_items if i.risk_tier == "MODERATE"),
        "LOW": sum(1 for i in all_items if i.risk_tier == "LOW"),
    }

    # Apply user filters on table items
    filtered = all_items
    if risk_filter and risk_filter.upper() != "ALL":
        filtered = [i for i in filtered if i.risk_tier == risk_filter.upper()]
    if search:
        needle = search.strip().lower()
        filtered = [
            i
            for i in filtered
            if needle in i.medicine_name.lower()
            or needle in i.batch_number.lower()
            or needle in i.department_name.lower()
            or needle in i.department_code.lower()
            or needle in i.ndc_code.lower()
        ]

    total_pred_val = round(sum(i.predicted_wastage_value_usd for i in all_items), 2)
    total_act_val = round(sum(i.actual_wastage_value_usd for i in all_items), 2)
    internal_rec = sum(
        i.recoverable_units
        for i in all_items
        if i.recommended_recipient and i.recommended_recipient.recipient_type == "INTERNAL_DEPARTMENT"
    )
    external_rec = sum(
        i.recoverable_units
        for i in all_items
        if i.recommended_recipient and i.recommended_recipient.recipient_type == "EXTERNAL_HOSPITAL"
    )

    res = PredictiveExpiryRescueResponse(
        hospital_code=active_hospital.code,
        hospital_name=active_hospital.name,
        window_days=window_days,
        batches_at_risk=len(all_items),
        expired_batches=sum(1 for i in all_items if i.days_until_expiry <= 0),
        expiring_30d_batches=sum(1 for i in all_items if 0 < i.days_until_expiry <= 30),
        total_predicted_units_at_risk=sum(i.predicted_unused_at_expiry for i in all_items),
        total_actual_expired_units=sum(i.actual_expired_units for i in all_items),
        total_predicted_value_at_risk_usd=total_pred_val,
        total_actual_wastage_value_usd=total_act_val,
        total_value_at_risk_usd=round(total_pred_val + total_act_val, 2),
        total_recoverable_units=internal_rec + external_rec,
        internal_recoverable_units=internal_rec,
        external_recoverable_units=external_rec,
        risk_counts=risk_counts,
        expiry_timeline=timeline,
        department_breakdown=dept_breakdown,
        items=filtered,
    )
    cache_service.set_cached("expiry_rescue", active_hospital.id, cache_key, res)
    return res


def propose_outbound_expiry_rescue_transfer(
    db: Session,
    *,
    active_hospital: Hospital,
    actor_email: str,
    actor_role: str,
    payload: OutboundExpiryRescueProposalRequest,
) -> ExternalTransferRead:
    """
    Create an outbound external rescue TransferRequest (status=REQUESTED) from the active hospital's
    expiring batch to a peer hospital, reusing the exact TransferRequest lifecycle, audit trail,
    and double-allocation guards (requires human approval before reservation/dispatch).
    """
    dest_hosp = db.get(Hospital, payload.destination_hospital_id)
    if not dest_hosp or dest_hosp.id == active_hospital.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Destination hospital must be a different registered hospital.",
        )

    med = db.get(Medicine, payload.medicine_id)
    if not med:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Medicine not found.")

    batch = (
        db.query(InventoryBatch)
        .filter(
            InventoryBatch.id == payload.batch_id,
            InventoryBatch.hospital_id == active_hospital.id,
        )
        .first()
    )
    if not batch:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Expiring batch not found in active hospital.",
        )
    if batch.medicine_id != med.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Batch medicine identity does not match requested medicine.",
        )

    today = date.today()
    days_left = (batch.expiry_date - today).days
    if days_left <= 3:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Expired or <=3-day batch is unsuitable for inter-hospital rescue.",
        )

    cold_req = inter._is_cold_chain(med)
    if cold_req and (not active_hospital.is_cold_chain_hub or not dest_hosp.is_cold_chain_hub):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Both donor and recipient hospitals must be certified cold-chain hubs for refrigerated rescue.",
        )

    reserved_by_batch = intra._get_active_reservations_by_batch(db, active_hospital.id)
    unreserved = max(0, batch.quantity_on_hand - reserved_by_batch.get(batch.id, 0))
    if payload.quantity_requested > unreserved:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Double-allocation prevented: batch {batch.batch_number} has only "
                f"{unreserved} unreserved unit(s) available."
            ),
        )

    dist = haversine_km(
        active_hospital.latitude, active_hospital.longitude, dest_hosp.latitude, dest_hosp.longitude
    )
    eta_hrs = estimate_transit_hours(dist, cold_chain=cold_req)
    cost_usd = estimate_transport_cost_usd(dist, cold_chain=cold_req)
    dest_pharm = (
        db.query(Department)
        .filter(Department.hospital_id == dest_hosp.id, Department.code == "PHARM")
        .first()
    )

    now = datetime.now(timezone.utc)
    code = f"ERSC-{active_hospital.code[-2:]}-{uuid.uuid4().hex[:6].upper()}"
    history = intra._append_history(
        "[]",
        new_status="REQUESTED",
        actor_email=actor_email,
        actor_role=actor_role,
        note=(
            f"Proposed outbound expiry rescue of {payload.quantity_requested} units of {med.name} "
            f"({batch.batch_number}, exp {batch.expiry_date.isoformat()}) from {active_hospital.code} to {dest_hosp.code}."
        ),
    )

    tr = TransferRequest(
        transfer_code=code,
        source_hospital_id=active_hospital.id,
        destination_hospital_id=dest_hosp.id,
        source_department_id=batch.department_id,
        destination_department_id=dest_pharm.id if dest_pharm else None,
        medicine_id=med.id,
        batch_id=batch.id,
        quantity_requested=payload.quantity_requested,
        quantity_approved=0,
        quantity_reserved=0,
        quantity_dispatched=0,
        quantity_received=0,
        status="REQUESTED",
        urgency="CRITICAL" if days_left <= 15 else "URGENT",
        distance_km=dist,
        estimated_transit_hours=eta_hrs,
        transport_cost_usd=cost_usd,
        cold_chain_required=cold_req,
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
            action="EXPIRY_RESCUE_PROPOSED",
            resource_type="transfer_request",
            resource_id=tr.transfer_code,
            status="SUCCESS",
            details=(
                f"Proposed external expiry rescue {tr.transfer_code}: {payload.quantity_requested} u "
                f"of {med.name} ({batch.batch_number}) to {dest_hosp.code}."
            ),
            created_at=now,
        )
    )
    db.commit()
    cache_service.invalidate_all()

    loaded = inter._load_external_transfer_or_404(db, tr.id)
    return inter._serialize_external_transfer(loaded, active_hospital.id)
