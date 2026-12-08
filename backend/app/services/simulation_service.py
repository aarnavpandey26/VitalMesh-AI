"""
VitalMesh AI — Phase 10: Read-Only What-If Stress-Test Simulator.

Reuses the actual deterministic forecasting engine (`run_medicine_forecast`) and
intra/inter-hospital redistribution engines in memory.

Key invariants:
- NEVER modifies live inventory, transfers, purchase orders, or any database row.
- Supports:
  * Demand surge: 0% to 200%
  * Supplier replenishment delay: 0 to 14 days
  * Temporary external donor hospital unavailability
  * Transfer rejection scenario
- Explicitly labels all outputs as SIMULATED and compares Baseline vs. No-Intervention
  vs. VitalMesh-Intervention outcomes.
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, timedelta
from statistics import mean

from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.models import (
    DailyConsumption,
    DepartmentSafetyStock,
    Hospital,
    InventoryBatch,
    Medicine,
    PurchaseOrder,
    Supplier,
    TransferRequest,
)
from app.schemas.simulation import (
    SimulatedMedicineImpact,
    SimulationOutcomeSnapshot,
    WhatIfSimulationRequest,
    WhatIfSimulationResponse,
)
from app.services import inter_hospital_service as inter
from app.services import redistribution_service as intra
from app.services.forecasting import FefoLot, ScheduledDelivery, run_medicine_forecast


def run_what_if_simulation(
    db: Session,
    *,
    active_hospital: Hospital,
    payload: WhatIfSimulationRequest,
) -> WhatIfSimulationResponse:
    """Run an in-memory read-only stress-test simulation without touching persisted inventory."""
    today = date.today()
    cutoff_90d = today - timedelta(days=89)
    horizon = payload.horizon_days
    demand_mult = 1.0 + (payload.demand_increase_pct / 100.0)
    delay_days = payload.supplier_delay_days
    blocked_donor_ids = set(payload.unavailable_donor_hospital_ids)

    medicines = db.query(Medicine).order_by(Medicine.id.asc()).all()
    batches = (
        db.query(InventoryBatch)
        .options(joinedload(InventoryBatch.supplier))
        .filter(InventoryBatch.hospital_id == active_hospital.id)
        .order_by(InventoryBatch.expiry_date.asc(), InventoryBatch.id.asc())
        .all()
    )

    reserved_by_batch = intra._get_active_reservations_by_batch(db, active_hospital.id)
    lots_by_med: dict[int, list[FefoLot]] = defaultdict(list)
    lt_by_med: dict[int, list[tuple[float, float]]] = defaultdict(list)
    for b in batches:
        usable = max(0.0, float(b.quantity_on_hand) - float(reserved_by_batch.get(b.id, 0)))
        lots_by_med[b.medicine_id].append(FefoLot(expiry_date=b.expiry_date, quantity=usable))
        lt_std = max(0.3, (b.supplier.max_lead_time_days - b.supplier.min_lead_time_days) / 4.0)
        lt_by_med[b.medicine_id].append((float(b.supplier.avg_lead_time_days), lt_std))

    safety_by_med: dict[int, int] = defaultdict(int)
    for pol in (
        db.query(DepartmentSafetyStock)
        .filter(DepartmentSafetyStock.hospital_id == active_hospital.id)
        .all()
    ):
        safety_by_med[pol.medicine_id] += pol.min_safety_stock

    cons_by_med: dict[int, dict[date, int]] = defaultdict(dict)
    for row in (
        db.query(
            DailyConsumption.medicine_id.label("medicine_id"),
            DailyConsumption.record_date.label("record_date"),
            func.coalesce(func.sum(DailyConsumption.units_consumed), 0).label("units"),
        )
        .filter(
            DailyConsumption.hospital_id == active_hospital.id,
            DailyConsumption.record_date >= cutoff_90d,
        )
        .group_by(DailyConsumption.medicine_id, DailyConsumption.record_date)
        .all()
    ):
        cons_by_med[row.medicine_id][row.record_date] = int(row.units or 0)

    med_shelf_life = {m.id: m.shelf_life_days for m in medicines}
    base_deliveries: dict[int, list[ScheduledDelivery]] = defaultdict(list)
    sim_deliveries: dict[int, list[ScheduledDelivery]] = defaultdict(list)

    pos = (
        db.query(PurchaseOrder)
        .filter(
            PurchaseOrder.hospital_id == active_hospital.id,
            PurchaseOrder.status.in_(["APPROVED", "SUBMITTED", "IN_TRANSIT", "DELAYED"]),
        )
        .all()
    )
    for po in pos:
        eta = po.expected_delivery_date
        if eta <= today:
            eta = today + timedelta(days=max(2, po.lead_time_days // 2))
        base_deliveries[po.medicine_id].append(
            ScheduledDelivery(
                delivery_date=eta,
                quantity=float(po.quantity_ordered),
                shelf_life_days=med_shelf_life.get(po.medicine_id, 365),
                source_label=po.po_number,
            )
        )
        sim_deliveries[po.medicine_id].append(
            ScheduledDelivery(
                delivery_date=eta + timedelta(days=delay_days),
                quantity=float(po.quantity_ordered),
                shelf_life_days=med_shelf_life.get(po.medicine_id, 365),
                source_label=f"{po.po_number}+delay",
            )
        )

    inbound_trs = (
        db.query(TransferRequest)
        .filter(
            TransferRequest.destination_hospital_id == active_hospital.id,
            TransferRequest.status.in_(["APPROVED", "DISPATCHED", "IN_TRANSIT"]),
        )
        .all()
    )
    for tr in inbound_trs:
        qty = tr.quantity_dispatched if tr.quantity_dispatched > 0 else (tr.quantity_approved or tr.quantity_requested)
        eta_days = max(1, math.ceil(tr.estimated_transit_hours / 24.0))
        d_obj = ScheduledDelivery(
            delivery_date=today + timedelta(days=eta_days),
            quantity=float(qty),
            shelf_life_days=med_shelf_life.get(tr.medicine_id, 365),
            source_label=tr.transfer_code,
        )
        base_deliveries[tr.medicine_id].append(d_obj)
        # Under transfer rejection or donor unavailability, inbound transfer from that donor fails!
        if not payload.simulate_transfer_rejection and tr.source_hospital_id not in blocked_donor_ids:
            sim_deliveries[tr.medicine_id].append(d_obj)

    # Reuse actual intra-hospital & inter-hospital redistribution capacity (read-only)
    intra_dash = intra.get_internal_transfers_dashboard(db, active_hospital)
    intra_cap_by_med: dict[int, int] = defaultdict(int)
    for rec in intra_dash.recommendations:
        intra_cap_by_med[rec.medicine_id] += int(rec.total_coverable_internally or 0)

    net_dir = inter.get_hospital_network_directory(db, active_hospital=active_hospital)
    ext_cap_by_med: dict[int, int] = defaultdict(int)
    blocked_codes: list[str] = []
    for node in net_dir.nodes:
        if node.is_active_hospital:
            continue
        if node.id in blocked_donor_ids:
            blocked_codes.append(node.code)
            continue
        for item in node.shareable_medicines:
            ext_cap_by_med[item.medicine_id] += int(item.shareable_surplus_units or 0)

    avg_net_lt = db.query(func.avg(Supplier.avg_lead_time_days)).scalar() or 3.0

    # Aggregate snapshots
    base_stockouts = base_crit = base_high = base_shortfall = 0
    base_proc_cost = 0.0

    sim_no_stockouts = sim_no_crit = sim_no_high = sim_no_shortfall = 0
    sim_no_proc_cost = 0.0

    sim_int_stockouts = sim_int_crit = sim_int_high = sim_int_shortfall = 0
    sim_int_proc_cost = 0.0
    total_covered_by_intervention = 0

    impacted: list[SimulatedMedicineImpact] = []

    for med in medicines:
        lt_pairs = lt_by_med.get(med.id)
        avg_lt = mean(p[0] for p in lt_pairs) if lt_pairs else float(avg_net_lt)
        lt_std = mean(p[1] for p in lt_pairs) if lt_pairs else 0.75

        raw_cons = cons_by_med.get(med.id, {})
        scaled_cons = {d: round(u * demand_mult) for d, u in raw_cons.items()}

        base_res = run_medicine_forecast(
            consumption_by_date=raw_cons,
            fefo_lots=lots_by_med.get(med.id, []),
            scheduled_deliveries=base_deliveries.get(med.id, []),
            criticality=med.criticality,
            supplier_lead_time_days=avg_lt,
            lead_time_std_days=lt_std,
            configured_safety_stock=safety_by_med.get(med.id, 0),
            today=today,
            horizon_days=horizon,
        )
        sim_res = run_medicine_forecast(
            consumption_by_date=scaled_cons,
            fefo_lots=lots_by_med.get(med.id, []),
            scheduled_deliveries=sim_deliveries.get(med.id, []),
            criticality=med.criticality,
            supplier_lead_time_days=avg_lt + delay_days,
            lead_time_std_days=lt_std,
            configured_safety_stock=safety_by_med.get(med.id, 0),
            today=today,
            horizon_days=horizon,
        )

        b_short = int(round(base_res.depletion_curve[-1].cumulative_shortfall)) if base_res.depletion_curve else 0
        s_short = int(round(sim_res.depletion_curve[-1].cumulative_shortfall)) if sim_res.depletion_curve else 0

        if base_res.stockout_within_horizon:
            base_stockouts += 1
        if base_res.risk_level == "CRITICAL":
            base_crit += 1
        elif base_res.risk_level == "HIGH":
            base_high += 1
        base_shortfall += b_short
        base_proc_cost += base_res.recommended_order_qty * med.unit_cost_usd

        if sim_res.stockout_within_horizon:
            sim_no_stockouts += 1
        if sim_res.risk_level == "CRITICAL":
            sim_no_crit += 1
        elif sim_res.risk_level == "HIGH":
            sim_no_high += 1
        sim_no_shortfall += s_short
        sim_no_proc_cost += sim_res.recommended_order_qty * med.unit_cost_usd

        # VitalMesh Intervention: intra-hospital first + available external donors (unless transfer rejection blocks external)
        avail_intra = intra_cap_by_med.get(med.id, 0)
        avail_ext = 0 if payload.simulate_transfer_rejection else ext_cap_by_med.get(med.id, 0)
        recoverable = min(s_short, avail_intra + avail_ext)
        residual = max(0, s_short - recoverable)
        total_covered_by_intervention += recoverable

        if residual > 0:
            sim_int_stockouts += 1
            if sim_res.risk_level == "CRITICAL":
                sim_int_crit += 1
            elif sim_res.risk_level == "HIGH":
                sim_int_high += 1
        elif sim_res.risk_level == "CRITICAL" and s_short == 0:
            sim_int_crit += 1
        elif sim_res.risk_level == "HIGH" and s_short == 0:
            sim_int_high += 1

        sim_int_shortfall += residual
        emerg_proc_cost = round(residual * med.unit_cost_usd, 2)
        sim_int_proc_cost += max(0, sim_res.recommended_order_qty - recoverable) * med.unit_cost_usd

        if s_short > 0 or sim_res.risk_level in {"CRITICAL", "HIGH"} or sim_res.risk_level != base_res.risk_level:
            impacted.append(
                SimulatedMedicineImpact(
                    medicine_id=med.id,
                    medicine_name=med.name,
                    strength=med.strength,
                    criticality=med.criticality,
                    baseline_days_of_supply=base_res.days_of_usable_supply,
                    simulated_days_of_supply=sim_res.days_of_usable_supply,
                    baseline_risk_level=base_res.risk_level,
                    simulated_risk_level=sim_res.risk_level,
                    baseline_shortfall_units=b_short,
                    simulated_shortfall_units=s_short,
                    recoverable_via_intervention_units=recoverable,
                    residual_unmet_units=residual,
                    estimated_emergency_procurement_usd=emerg_proc_cost,
                )
            )

    impacted.sort(key=lambda i: (-i.simulated_shortfall_units, i.simulated_days_of_supply or 999.0))

    scenario_bits = [
        f"+{payload.demand_increase_pct}% demand surge",
        f"+{delay_days}d supplier delay",
    ]
    if blocked_codes:
        scenario_bits.append(f"donors offline: {', '.join(blocked_codes)}")
    if payload.simulate_transfer_rejection:
        scenario_bits.append("external transfer rejections simulated")

    return WhatIfSimulationResponse(
        hospital_code=active_hospital.code,
        hospital_name=active_hospital.name,
        outcome_classification="SIMULATED",
        live_inventory_modified=False,
        scenario_summary="; ".join(scenario_bits),
        demand_increase_pct=payload.demand_increase_pct,
        supplier_delay_days=delay_days,
        unavailable_donor_hospital_codes=blocked_codes,
        simulate_transfer_rejection=payload.simulate_transfer_rejection,
        horizon_days=horizon,
        baseline=SimulationOutcomeSnapshot(
            stockouts_predicted=base_stockouts,
            critical_alerts=base_crit,
            high_risk_alerts=base_high,
            total_shortfall_units=base_shortfall,
            estimated_procurement_cost_usd=round(base_proc_cost, 2),
        ),
        simulated_no_intervention=SimulationOutcomeSnapshot(
            stockouts_predicted=sim_no_stockouts,
            critical_alerts=sim_no_crit,
            high_risk_alerts=sim_no_high,
            total_shortfall_units=sim_no_shortfall,
            estimated_procurement_cost_usd=round(sim_no_proc_cost, 2),
        ),
        simulated_with_intervention=SimulationOutcomeSnapshot(
            stockouts_predicted=sim_int_stockouts,
            critical_alerts=sim_int_crit,
            high_risk_alerts=sim_int_high,
            total_shortfall_units=sim_int_shortfall,
            estimated_procurement_cost_usd=round(sim_int_proc_cost, 2),
        ),
        shortages_prevented_by_intervention=max(0, sim_no_stockouts - sim_int_stockouts),
        units_covered_by_intervention=total_covered_by_intervention,
        most_impacted_medicines=impacted[:12],
    )
