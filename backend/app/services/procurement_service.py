"""
VitalMesh AI — Phase 8: Intelligent Procurement Planning Engine.

Reuses existing forecasting (`_compute_scoped_forecasts`), intra-hospital redistribution
(`redistribution_service`), and inter-hospital exchange (`inter_hospital_service`) without
duplicating business logic.

Key invariants:
- Decision hierarchy:
  1. Feasible intra-hospital redistribution
  2. Feasible inter-hospital redistribution
  3. Procurement for remaining unmet demand
  + Parallel urgent procurement when transfers cannot arrive before predicted shortage.
- Unapproved recommendations and DRAFT purchase orders are NEVER counted as guaranteed incoming stock.
- Prevents duplicate procurement for demand already covered by confirmed incoming inventory.
- Inventory is updated ONLY upon confirmed PO receipt inside an atomic DB transaction with audit logs.
- All numerical calculations are 100% deterministic and testable.
"""

from __future__ import annotations

import csv
import io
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
    Hospital,
    InternalTransfer,
    InventoryBatch,
    Medicine,
    PurchaseOrder,
    Supplier,
    TransferRequest,
)
from app.schemas.procurement import (
    CreateDraftPurchaseOrderRequest,
    ProcurementPlanResponse,
    ProcurementRecommendationItem,
    ProcurementSummaryMetrics,
    PurchaseOrderActionResponse,
    ReceivePurchaseOrderRequest,
    SupplierOfferComparison,
    SupplierScorecard,
)
from app.services import cache_service
from app.services import inter_hospital_service as inter
from app.services import redistribution_service as intra
from app.services.geo import haversine_km
from app.services.txn import claim_status_transition

CONFIRMED_PO_STATUSES = {"APPROVED", "SUBMITTED", "IN_TRANSIT", "DELAYED"}
APPROVED_EXT_TRANSFER_STATUSES = {"APPROVED", "DISPATCHED", "IN_TRANSIT"}
APPROVED_INT_TRANSFER_STATUSES = {"APPROVED", "DISPATCHED"}

EMERGENCY_RESERVE_DAYS = {
    "CRITICAL": 4.0,
    "HIGH": 3.0,
    "MEDIUM": 2.0,
    "STANDARD": 1.0,
}

TIER_PRICE_MULTIPLIER = {
    "PRIMARY": 1.00,
    "SECONDARY": 1.04,
    "EMERGENCY": 1.09,
}


@dataclass(frozen=True)
class SupplierReliabilityMetrics:
    total_orders_evaluated: int
    delivered_orders: int
    on_time_orders: int
    delayed_orders: int
    on_time_rate_pct: float
    fulfilment_rate_pct: float
    avg_delay_days: float
    effective_lead_time_days: float
    reliability_score: int


@dataclass(frozen=True)
class ProcurementCalcResult:
    emergency_reserve_units: int
    gross_requirement_units: int
    net_shortfall_before_redistribution: int
    remaining_unmet_demand: int
    parallel_urgent_procurement: bool
    decision_path: str
    recommended_order_qty: int
    recommended_order_date: date
    expected_delivery_date: date
    urgency_level: str
    shortage_risk_if_no_action: str
    quantity_explanation: str


def compute_supplier_reliability_score(
    *,
    base_avg_lead_days: float,
    base_on_time_reliability: float,
    historical_pos: list[PurchaseOrder],
    today: date,
) -> SupplierReliabilityMetrics:
    """
    Deterministic supplier reliability scoring (0–100) from simulated delivery history,
    fulfilment rate, and average delivery delays.
    """
    evaluated = [po for po in historical_pos if po.status != "DRAFT"]
    total_eval = len(evaluated)
    cancelled = sum(1 for po in evaluated if po.status == "CANCELLED")
    delivered_pos = [po for po in evaluated if po.status == "RECEIVED"]
    delayed_active_pos = [po for po in evaluated if po.status == "DELAYED"]

    on_time_cnt = 0
    delayed_cnt = len(delayed_active_pos)
    delay_days_samples: list[int] = []

    for po in delivered_pos:
        actual = po.actual_delivery_date or po.expected_delivery_date
        delay = max(0, (actual - po.expected_delivery_date).days)
        delay_days_samples.append(delay)
        if delay <= 0:
            on_time_cnt += 1
        else:
            delayed_cnt += 1

    for po in delayed_active_pos:
        active_delay = max(1, (today - po.expected_delivery_date).days)
        delay_days_samples.append(active_delay)

    # Bayesian-smoothed on-time rate (prior weight = 2 orders at contract baseline)
    prior_weight = 2.0
    observed_delivery_events = len(delivered_pos) + len(delayed_active_pos)
    on_time_rate = (
        (on_time_cnt + (base_on_time_reliability * prior_weight))
        / (observed_delivery_events + prior_weight)
    )
    on_time_rate_pct = round(max(0.0, min(100.0, on_time_rate * 100.0)), 1)

    # Fulfilment rate (non-cancelled / evaluated, smoothed with contract baseline)
    non_cancelled = total_eval - cancelled
    fulfilment_rate = (
        (non_cancelled + (0.96 * prior_weight)) / (total_eval + prior_weight)
    )
    fulfilment_rate_pct = round(max(0.0, min(100.0, fulfilment_rate * 100.0)), 1)

    avg_delay = (
        round(sum(delay_days_samples) / len(delay_days_samples), 2)
        if delay_days_samples
        else round(max(0.0, (1.0 - base_on_time_reliability) * 3.0), 2)
    )
    effective_lead = round(max(1.0, base_avg_lead_days + avg_delay), 1)

    # Transparent 0–100 composite score:
    #   On-time rate: 45 pts | Fulfilment rate: 30 pts | Delay penalty: 15 pts | Speed: 10 pts
    on_time_pts = (on_time_rate_pct / 100.0) * 45.0
    fulfil_pts = (fulfilment_rate_pct / 100.0) * 30.0
    delay_pts = max(0.0, 15.0 - (avg_delay * 4.5))
    speed_pts = max(0.0, 10.0 - max(0.0, effective_lead - 1.5) * 1.6)
    score = max(0, min(100, round(on_time_pts + fulfil_pts + delay_pts + speed_pts)))

    return SupplierReliabilityMetrics(
        total_orders_evaluated=total_eval,
        delivered_orders=len(delivered_pos),
        on_time_orders=on_time_cnt,
        delayed_orders=delayed_cnt,
        on_time_rate_pct=on_time_rate_pct,
        fulfilment_rate_pct=fulfilment_rate_pct,
        avg_delay_days=avg_delay,
        effective_lead_time_days=effective_lead,
        reliability_score=score,
    )


def calculate_procurement_requirement(
    *,
    forecast_daily_avg: float,
    horizon_days: int,
    supplier_lead_time_days: float,
    min_safety_stock: int,
    criticality: str,
    current_usable_stock: int,
    expiring_within_horizon_units: int,
    confirmed_incoming_po_units: int,
    approved_incoming_transfer_units: int,
    feasible_intra_hospital_units: int,
    feasible_inter_hospital_units: int,
    min_inter_transfer_days: float | None,
    days_of_supply: float | None,
    today: date,
) -> ProcurementCalcResult:
    """
    Deterministic centralized procurement calculation following the 3-step decision hierarchy:
      1. Feasible intra-hospital redistribution
      2. Feasible inter-hospital redistribution
      3. Procurement for remaining unmet demand
      + Parallel urgent procurement when transfers cannot arrive before predicted shortage.
    """
    reserve_days = EMERGENCY_RESERVE_DAYS.get(criticality, 1.5)
    emergency_reserve = math.ceil(forecast_daily_avg * reserve_days) if forecast_daily_avg > 0 else 0

    # Gross requirement over horizon + supplier replenishment lead time + safety stock + emergency reserve
    demand_window_days = horizon_days + supplier_lead_time_days
    projected_demand = math.ceil(forecast_daily_avg * demand_window_days) if forecast_daily_avg > 0 else 0
    gross_requirement = projected_demand + min_safety_stock + emergency_reserve

    # Usable non-expiring stock (deducting lots predicted to expire unused in horizon)
    effective_on_hand = max(0, current_usable_stock - expiring_within_horizon_units)
    confirmed_incoming = confirmed_incoming_po_units + approved_incoming_transfer_units

    net_shortfall = max(0, gross_requirement - effective_on_hand - confirmed_incoming)

    # Step 1 & Step 2: Feasible redistribution coverage
    intra_cov = min(net_shortfall, max(0, feasible_intra_hospital_units))
    after_intra = max(0, net_shortfall - intra_cov)
    inter_cov = min(after_intra, max(0, feasible_inter_hospital_units))
    remaining_unmet = max(0, after_intra - inter_cov)

    # Check whether parallel urgent procurement is required because transfers cannot beat the stockout
    parallel_urgent = False
    urgent_bridge_qty = 0
    if net_shortfall > 0 and days_of_supply is not None:
        transfer_too_slow = (
            min_inter_transfer_days is not None
            and days_of_supply <= min_inter_transfer_days
            and intra_cov < math.ceil(forecast_daily_avg * max(1.0, min_inter_transfer_days))
        )
        imminent_before_lead = days_of_supply <= supplier_lead_time_days and remaining_unmet > 0
        if transfer_too_slow:
            parallel_urgent = True
            # Bridge at least lead-time demand + emergency reserve in parallel
            urgent_bridge_qty = max(
                remaining_unmet,
                min(net_shortfall, math.ceil(forecast_daily_avg * supplier_lead_time_days) + emergency_reserve),
            )
        elif imminent_before_lead and (intra_cov > 0 or inter_cov > 0):
            parallel_urgent = True
            urgent_bridge_qty = remaining_unmet

    if net_shortfall == 0:
        decision_path = "COVERED_BY_INCOMING"
        order_qty = 0
    elif parallel_urgent:
        decision_path = "PARALLEL_URGENT"
        order_qty = urgent_bridge_qty
    elif remaining_unmet == 0 and inter_cov == 0 and intra_cov > 0:
        decision_path = "INTRA_RESOLVED"
        order_qty = 0
    elif remaining_unmet == 0 and inter_cov > 0:
        decision_path = "INTER_RESOLVED"
        order_qty = 0
    else:
        decision_path = "PROCURE_REMAINING"
        order_qty = remaining_unmet

    # Recommended order date & expected delivery date
    lead_ceil = max(1, math.ceil(supplier_lead_time_days))
    if order_qty == 0:
        order_date = today
    elif parallel_urgent or days_of_supply is None or days_of_supply <= (supplier_lead_time_days + 3.0):
        order_date = today
    else:
        buffer_days = max(0, math.floor(days_of_supply - supplier_lead_time_days - 3.0))
        order_date = today + timedelta(days=min(buffer_days, max(0, horizon_days - 1)))

    expected_delivery = order_date + timedelta(days=lead_ceil)

    # Urgency level & shortage risk statement
    if order_qty == 0:
        urgency = "LOW"
        if decision_path == "INTRA_RESOLVED":
            risk_msg = "Internal department surplus covers shortfall; no external purchase needed."
        elif decision_path == "INTER_RESOLVED":
            risk_msg = "Network hospital exchange covers shortfall; no external purchase needed."
        else:
            risk_msg = "Covered by current usable stock and confirmed incoming deliveries."
    elif parallel_urgent or (days_of_supply is not None and days_of_supply <= supplier_lead_time_days):
        urgency = "CRITICAL"
        dos_txt = f"{days_of_supply:.1f}d" if days_of_supply is not None else "0d"
        risk_msg = (
            f"Imminent stockout ({dos_txt} usable supply vs {supplier_lead_time_days:.1f}d supplier lead time) "
            "if procurement is delayed."
        )
    elif (days_of_supply is not None and days_of_supply <= supplier_lead_time_days + 7.0) or criticality == "CRITICAL":
        urgency = "HIGH"
        dos_txt = f"{days_of_supply:.1f}d" if days_of_supply is not None else "low"
        risk_msg = f"High shortage risk within {dos_txt}; safety stock breach expected without order."
    elif days_of_supply is not None and days_of_supply <= horizon_days:
        urgency = "MODERATE"
        risk_msg = f"Projected depletion within {horizon_days}-day window ({days_of_supply:.1f}d supply)."
    else:
        urgency = "LOW"
        risk_msg = "Replenishment needed to maintain safety stock and emergency reserve floor."

    # Clear human-readable quantity explanation
    parts = [
        f"Gross req {gross_requirement} u ({forecast_daily_avg:.1f}/d × {demand_window_days:.1f}d + {min_safety_stock} safety + {emergency_reserve} emergency)",
        f"minus {effective_on_hand} u usable stock",
    ]
    if expiring_within_horizon_units > 0:
        parts.append(f"({expiring_within_horizon_units} u expiring in horizon excluded)")
    if confirmed_incoming > 0:
        parts.append(
            f"minus {confirmed_incoming} u confirmed incoming ({confirmed_incoming_po_units} PO + {approved_incoming_transfer_units} transfer)"
        )
    if intra_cov > 0:
        parts.append(f"minus {intra_cov} u feasible intra-hospital transfer")
    if inter_cov > 0:
        parts.append(f"minus {inter_cov} u feasible inter-hospital transfer")
    if parallel_urgent:
        parts.append(f"→ parallel urgent order of {order_qty} u recommended while transfers execute")
    elif order_qty > 0:
        parts.append(f"→ procure {order_qty} u remaining unmet demand")
    else:
        parts.append("→ 0 u to procure (fully covered)")

    return ProcurementCalcResult(
        emergency_reserve_units=emergency_reserve,
        gross_requirement_units=gross_requirement,
        net_shortfall_before_redistribution=net_shortfall,
        remaining_unmet_demand=remaining_unmet,
        parallel_urgent_procurement=parallel_urgent,
        decision_path=decision_path,
        recommended_order_qty=order_qty,
        recommended_order_date=order_date,
        expected_delivery_date=expected_delivery,
        urgency_level=urgency,
        shortage_risk_if_no_action=risk_msg,
        quantity_explanation="; ".join(parts) + ".",
    )


def _build_supplier_scorecards(
    db: Session,
    hosp: Hospital,
    today: date,
) -> tuple[list[SupplierScorecard], dict[int, Supplier]]:
    suppliers = db.query(Supplier).order_by(Supplier.id.asc()).all()
    all_pos = db.query(PurchaseOrder).all()
    pos_by_supplier: dict[int, list[PurchaseOrder]] = defaultdict(list)
    for po in all_pos:
        pos_by_supplier[po.supplier_id].append(po)

    scorecards: list[SupplierScorecard] = []
    sup_map: dict[int, Supplier] = {}
    for s in suppliers:
        sup_map[s.id] = s
        dist = haversine_km(hosp.latitude, hosp.longitude, s.latitude, s.longitude)
        metrics = compute_supplier_reliability_score(
            base_avg_lead_days=s.avg_lead_time_days,
            base_on_time_reliability=s.on_time_reliability,
            historical_pos=pos_by_supplier.get(s.id, []),
            today=today,
        )
        scorecards.append(
            SupplierScorecard(
                supplier_id=s.id,
                supplier_code=s.code,
                supplier_name=s.name,
                city=s.city,
                state=s.state,
                contract_tier=s.contract_tier,
                cold_chain_capable=s.cold_chain_capable,
                contact_email=s.contact_email,
                distance_km=dist,
                avg_lead_time_days=s.avg_lead_time_days,
                effective_lead_time_days=metrics.effective_lead_time_days,
                min_lead_time_days=s.min_lead_time_days,
                max_lead_time_days=s.max_lead_time_days,
                total_orders_evaluated=metrics.total_orders_evaluated,
                delivered_orders=metrics.delivered_orders,
                on_time_orders=metrics.on_time_orders,
                delayed_orders=metrics.delayed_orders,
                on_time_rate_pct=metrics.on_time_rate_pct,
                fulfilment_rate_pct=metrics.fulfilment_rate_pct,
                avg_delay_days=metrics.avg_delay_days,
                reliability_score=metrics.reliability_score,
                price_multiplier=TIER_PRICE_MULTIPLIER.get(s.contract_tier, 1.03),
            )
        )

    scorecards.sort(key=lambda sc: (-sc.reliability_score, sc.effective_lead_time_days, sc.distance_km))
    return scorecards, sup_map


def _rank_suppliers_for_medicine(
    med: Medicine,
    scorecards: list[SupplierScorecard],
    order_qty: int,
    order_date: date,
) -> tuple[SupplierScorecard, list[SupplierOfferComparison]]:
    cold_req = inter._is_cold_chain(med)
    offers: list[SupplierOfferComparison] = []
    eligible_pairs: list[tuple[float, SupplierScorecard]] = []

    for sc in scorecards:
        eligible = True
        ineligible_reason = None
        if cold_req and not sc.cold_chain_capable:
            eligible = False
            ineligible_reason = "Not cold-chain certified for refrigerated medicine."

        unit_cost = round(med.unit_cost_usd * sc.price_multiplier, 2)
        total_cost = round(unit_cost * max(order_qty, 0), 2)
        eta = order_date + timedelta(days=max(1, math.ceil(sc.effective_lead_time_days)))

        # Composite selection score (higher is better): reliability 55%, lead speed 25%, cost efficiency 20%
        speed_factor = max(0.0, 100.0 - (sc.effective_lead_time_days * 12.0))
        cost_factor = max(0.0, 100.0 - ((sc.price_multiplier - 1.0) * 500.0))
        sel_score = round((sc.reliability_score * 0.55) + (speed_factor * 0.25) + (cost_factor * 0.20), 1)

        offers.append(
            SupplierOfferComparison(
                supplier_id=sc.supplier_id,
                supplier_code=sc.supplier_code,
                supplier_name=sc.supplier_name,
                contract_tier=sc.contract_tier,
                cold_chain_capable=sc.cold_chain_capable,
                eligible=eligible,
                ineligible_reason=ineligible_reason,
                distance_km=sc.distance_km,
                effective_lead_time_days=sc.effective_lead_time_days,
                expected_delivery_date=eta,
                reliability_score=sc.reliability_score,
                fulfilment_rate_pct=sc.fulfilment_rate_pct,
                avg_delay_days=sc.avg_delay_days,
                estimated_unit_cost_usd=unit_cost,
                estimated_total_cost_usd=total_cost,
                selection_score=sel_score if eligible else 0.0,
            )
        )
        if eligible:
            eligible_pairs.append((sel_score, sc))

    offers.sort(key=lambda o: (not o.eligible, -o.selection_score, o.effective_lead_time_days))
    if eligible_pairs:
        eligible_pairs.sort(key=lambda p: (-p[0], p[1].effective_lead_time_days))
        preferred = eligible_pairs[0][1]
    else:
        preferred = scorecards[0]

    return preferred, offers


def get_procurement_plan(
    db: Session,
    *,
    active_hospital: Hospital,
    horizon_days: int = 30,
    department_id: int | None = None,
    urgency_filter: str | None = None,
    search: str | None = None,
    include_covered: bool = False,
) -> ProcurementPlanResponse:
    """
    Centralized deterministic procurement planning engine reusing existing forecasting,
    intra-hospital redistribution, and inter-hospital exchange services.
    """
    # Deferred import to avoid circular import between api/v1/intelligence and services
    from app.api.v1.intelligence import _compute_scoped_forecasts

    cache_key = (
        horizon_days,
        department_id,
        urgency_filter.upper() if urgency_filter else None,
        search.strip().lower() if search else None,
        include_covered,
    )
    cached = cache_service.get_cached("procurement_plan", active_hospital.id, cache_key)
    if cached is not None:
        return cached

    today = date.today()
    scope_dept, forecast_pairs = _compute_scoped_forecasts(
        db,
        active_hospital,
        horizon_days=horizon_days,
        department_id=department_id,
    )
    scorecards, _ = _build_supplier_scorecards(db, active_hospital, today)

    # Reuse intra-hospital feasible redistribution recommendations (Step 1 of hierarchy)
    intra_dash = intra.get_internal_transfers_dashboard(db, active_hospital)
    intra_feasible_by_med: dict[int, int] = defaultdict(int)
    for rec in intra_dash.recommendations:
        if scope_dept is not None and rec.destination_department_id != scope_dept.id:
            continue
        intra_feasible_by_med[rec.medicine_id] += int(rec.total_coverable_internally or 0)

    # Reuse inter-hospital feasible exchange plans (Step 2 of hierarchy)
    exchange_resp = inter.get_smart_medicine_exchange(
        db,
        active_hospital=active_hospital,
        only_unresolved=False,
    )
    inter_feasible_by_med: dict[int, int] = defaultdict(int)
    inter_min_transit_days_by_med: dict[int, float] = {}
    for plan in exchange_resp.plans:
        coverable = int(plan.external_coverable_units or 0)
        if coverable > 0:
            inter_feasible_by_med[plan.medicine_id] += coverable
            if plan.selected_donors:
                min_hrs = min(d.estimated_transit_hours for d in plan.selected_donors)
                inter_min_transit_days_by_med[plan.medicine_id] = round(max(0.25, min_hrs / 24.0), 2)

    # Confirmed incoming POs vs. Draft POs (DRAFT is NEVER counted as guaranteed incoming stock)
    hosp_pos = (
        db.query(PurchaseOrder)
        .filter(PurchaseOrder.hospital_id == active_hospital.id)
        .all()
    )
    confirmed_po_by_med: dict[int, int] = defaultdict(int)
    draft_po_by_med: dict[int, int] = defaultdict(int)
    draft_pos_count = 0
    confirmed_pos_count = 0
    received_pos_count = 0
    for po in hosp_pos:
        if po.status in CONFIRMED_PO_STATUSES:
            confirmed_po_by_med[po.medicine_id] += int(po.quantity_ordered)
            confirmed_pos_count += 1
        elif po.status == "DRAFT":
            draft_po_by_med[po.medicine_id] += int(po.quantity_ordered)
            draft_pos_count += 1
        elif po.status == "RECEIVED":
            received_pos_count += 1

    # Approved incoming transfers (external + internal if dept-scoped)
    approved_tr_by_med: dict[int, int] = defaultdict(int)
    ext_in = (
        db.query(TransferRequest)
        .filter(
            TransferRequest.destination_hospital_id == active_hospital.id,
            TransferRequest.status.in_(list(APPROVED_EXT_TRANSFER_STATUSES)),
        )
        .all()
    )
    for tr in ext_in:
        qty = tr.quantity_dispatched if tr.quantity_dispatched > 0 else (tr.quantity_approved or tr.quantity_requested)
        approved_tr_by_med[tr.medicine_id] += int(qty)

    if scope_dept is not None:
        int_in = (
            db.query(InternalTransfer)
            .filter(
                InternalTransfer.hospital_id == active_hospital.id,
                InternalTransfer.destination_department_id == scope_dept.id,
                InternalTransfer.status.in_(list(APPROVED_INT_TRANSFER_STATUSES)),
            )
            .all()
        )
        for itr in int_in:
            qty = itr.quantity_dispatched if itr.quantity_dispatched > 0 else (itr.quantity_approved or itr.quantity_requested)
            approved_tr_by_med[itr.medicine_id] += int(qty)

    med_by_id = {m.id: m for m in db.query(Medicine).all()}

    all_recs: list[ProcurementRecommendationItem] = []
    covered_by_redistribution_cnt = 0
    covered_by_incoming_cnt = 0

    for fc_item, _analysis in forecast_pairs:
        med = med_by_id.get(fc_item.medicine_id)
        if not med:
            continue

        # Preliminary preferred supplier for lead time estimation
        pref_sc, _ = _rank_suppliers_for_medicine(med, scorecards, order_qty=1, order_date=today)

        confirmed_po_u = confirmed_po_by_med.get(med.id, 0)
        draft_po_u = draft_po_by_med.get(med.id, 0)
        approved_tr_u = approved_tr_by_med.get(med.id, 0)
        intra_u = intra_feasible_by_med.get(med.id, 0)
        inter_u = inter_feasible_by_med.get(med.id, 0)
        min_inter_days = inter_min_transit_days_by_med.get(med.id)

        calc = calculate_procurement_requirement(
            forecast_daily_avg=fc_item.forecast_daily_avg,
            horizon_days=horizon_days,
            supplier_lead_time_days=pref_sc.effective_lead_time_days,
            min_safety_stock=max(fc_item.configured_safety_stock, fc_item.calculated_safety_stock),
            criticality=med.criticality,
            current_usable_stock=fc_item.units_on_hand,
            expiring_within_horizon_units=fc_item.expiring_within_horizon_units,
            confirmed_incoming_po_units=confirmed_po_u,
            approved_incoming_transfer_units=approved_tr_u,
            feasible_intra_hospital_units=intra_u,
            feasible_inter_hospital_units=inter_u,
            min_inter_transfer_days=min_inter_days,
            days_of_supply=fc_item.days_of_supply,
            today=today,
        )

        if calc.decision_path in {"INTRA_RESOLVED", "INTER_RESOLVED"}:
            covered_by_redistribution_cnt += 1
        elif calc.decision_path == "COVERED_BY_INCOMING" and (confirmed_po_u + approved_tr_u) > 0:
            covered_by_incoming_cnt += 1

        if calc.recommended_order_qty == 0 and not include_covered:
            continue

        # Rank suppliers with actual recommended quantity & order date
        pref_sc, offers = _rank_suppliers_for_medicine(
            med,
            scorecards,
            order_qty=calc.recommended_order_qty,
            order_date=calc.recommended_order_date,
        )
        pref_offer = next((o for o in offers if o.supplier_id == pref_sc.supplier_id), offers[0])

        all_recs.append(
            ProcurementRecommendationItem(
                medicine_id=med.id,
                ndc_code=med.ndc_code,
                medicine_name=med.name,
                strength=med.strength,
                dosage_form=med.dosage_form,
                therapeutic_class=med.therapeutic_class,
                criticality=med.criticality,
                cold_chain_required=inter._is_cold_chain(med),
                unit_of_measure=med.unit_of_measure,
                forecast_daily_avg=fc_item.forecast_daily_avg,
                horizon_days=horizon_days,
                current_usable_stock=fc_item.units_on_hand,
                expiring_within_horizon_units=fc_item.expiring_within_horizon_units,
                min_safety_stock=max(fc_item.configured_safety_stock, fc_item.calculated_safety_stock),
                emergency_reserve_units=calc.emergency_reserve_units,
                confirmed_incoming_po_units=confirmed_po_u,
                approved_incoming_transfer_units=approved_tr_u,
                draft_po_units=draft_po_u,
                gross_requirement_units=calc.gross_requirement_units,
                net_shortfall_before_redistribution=calc.net_shortfall_before_redistribution,
                feasible_intra_hospital_units=intra_u,
                feasible_inter_hospital_units=inter_u,
                remaining_unmet_demand=calc.remaining_unmet_demand,
                parallel_urgent_procurement=calc.parallel_urgent_procurement,
                decision_path=calc.decision_path,
                recommended_order_qty=calc.recommended_order_qty,
                recommended_order_date=calc.recommended_order_date,
                expected_delivery_date=pref_offer.expected_delivery_date,
                predicted_stockout_date=fc_item.predicted_stockout_date,
                days_of_supply=fc_item.days_of_supply,
                urgency_level=calc.urgency_level,
                shortage_risk_if_no_action=calc.shortage_risk_if_no_action,
                quantity_explanation=calc.quantity_explanation,
                preferred_supplier_id=pref_sc.supplier_id,
                preferred_supplier_code=pref_sc.supplier_code,
                preferred_supplier_name=pref_sc.supplier_name,
                preferred_supplier_reliability=pref_sc.reliability_score,
                preferred_supplier_lead_days=pref_sc.effective_lead_time_days,
                estimated_unit_cost_usd=pref_offer.estimated_unit_cost_usd,
                estimated_purchase_cost_usd=pref_offer.estimated_total_cost_usd,
                supplier_options=offers,
                has_existing_draft_po=draft_po_u > 0,
                has_confirmed_incoming_po=confirmed_po_u > 0,
            )
        )

    urg_rank = {"CRITICAL": 0, "HIGH": 1, "MODERATE": 2, "LOW": 3}
    all_recs.sort(
        key=lambda r: (
            urg_rank.get(r.urgency_level, 9),
            not r.parallel_urgent_procurement,
            r.days_of_supply if r.days_of_supply is not None else 9999.0,
            -r.estimated_purchase_cost_usd,
        )
    )

    actionable_recs = [r for r in all_recs if r.recommended_order_qty > 0]
    avg_sup_rel = (
        round(sum(s.reliability_score for s in scorecards) / len(scorecards), 1)
        if scorecards
        else 0.0
    )

    summary = ProcurementSummaryMetrics(
        total_medicines_evaluated=len(forecast_pairs),
        recommendations_count=len(actionable_recs),
        urgent_recommendations_count=sum(
            1 for r in actionable_recs if r.urgency_level in {"CRITICAL", "HIGH"}
        ),
        parallel_urgent_count=sum(1 for r in actionable_recs if r.parallel_urgent_procurement),
        covered_by_redistribution_count=covered_by_redistribution_cnt,
        covered_by_incoming_count=covered_by_incoming_cnt,
        total_recommended_units=sum(r.recommended_order_qty for r in actionable_recs),
        estimated_total_budget_usd=round(sum(r.estimated_purchase_cost_usd for r in actionable_recs), 2),
        draft_pos_count=draft_pos_count,
        confirmed_incoming_pos_count=confirmed_pos_count,
        received_pos_count=received_pos_count,
        avg_supplier_reliability_score=avg_sup_rel,
    )

    filtered = all_recs
    if urgency_filter and urgency_filter.upper() != "ALL":
        uf = urgency_filter.upper()
        filtered = [r for r in filtered if r.urgency_level == uf]
    if search and search.strip():
        needle = search.strip().lower()
        filtered = [
            r
            for r in filtered
            if needle in r.medicine_name.lower()
            or needle in r.ndc_code.lower()
            or needle in r.therapeutic_class.lower()
            or needle in r.preferred_supplier_name.lower()
        ]

    res = ProcurementPlanResponse(
        hospital_code=active_hospital.code,
        hospital_name=active_hospital.name,
        scope_type="DEPARTMENT" if scope_dept else "HOSPITAL",
        scope_department_id=scope_dept.id if scope_dept else None,
        scope_department_name=scope_dept.name if scope_dept else None,
        horizon_days=horizon_days,
        summary=summary,
        recommendations=filtered,
        supplier_scorecards=scorecards,
    )
    cache_service.set_cached("procurement_plan", active_hospital.id, cache_key, res)
    return res


def _serialize_po_action(
    po: PurchaseOrder,
    *,
    message: str,
    created_batch_number: str | None = None,
    created_batch_id: int | None = None,
) -> PurchaseOrderActionResponse:
    return PurchaseOrderActionResponse(
        id=po.id,
        po_number=po.po_number,
        hospital_id=po.hospital_id,
        hospital_name=po.hospital.name,
        supplier_id=po.supplier_id,
        supplier_name=po.supplier.name,
        medicine_id=po.medicine_id,
        medicine_name=po.medicine.name,
        criticality=po.medicine.criticality,
        quantity_ordered=po.quantity_ordered,
        unit_cost_usd=po.unit_cost_usd,
        total_cost_usd=po.total_cost_usd,
        status=po.status,
        priority=po.priority,
        ordered_at=po.ordered_at,
        expected_delivery_date=po.expected_delivery_date,
        actual_delivery_date=po.actual_delivery_date,
        distance_km=po.distance_km,
        lead_time_days=po.lead_time_days,
        created_by_email=po.created_by_email,
        notes=po.notes,
        created_batch_number=created_batch_number,
        created_batch_id=created_batch_id,
        message=message,
    )


def _load_po_or_404(db: Session, po_id: int, hospital_id: int) -> PurchaseOrder:
    po = (
        db.query(PurchaseOrder)
        .options(
            joinedload(PurchaseOrder.hospital),
            joinedload(PurchaseOrder.supplier),
            joinedload(PurchaseOrder.medicine),
        )
        .filter(PurchaseOrder.id == po_id, PurchaseOrder.hospital_id == hospital_id)
        .first()
    )
    if not po:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Purchase order not found in active hospital.",
        )
    return po


def create_draft_purchase_order(
    db: Session,
    *,
    active_hospital: Hospital,
    actor_email: str,
    actor_role: str,
    payload: CreateDraftPurchaseOrderRequest,
) -> PurchaseOrderActionResponse:
    """
    Create a DRAFT (or directly APPROVED) Purchase Order with strict duplicate procurement prevention.
    Does NOT update inventory until confirmed receipt.
    """
    med = db.get(Medicine, payload.medicine_id)
    if not med:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Medicine not found.")

    sup = db.get(Supplier, payload.supplier_id)
    if not sup:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Supplier not found.")

    if inter._is_cold_chain(med) and not sup.cold_chain_capable:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Supplier {sup.name} is not certified for cold-chain medicine {med.name}.",
        )

    priority = payload.priority.upper()
    if priority not in {"EMERGENCY", "EXPEDITED", "STANDARD"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Priority must be EMERGENCY, EXPEDITED, or STANDARD.",
        )

    # Duplicate prevention 1: Existing open DRAFT PO for the same hospital & medicine
    existing_draft = (
        db.query(PurchaseOrder)
        .filter(
            PurchaseOrder.hospital_id == active_hospital.id,
            PurchaseOrder.medicine_id == med.id,
            PurchaseOrder.status == "DRAFT",
        )
        .first()
    )
    if existing_draft:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Duplicate procurement prevented: draft PO {existing_draft.po_number} "
                f"({existing_draft.quantity_ordered} u) is already pending for {med.name}."
            ),
        )

    # Duplicate prevention 2: Demand already covered by confirmed incoming POs / approved transfers
    plan = get_procurement_plan(
        db,
        active_hospital=active_hospital,
        horizon_days=30,
        department_id=payload.department_id,
        include_covered=True,
    )
    med_rec = next((r for r in plan.recommendations if r.medicine_id == med.id), None)
    if (
        med_rec is not None
        and med_rec.recommended_order_qty == 0
        and (med_rec.confirmed_incoming_po_units + med_rec.approved_incoming_transfer_units) > 0
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Duplicate procurement prevented: {med.name} demand is already fully covered by "
                f"{med_rec.confirmed_incoming_po_units} u confirmed incoming POs and "
                f"{med_rec.approved_incoming_transfer_units} u approved incoming transfers."
            ),
        )

    today = date.today()
    sup_pos = db.query(PurchaseOrder).filter(PurchaseOrder.supplier_id == sup.id).all()
    rel = compute_supplier_reliability_score(
        base_avg_lead_days=sup.avg_lead_time_days,
        base_on_time_reliability=sup.on_time_reliability,
        historical_pos=sup_pos,
        today=today,
    )
    lead_days = max(1, math.ceil(rel.effective_lead_time_days))
    dist = haversine_km(active_hospital.latitude, active_hospital.longitude, sup.latitude, sup.longitude)
    mult = TIER_PRICE_MULTIPLIER.get(sup.contract_tier, 1.03)
    unit_cost = round(med.unit_cost_usd * mult, 2)
    total_cost = round(unit_cost * payload.quantity_ordered, 2)
    po_status = "APPROVED" if payload.auto_approve else "DRAFT"
    po_number = f"PO-{active_hospital.code[-2:]}-{uuid.uuid4().hex[:6].upper()}"
    now = datetime.now(timezone.utc)

    po = PurchaseOrder(
        po_number=po_number,
        hospital_id=active_hospital.id,
        supplier_id=sup.id,
        medicine_id=med.id,
        quantity_ordered=payload.quantity_ordered,
        unit_cost_usd=unit_cost,
        total_cost_usd=total_cost,
        status=po_status,
        priority=priority,
        ordered_at=now,
        expected_delivery_date=today + timedelta(days=lead_days),
        actual_delivery_date=None,
        distance_km=dist,
        lead_time_days=lead_days,
        created_by_email=actor_email,
        notes=(payload.notes.strip() if payload.notes else None),
    )
    db.add(po)
    db.flush()

    db.add(
        AuditLog(
            hospital_id=active_hospital.id,
            actor_email=actor_email,
            actor_role=actor_role,
            action="PO_APPROVED" if payload.auto_approve else "PO_DRAFT_CREATED",
            resource_type="purchase_order",
            resource_id=po.po_number,
            status="SUCCESS",
            details=(
                f"Created {po_status} PO {po.po_number}: {po.quantity_ordered} u of {med.name} "
                f"from {sup.name} (${total_cost:.2f}, ETA {po.expected_delivery_date.isoformat()})."
            ),
            created_at=now,
        )
    )
    db.commit()
    cache_service.invalidate_hospital(active_hospital.id)

    loaded = _load_po_or_404(db, po.id, active_hospital.id)
    return _serialize_po_action(
        loaded,
        message=f"Purchase order {loaded.po_number} created with status {loaded.status}.",
    )


def approve_purchase_order(
    db: Session,
    *,
    active_hospital: Hospital,
    po_id: int,
    actor_email: str,
    actor_role: str,
) -> PurchaseOrderActionResponse:
    """Approve a DRAFT purchase order so it enters confirmed incoming replenishment pipeline."""
    po = _load_po_or_404(db, po_id, active_hospital.id)
    if po.status != "DRAFT":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Only DRAFT purchase orders can be approved (current status: {po.status}).",
        )
    claim_status_transition(db, PurchaseOrder, po.id, {"DRAFT"}, "APPROVED")

    now = datetime.now(timezone.utc)
    po.status = "APPROVED"
    db.add(
        AuditLog(
            hospital_id=active_hospital.id,
            actor_email=actor_email,
            actor_role=actor_role,
            action="PO_APPROVED",
            resource_type="purchase_order",
            resource_id=po.po_number,
            status="SUCCESS",
            details=(
                f"Approved PO {po.po_number} ({po.quantity_ordered} u of {po.medicine.name} "
                f"from {po.supplier.name}). Now counted as confirmed incoming stock."
            ),
            created_at=now,
        )
    )
    db.commit()
    cache_service.invalidate_hospital(active_hospital.id)
    db.refresh(po)
    return _serialize_po_action(
        po,
        message=f"Purchase order {po.po_number} approved and counted in confirmed incoming stock.",
    )


def cancel_purchase_order(
    db: Session,
    *,
    active_hospital: Hospital,
    po_id: int,
    actor_email: str,
    actor_role: str,
) -> PurchaseOrderActionResponse:
    """Cancel a DRAFT, APPROVED, or SUBMITTED purchase order before receipt."""
    po = _load_po_or_404(db, po_id, active_hospital.id)
    if po.status not in {"DRAFT", "APPROVED", "SUBMITTED"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot cancel purchase order in status {po.status}.",
        )

    now = datetime.now(timezone.utc)
    prev_status = po.status
    claim_status_transition(db, PurchaseOrder, po.id, {"DRAFT", "APPROVED", "SUBMITTED"}, "CANCELLED")
    po.status = "CANCELLED"
    db.add(
        AuditLog(
            hospital_id=active_hospital.id,
            actor_email=actor_email,
            actor_role=actor_role,
            action="PO_CANCELLED",
            resource_type="purchase_order",
            resource_id=po.po_number,
            status="SUCCESS",
            details=f"Cancelled PO {po.po_number} (was {prev_status}).",
            created_at=now,
        )
    )
    db.commit()
    cache_service.invalidate_hospital(active_hospital.id)
    db.refresh(po)
    return _serialize_po_action(
        po,
        message=f"Purchase order {po.po_number} cancelled.",
    )


def receive_purchase_order(
    db: Session,
    *,
    active_hospital: Hospital,
    po_id: int,
    actor_email: str,
    actor_role: str,
    payload: ReceivePurchaseOrderRequest,
) -> PurchaseOrderActionResponse:
    """
    Confirm receipt of an APPROVED / SUBMITTED / IN_TRANSIT / DELAYED purchase order.
    Atomically credits inventory by creating a new FEFO InventoryBatch and logs an AuditLog.
    Prevents double receipt (409) and never credits inventory from DRAFT/CANCELLED orders.
    """
    po = _load_po_or_404(db, po_id, active_hospital.id)
    if po.status == "RECEIVED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Purchase order {po.po_number} has already been received.",
        )
    if po.status not in CONFIRMED_PO_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Purchase order must be APPROVED or in transit before receipt (current status: {po.status}).",
        )
    claim_status_transition(db, PurchaseOrder, po.id, CONFIRMED_PO_STATUSES, "RECEIVED")

    # Resolve destination department (default: Central Pharmacy)
    if payload.department_id is not None:
        dest_dept = (
            db.query(Department)
            .filter(
                Department.id == payload.department_id,
                Department.hospital_id == active_hospital.id,
            )
            .first()
        )
        if not dest_dept:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Destination department not found in active hospital.",
            )
    else:
        dest_dept = (
            db.query(Department)
            .filter(Department.hospital_id == active_hospital.id, Department.code == "PHARM")
            .first()
        ) or (
            db.query(Department)
            .filter(Department.hospital_id == active_hospital.id)
            .order_by(Department.id.asc())
            .first()
        )
        if not dest_dept:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No receiving department configured for active hospital.",
            )

    qty_received = payload.quantity_received or po.quantity_ordered
    today = date.today()
    now = datetime.now(timezone.utc)
    batch_num = (
        payload.batch_number.strip()
        if payload.batch_number and payload.batch_number.strip()
        else f"RCV-{po.po_number[-6:]}-{uuid.uuid4().hex[:4].upper()}"
    )

    new_batch = InventoryBatch(
        hospital_id=active_hospital.id,
        department_id=dest_dept.id,
        medicine_id=po.medicine_id,
        supplier_id=po.supplier_id,
        batch_number=batch_num,
        quantity_on_hand=qty_received,
        initial_quantity=qty_received,
        reorder_threshold=max(10, qty_received // 4),
        par_level=max(20, qty_received),
        unit_cost_usd=po.unit_cost_usd,
        manufactured_date=today - timedelta(days=14),
        expiry_date=today + timedelta(days=max(60, po.medicine.shelf_life_days)),
        received_at=now,
        status="HEALTHY",
    )
    db.add(new_batch)
    db.flush()

    po.status = "RECEIVED"
    po.actual_delivery_date = today
    if payload.notes:
        po.notes = f"{po.notes} | Receipt: {payload.notes.strip()}" if po.notes else f"Receipt: {payload.notes.strip()}"

    db.add(
        AuditLog(
            hospital_id=active_hospital.id,
            actor_email=actor_email,
            actor_role=actor_role,
            action="PO_RECEIVED",
            resource_type="purchase_order",
            resource_id=po.po_number,
            status="SUCCESS",
            details=(
                f"Received PO {po.po_number}: credited {qty_received} u of {po.medicine.name} "
                f"into {dest_dept.name} ({dest_dept.code}) as batch {new_batch.batch_number}."
            ),
            created_at=now,
        )
    )
    db.commit()
    cache_service.invalidate_hospital(active_hospital.id)
    db.refresh(po)

    return _serialize_po_action(
        po,
        created_batch_number=new_batch.batch_number,
        created_batch_id=new_batch.id,
        message=(
            f"Received {qty_received} units into {dest_dept.name} (batch {new_batch.batch_number})."
        ),
    )


def export_procurement_csv(
    db: Session,
    *,
    active_hospital: Hospital,
    export_type: str = "recommendations",
    horizon_days: int = 30,
    department_id: int | None = None,
) -> str:
    """Export procurement recommendations or purchase order history as RFC 4180 CSV."""
    buf = io.StringIO()
    writer = csv.writer(buf)

    if export_type == "orders":
        writer.writerow([
            "po_number",
            "status",
            "priority",
            "medicine_name",
            "supplier_name",
            "quantity_ordered",
            "unit_cost_usd",
            "total_cost_usd",
            "lead_time_days",
            "expected_delivery_date",
            "actual_delivery_date",
            "created_by_email",
        ])
        orders = (
            db.query(PurchaseOrder)
            .options(joinedload(PurchaseOrder.medicine), joinedload(PurchaseOrder.supplier))
            .filter(PurchaseOrder.hospital_id == active_hospital.id)
            .order_by(PurchaseOrder.ordered_at.desc())
            .all()
        )
        for po in orders:
            writer.writerow([
                po.po_number,
                po.status,
                po.priority,
                po.medicine.name,
                po.supplier.name,
                po.quantity_ordered,
                f"{po.unit_cost_usd:.2f}",
                f"{po.total_cost_usd:.2f}",
                po.lead_time_days,
                po.expected_delivery_date.isoformat(),
                po.actual_delivery_date.isoformat() if po.actual_delivery_date else "",
                po.created_by_email,
            ])
    else:
        plan = get_procurement_plan(
            db,
            active_hospital=active_hospital,
            horizon_days=horizon_days,
            department_id=department_id,
            include_covered=False,
        )
        writer.writerow([
            "medicine_name",
            "strength",
            "dosage_form",
            "criticality",
            "urgency_level",
            "decision_path",
            "recommended_order_qty",
            "recommended_order_date",
            "expected_delivery_date",
            "preferred_supplier",
            "supplier_reliability_score",
            "estimated_unit_cost_usd",
            "estimated_purchase_cost_usd",
            "current_usable_stock",
            "confirmed_incoming_po_units",
            "approved_incoming_transfer_units",
            "feasible_intra_hospital_units",
            "feasible_inter_hospital_units",
            "quantity_explanation",
        ])
        for rec in plan.recommendations:
            writer.writerow([
                rec.medicine_name,
                rec.strength,
                rec.dosage_form,
                rec.criticality,
                rec.urgency_level,
                rec.decision_path,
                rec.recommended_order_qty,
                rec.recommended_order_date.isoformat(),
                rec.expected_delivery_date.isoformat(),
                rec.preferred_supplier_name,
                rec.preferred_supplier_reliability,
                f"{rec.estimated_unit_cost_usd:.2f}",
                f"{rec.estimated_purchase_cost_usd:.2f}",
                rec.current_usable_stock,
                rec.confirmed_incoming_po_units,
                rec.approved_incoming_transfer_units,
                rec.feasible_intra_hospital_units,
                rec.feasible_inter_hospital_units,
                rec.quantity_explanation,
            ])

    return buf.getvalue()
