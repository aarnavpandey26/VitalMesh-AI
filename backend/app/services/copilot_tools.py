"""
VitalMesh AI — Phase 9: 13 Structured, Read-Only, Hospital-Scoped Copilot Function Tools.

Security invariants:
- Every tool enforces `session.active_hospital` scoping and RBAC permissions.
- Strictly read-only: NEVER mutates inventory, transfers, or purchase orders.
- NEVER executes arbitrary SQL.
- NEVER exposes private external hospital internal shortages or batch records
  (only shareable surplus via `inter_hospital_service`).
- Returns compact structured payloads to minimize Gemini token usage.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from app.api.deps import ActiveSession
from app.models import (
    DailyConsumption,
    Department,
    DepartmentSafetyStock,
    InventoryBatch,
    Medicine,
)
from app.services import (
    expiry_rescue_service,
    inter_hospital_service,
    procurement_service,
    redistribution_service,
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _has_perm(session: ActiveSession, perm: str) -> bool:
    return perm in session.permissions


def _resolve_department(db: Session, hospital_id: int, query: str | None) -> Department | None:
    if not query or not query.strip():
        return None
    q = query.strip().lower()
    depts = db.query(Department).filter(Department.hospital_id == hospital_id).all()
    for d in depts:
        if d.code.lower() == q or d.name.lower() == q:
            return d
    # Partial / alias match (e.g. "OPD 2" -> "OPD2", "Central Pharmacy" -> "PHARM", "Cardiology" -> "CARD")
    q_compact = q.replace(" ", "")
    for d in depts:
        if (
            q in d.name.lower()
            or q_compact == d.code.lower()
            or q_compact in d.name.lower().replace(" ", "")
        ):
            return d
    return None


def _match_medicines(db: Session, query: str | None) -> list[Medicine]:
    if not query or not query.strip():
        return []
    needle = f"%{query.strip()}%"
    return (
        db.query(Medicine)
        .filter(
            or_(
                Medicine.name.ilike(needle),
                Medicine.generic_name.ilike(needle),
                Medicine.ndc_code.ilike(needle),
                Medicine.therapeutic_class.ilike(needle),
            )
        )
        .order_by(Medicine.name.asc())
        .limit(10)
        .all()
    )


def _hosp_inventory_snapshot(
    db: Session,
    hospital_id: int,
    *,
    department_id: int | None = None,
    medicine_query: str | None = None,
) -> list[dict[str, Any]]:
    """Aggregate department-derived FEFO inventory without double counting."""
    today = date.today()
    cutoff_30d = today - timedelta(days=29)

    q = (
        db.query(InventoryBatch)
        .options(joinedload(InventoryBatch.medicine), joinedload(InventoryBatch.department))
        .filter(InventoryBatch.hospital_id == hospital_id)
    )
    if department_id is not None:
        q = q.filter(InventoryBatch.department_id == department_id)
    batches = q.order_by(InventoryBatch.expiry_date.asc()).all()

    cons_q = db.query(
        DailyConsumption.medicine_id.label("medicine_id"),
        func.coalesce(func.sum(DailyConsumption.units_consumed), 0).label("units"),
    ).filter(
        DailyConsumption.hospital_id == hospital_id,
        DailyConsumption.record_date >= cutoff_30d,
    )
    if department_id is not None:
        cons_q = cons_q.filter(DailyConsumption.department_id == department_id)
    burn_by_med = {
        r.medicine_id: round(float(r.units or 0) / 30.0, 2)
        for r in cons_q.group_by(DailyConsumption.medicine_id).all()
    }

    safety_q = db.query(
        DepartmentSafetyStock.medicine_id.label("medicine_id"),
        func.coalesce(func.sum(DepartmentSafetyStock.min_safety_stock), 0).label("safety"),
    ).filter(DepartmentSafetyStock.hospital_id == hospital_id)
    if department_id is not None:
        safety_q = safety_q.filter(DepartmentSafetyStock.department_id == department_id)
    safety_by_med = {
        r.medicine_id: int(r.safety or 0)
        for r in safety_q.group_by(DepartmentSafetyStock.medicine_id).all()
    }

    by_med: dict[int, dict[str, Any]] = {}
    needle = medicine_query.strip().lower() if medicine_query and medicine_query.strip() else None

    for b in batches:
        med = b.medicine
        if needle and not (
            needle in med.name.lower()
            or needle in med.generic_name.lower()
            or needle in med.therapeutic_class.lower()
            or needle in med.ndc_code.lower()
        ):
            continue
        entry = by_med.setdefault(
            med.id,
            {
                "medicine_id": med.id,
                "medicine_name": med.name,
                "generic_name": med.generic_name,
                "strength": med.strength,
                "dosage_form": med.dosage_form,
                "category": med.therapeutic_class,
                "criticality": med.criticality,
                "total_qty": 0,
                "usable_qty": 0,
                "expired_qty": 0,
                "batch_count": 0,
                "earliest_expiry": None,
                "departments": defaultdict(int),
            },
        )
        entry["total_qty"] += b.quantity_on_hand
        entry["batch_count"] += 1
        if b.expiry_date <= today:
            entry["expired_qty"] += b.quantity_on_hand
        else:
            entry["usable_qty"] += b.quantity_on_hand
            entry["departments"][b.department.name] += b.quantity_on_hand
            if entry["earliest_expiry"] is None or b.expiry_date < entry["earliest_expiry"]:
                entry["earliest_expiry"] = b.expiry_date

    rows: list[dict[str, Any]] = []
    for med_id, entry in by_med.items():
        daily = burn_by_med.get(med_id, 0.0)
        safety = safety_by_med.get(med_id, 0)
        dos = round(entry["usable_qty"] / daily, 1) if daily > 0 else None
        if entry["usable_qty"] <= safety:
            st = "SHORTAGE"
        elif dos is not None and dos <= 10.0:
            st = "AT_RISK"
        elif dos is not None and dos >= 35.0:
            st = "SURPLUS"
        else:
            st = "HEALTHY"
        rows.append(
            {
                "medicine_id": med_id,
                "medicine_name": entry["medicine_name"],
                "generic_name": entry["generic_name"],
                "strength": entry["strength"],
                "dosage_form": entry["dosage_form"],
                "category": entry["category"],
                "criticality": entry["criticality"],
                "total_qty": entry["total_qty"],
                "usable_qty": entry["usable_qty"],
                "expired_qty": entry["expired_qty"],
                "safety_stock": safety,
                "avg_daily_consumption": daily,
                "days_remaining": dos,
                "status": st,
                "batch_count": entry["batch_count"],
                "earliest_expiry": entry["earliest_expiry"].isoformat()
                if entry["earliest_expiry"]
                else None,
                "departments": dict(entry["departments"]),
            }
        )
    rows.sort(key=lambda r: (r["days_remaining"] if r["days_remaining"] is not None else 9999.0, r["medicine_name"]))
    return rows


# ---------------------------------------------------------------------------
# 13 Structured Read-Only Copilot Tools
# ---------------------------------------------------------------------------


def tool_get_hospital_inventory(
    db: Session,
    session: ActiveSession,
    medicine_query: str | None = None,
    status: str | None = None,
    limit: int = 12,
) -> dict[str, Any]:
    if not _has_perm(session, "inventory:read"):
        return {"authorized": False, "error": "Missing inventory:read permission."}
    scoped_dept_id = session.assigned_department.id if session.assigned_department is not None else None
    rows = _hosp_inventory_snapshot(
        db,
        session.active_hospital.id,
        department_id=scoped_dept_id,
        medicine_query=medicine_query,
    )
    if status:
        rows = [r for r in rows if r["status"] == status.upper()]
    total_usable = sum(r["usable_qty"] for r in rows)
    total_expired = sum(r["expired_qty"] for r in rows)
    return {
        "tool": "get_hospital_inventory",
        "hospital_code": session.active_hospital.code,
        "hospital_name": session.active_hospital.name,
        "retrieved_at": _now_iso(),
        "matched_medicines": len(rows),
        "total_usable_units": total_usable,
        "total_expired_units": total_expired,
        "items": rows[: max(1, min(limit, 20))],
    }


def tool_get_department_inventory(
    db: Session,
    session: ActiveSession,
    department: str,
    medicine_query: str | None = None,
    limit: int = 12,
) -> dict[str, Any]:
    if not _has_perm(session, "inventory:read"):
        return {"authorized": False, "error": "Missing inventory:read permission."}
    dept = _resolve_department(db, session.active_hospital.id, department)
    if not dept:
        if session.assigned_department is not None:
            depts = [session.assigned_department.name]
        else:
            depts = [d.name for d in db.query(Department).filter(Department.hospital_id == session.active_hospital.id).all()]
        return {
            "tool": "get_department_inventory",
            "found": False,
            "error": f"Department '{department}' not found in {session.active_hospital.name}.",
            "available_departments": depts,
            "retrieved_at": _now_iso(),
        }
    if session.assigned_department is not None and dept.id != session.assigned_department.id:
        return {
            "authorized": False,
            "error": (
                f"Department-scoped access violation: your account is restricted to "
                f"{session.assigned_department.name} ({session.assigned_department.code})."
            ),
        }
    rows = _hosp_inventory_snapshot(
        db, session.active_hospital.id, department_id=dept.id, medicine_query=medicine_query
    )
    return {
        "tool": "get_department_inventory",
        "found": True,
        "hospital_code": session.active_hospital.code,
        "department_id": dept.id,
        "department_code": dept.code,
        "department_name": dept.name,
        "retrieved_at": _now_iso(),
        "matched_medicines": len(rows),
        "total_usable_units": sum(r["usable_qty"] for r in rows),
        "items": rows[: max(1, min(limit, 20))],
    }


def tool_search_medicine(
    db: Session,
    session: ActiveSession,
    query: str,
) -> dict[str, Any]:
    if not _has_perm(session, "inventory:read"):
        return {"authorized": False, "error": "Missing inventory:read permission."}
    scoped_dept_id = session.assigned_department.id if session.assigned_department is not None else None
    rows = _hosp_inventory_snapshot(
        db,
        session.active_hospital.id,
        department_id=scoped_dept_id,
        medicine_query=query,
    )
    catalog_matches = _match_medicines(db, query)
    return {
        "tool": "search_medicine",
        "query": query,
        "hospital_code": session.active_hospital.code,
        "retrieved_at": _now_iso(),
        "found_in_inventory": len(rows) > 0,
        "found_in_catalog": len(catalog_matches) > 0,
        "inventory_matches": rows[:8],
        "catalog_only_matches": [
            {
                "medicine_id": m.id,
                "medicine_name": m.name,
                "generic_name": m.generic_name,
                "strength": m.strength,
                "dosage_form": m.dosage_form,
                "criticality": m.criticality,
            }
            for m in catalog_matches
            if all(r["medicine_id"] != m.id for r in rows)
        ][:5],
    }


def tool_get_stockout_predictions(
    db: Session,
    session: ActiveSession,
    horizon_days: int = 30,
    department: str | None = None,
    risk: str | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    if not _has_perm(session, "inventory:read"):
        return {"authorized": False, "error": "Missing inventory:read permission."}
    from app.api.v1.intelligence import _compute_scoped_forecasts

    horizon = max(7, min(int(horizon_days or 30), 30))
    dept = _resolve_department(db, session.active_hospital.id, department) if department else None
    _, pairs = _compute_scoped_forecasts(
        db,
        session.active_hospital,
        horizon_days=horizon,
        department_id=dept.id if dept else None,
    )
    items = [p[0] for p in pairs]
    if risk:
        items = [i for i in items if i.risk_level == risk.upper()]
    else:
        items = [i for i in items if i.stockout_within_horizon or i.risk_level in {"CRITICAL", "HIGH"}]

    return {
        "tool": "get_stockout_predictions",
        "hospital_code": session.active_hospital.code,
        "scope": dept.name if dept else "Hospital-Wide",
        "horizon_days": horizon,
        "retrieved_at": _now_iso(),
        "stockouts_within_horizon": sum(1 for i in items if i.stockout_within_horizon),
        "items": [
            {
                "medicine_id": i.medicine_id,
                "medicine_name": i.medicine_name,
                "strength": i.strength,
                "criticality": i.criticality,
                "usable_stock": i.units_on_hand,
                "confirmed_incoming": i.confirmed_incoming_units,
                "forecast_daily_avg": i.forecast_daily_avg,
                "days_of_supply": i.days_of_supply,
                "predicted_stockout_date": i.predicted_stockout_date.isoformat()
                if i.predicted_stockout_date
                else None,
                "urgency_score": i.urgency_score,
                "risk_level": i.risk_level,
                "recommended_action": i.recommended_action,
            }
            for i in items[: max(1, min(limit, 15))]
        ],
    }


def tool_get_surplus_inventory(
    db: Session,
    session: ActiveSession,
    medicine_query: str | None = None,
    department: str | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    if not _has_perm(session, "inventory:read"):
        return {"authorized": False, "error": "Missing inventory:read permission."}
    dept = _resolve_department(db, session.active_hospital.id, department) if department else None
    depts = (
        [dept]
        if dept
        else db.query(Department).filter(Department.hospital_id == session.active_hospital.id).all()
    )
    surplus_rows: list[dict[str, Any]] = []
    for d in depts:
        snap = _hosp_inventory_snapshot(
            db, session.active_hospital.id, department_id=d.id, medicine_query=medicine_query
        )
        for r in snap:
            # Transferable estimate: usable above safety + 14d local demand
            protected = r["safety_stock"] + round(r["avg_daily_consumption"] * 14.0)
            est_surplus = max(0, r["usable_qty"] - protected)
            if est_surplus > 0 or r["status"] == "SURPLUS":
                surplus_rows.append(
                    {
                        "department_code": d.code,
                        "department_name": d.name,
                        "medicine_id": r["medicine_id"],
                        "medicine_name": r["medicine_name"],
                        "strength": r["strength"],
                        "usable_qty": r["usable_qty"],
                        "safety_stock": r["safety_stock"],
                        "avg_daily_consumption": r["avg_daily_consumption"],
                        "estimated_transferable_surplus": est_surplus,
                        "days_remaining": r["days_remaining"],
                    }
                )
    surplus_rows.sort(key=lambda x: (-x["estimated_transferable_surplus"], -x["usable_qty"]))
    return {
        "tool": "get_surplus_inventory",
        "hospital_code": session.active_hospital.code,
        "medicine_query": medicine_query,
        "retrieved_at": _now_iso(),
        "total_surplus_entries": len(surplus_rows),
        "items": surplus_rows[: max(1, min(limit, 15))],
    }


def tool_get_expiry_risks(
    db: Session,
    session: ActiveSession,
    window_days: int = 30,
    risk: str | None = None,
    medicine_query: str | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    if not _has_perm(session, "inventory:read"):
        return {"authorized": False, "error": "Missing inventory:read permission."}
    win = max(15, min(int(window_days or 30), 365))
    res = expiry_rescue_service.get_predictive_expiry_rescue(
        db,
        active_hospital=session.active_hospital,
        window_days=win,
        risk_filter=risk,
        search=medicine_query,
    )
    return {
        "tool": "get_expiry_risks",
        "hospital_code": res.hospital_code,
        "window_days": win,
        "retrieved_at": _now_iso(),
        "batches_at_risk": res.batches_at_risk,
        "expired_batches": res.expired_batches,
        "total_predicted_units_at_risk": res.total_predicted_units_at_risk,
        "total_actual_expired_units": res.total_actual_expired_units,
        "total_predicted_value_at_risk_usd": res.total_predicted_value_at_risk_usd,
        "total_actual_wastage_value_usd": res.total_actual_wastage_value_usd,
        "total_recoverable_units": res.total_recoverable_units,
        "items": [
            {
                "batch_id": i.batch_id,
                "batch_number": i.batch_number,
                "medicine_name": i.medicine_name,
                "strength": i.strength,
                "department_name": i.department_name,
                "remaining_quantity": i.remaining_quantity,
                "days_until_expiry": i.days_until_expiry,
                "expiry_date": i.expiry_date.isoformat(),
                "wastage_type": i.wastage_type,
                "predicted_unused_at_expiry": i.predicted_unused_at_expiry,
                "actual_expired_units": i.actual_expired_units,
                "recoverable_units": i.recoverable_units,
                "rescue_score": i.rescue_score,
                "risk_tier": i.risk_tier,
                "recommended_action": i.recommended_action,
                "recommended_recipient": (
                    i.recommended_recipient.target_department_name
                    if i.recommended_recipient
                    and i.recommended_recipient.recipient_type == "INTERNAL_DEPARTMENT"
                    else (
                        i.recommended_recipient.target_hospital_name
                        if i.recommended_recipient
                        else None
                    )
                ),
            }
            for i in res.items[: max(1, min(limit, 15))]
        ],
    }


def tool_find_internal_donors(
    db: Session,
    session: ActiveSession,
    medicine_query: str | None = None,
    source_department: str | None = None,
    destination_department: str | None = None,
) -> dict[str, Any]:
    if not _has_perm(session, "inventory:read"):
        return {"authorized": False, "error": "Missing inventory:read permission."}
    dash = redistribution_service.get_internal_transfers_dashboard(db, session.active_hospital)
    src_dept = _resolve_department(db, session.active_hospital.id, source_department) if source_department else None
    dst_dept = _resolve_department(db, session.active_hospital.id, destination_department) if destination_department else None
    med_needle = medicine_query.strip().lower() if medicine_query and medicine_query.strip() else None

    matches: list[dict[str, Any]] = []
    for rec in dash.recommendations:
        if med_needle and med_needle not in rec.medicine_name.lower():
            continue
        if dst_dept and rec.destination_department_id != dst_dept.id:
            continue
        donors = rec.donors
        if src_dept:
            donors = [d for d in donors if d.source_department_id == src_dept.id]
            if not donors:
                continue
        matches.append(
            {
                "medicine_id": rec.medicine_id,
                "medicine_name": rec.medicine_name,
                "strength": rec.strength,
                "destination_department": rec.destination_department_name,
                "recipient_deficit_units": rec.recipient_deficit_units,
                "total_coverable_internally": rec.total_coverable_internally,
                "recipient_days_of_supply": rec.recipient_days_of_supply,
                "donors": [
                    {
                        "source_department": d.source_department_name,
                        "batch_number": d.batch_number,
                        "recommended_qty": d.recommended_allocation_units,
                        "transferable_surplus": d.donor_protection.transferable_surplus,
                        "match_score": d.match_score,
                        "transfer_time_minutes": d.transfer_time_minutes,
                        "reason": (
                            f"Surplus {d.donor_protection.transferable_surplus} u above protected floor "
                            f"{d.donor_protection.total_protected_floor} u (match {d.match_score}/100)"
                        ),
                    }
                    for d in donors[:4]
                ],
            }
        )

    return {
        "tool": "find_internal_donors",
        "hospital_code": session.active_hospital.code,
        "source_filter": src_dept.name if src_dept else source_department,
        "destination_filter": dst_dept.name if dst_dept else destination_department,
        "medicine_query": medicine_query,
        "retrieved_at": _now_iso(),
        "can_supply": len(matches) > 0,
        "matches": matches[:10],
    }


def tool_find_external_donors(
    db: Session,
    session: ActiveSession,
    medicine_query: str | None = None,
) -> dict[str, Any]:
    """
    Search external hospital donors using ONLY shareable transferable surplus
    (strictly respecting peer hospital privacy boundaries).
    """
    if not _has_perm(session, "inventory:read"):
        return {"authorized": False, "error": "Missing inventory:read permission."}
    ex = inter_hospital_service.get_smart_medicine_exchange(
        db, active_hospital=session.active_hospital, only_unresolved=False
    )
    med_needle = medicine_query.strip().lower() if medicine_query and medicine_query.strip() else None

    plans: list[dict[str, Any]] = []
    for p in ex.plans:
        if med_needle and med_needle not in p.medicine_name.lower():
            continue
        plans.append(
            {
                "medicine_id": p.medicine_id,
                "medicine_name": p.medicine_name,
                "strength": p.strength,
                "hospital_deficit_units": p.total_hospital_deficit_units,
                "internally_coverable_units": p.internal_redistribution_coverable_units,
                "unresolved_deficit_units": p.unresolved_external_deficit_units,
                "external_coverable_units": p.external_coverable_units,
                "selected_donors": [
                    {
                        "hospital_code": d.source_hospital_code,
                        "hospital_name": d.source_hospital_name,
                        "allocated_qty": d.allocated_units,
                        "shareable_surplus": d.transferable_surplus_units,
                        "distance_km": d.distance_km,
                        "estimated_transit_hours": d.estimated_transit_hours,
                        "transport_cost_usd": d.transport_cost_usd,
                        "match_score": d.match_score,
                        "selection_reason": d.selection_reason,
                    }
                    for d in p.selected_donors[:4]
                ],
                "rejected_donors": [
                    {
                        "hospital_code": r.hospital_code,
                        "hospital_name": r.hospital_name,
                        "reason": r.explanation,
                    }
                    for r in p.rejected_donors[:3]
                ],
            }
        )

    # Also check network directory shareable surplus if medicine wasn't in active shortage plans
    network_donors: list[dict[str, Any]] = []
    if med_needle and not plans:
        net = inter_hospital_service.get_hospital_network_directory(
            db, active_hospital=session.active_hospital, medicine_query=medicine_query, only_available=True
        )
        for node in net.nodes:
            if node.is_active_hospital:
                continue
            for item in node.shareable_medicines:
                if med_needle in item.medicine_name.lower():
                    network_donors.append(
                        {
                            "hospital_code": node.code,
                            "hospital_name": node.name,
                            "medicine_name": item.medicine_name,
                            "strength": item.strength,
                            "shareable_surplus": item.shareable_surplus_units,
                            "distance_km": node.distance_km,
                            "estimated_transit_hours": node.estimated_transit_hours,
                            "reliability_pct": node.reliability_pct,
                        }
                    )

    return {
        "tool": "find_external_donors",
        "hospital_code": session.active_hospital.code,
        "medicine_query": medicine_query,
        "retrieved_at": _now_iso(),
        "exchange_plans": plans[:8],
        "network_surplus_donors": network_donors[:8],
    }


def tool_get_transfer_status(
    db: Session,
    session: ActiveSession,
    transfer_code: str | None = None,
    direction: str | None = None,
    status: str | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    if not _has_perm(session, "transfers:read"):
        return {"authorized": False, "error": "Missing transfers:read permission."}
    ext = inter_hospital_service.list_external_transfers(
        db,
        active_hospital=session.active_hospital,
        direction=direction,
        status_filter=status,
    )
    if transfer_code:
        needle = transfer_code.strip().lower()
        ext = [t for t in ext if needle in t.transfer_code.lower()]

    intra_dash = redistribution_service.get_internal_transfers_dashboard(db, session.active_hospital)
    intra_list = intra_dash.transfers
    if transfer_code:
        needle = transfer_code.strip().lower()
        intra_list = [t for t in intra_list if needle in t.transfer_code.lower()]
    if status:
        intra_list = [t for t in intra_list if t.status == status.upper()]

    return {
        "tool": "get_transfer_status",
        "hospital_code": session.active_hospital.code,
        "retrieved_at": _now_iso(),
        "external_transfers": [
            {
                "transfer_code": t.transfer_code,
                "direction": t.direction_for_active_hospital,
                "medicine_name": t.medicine_name,
                "source_hospital": t.source_hospital_name,
                "destination_hospital": t.destination_hospital_name,
                "quantity_requested": t.quantity_requested,
                "quantity_approved": t.quantity_approved,
                "status": t.status,
                "urgency": t.urgency,
                "estimated_transit_hours": t.estimated_transit_hours,
            }
            for t in ext[:limit]
        ],
        "internal_transfers": [
            {
                "transfer_code": t.transfer_code,
                "medicine_name": t.medicine_name,
                "source_department": t.source_department_name,
                "destination_department": t.destination_department_name,
                "quantity_requested": t.quantity_requested,
                "status": t.status,
            }
            for t in intra_list[:limit]
        ],
    }


def tool_get_procurement_recommendations(
    db: Session,
    session: ActiveSession,
    horizon_days: int = 30,
    urgency: str | None = None,
    medicine_query: str | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    if not _has_perm(session, "orders:read"):
        return {"authorized": False, "error": "Missing orders:read permission."}
    plan = procurement_service.get_procurement_plan(
        db,
        active_hospital=session.active_hospital,
        horizon_days=max(7, min(int(horizon_days or 30), 90)),
        urgency_filter=urgency,
        search=medicine_query,
        include_covered=False,
    )
    return {
        "tool": "get_procurement_recommendations",
        "hospital_code": plan.hospital_code,
        "horizon_days": plan.horizon_days,
        "retrieved_at": _now_iso(),
        "summary": {
            "recommendations_count": plan.summary.recommendations_count,
            "urgent_recommendations_count": plan.summary.urgent_recommendations_count,
            "parallel_urgent_count": plan.summary.parallel_urgent_count,
            "total_recommended_units": plan.summary.total_recommended_units,
            "estimated_total_budget_usd": plan.summary.estimated_total_budget_usd,
        },
        "items": [
            {
                "medicine_id": r.medicine_id,
                "medicine_name": r.medicine_name,
                "strength": r.strength,
                "urgency_level": r.urgency_level,
                "decision_path": r.decision_path,
                "recommended_order_qty": r.recommended_order_qty,
                "recommended_order_date": r.recommended_order_date.isoformat(),
                "expected_delivery_date": r.expected_delivery_date.isoformat(),
                "preferred_supplier": r.preferred_supplier_name,
                "supplier_reliability": r.preferred_supplier_reliability,
                "estimated_purchase_cost_usd": r.estimated_purchase_cost_usd,
                "shortage_risk_if_no_action": r.shortage_risk_if_no_action,
                "quantity_explanation": r.quantity_explanation,
            }
            for r in plan.recommendations[: max(1, min(limit, 12))]
        ],
    }


def tool_get_supplier_information(
    db: Session,
    session: ActiveSession,
    supplier_query: str | None = None,
    cold_chain_only: bool = False,
) -> dict[str, Any]:
    if not _has_perm(session, "suppliers:read"):
        return {"authorized": False, "error": "Missing suppliers:read permission."}
    scorecards, _ = procurement_service._build_supplier_scorecards(
        db, session.active_hospital, date.today()
    )
    if cold_chain_only:
        scorecards = [s for s in scorecards if s.cold_chain_capable]
    if supplier_query and supplier_query.strip():
        needle = supplier_query.strip().lower()
        scorecards = [
            s
            for s in scorecards
            if needle in s.supplier_name.lower() or needle in s.supplier_code.lower()
        ]
    return {
        "tool": "get_supplier_information",
        "hospital_code": session.active_hospital.code,
        "retrieved_at": _now_iso(),
        "suppliers": [
            {
                "supplier_code": s.supplier_code,
                "supplier_name": s.supplier_name,
                "contract_tier": s.contract_tier,
                "cold_chain_capable": s.cold_chain_capable,
                "distance_km": s.distance_km,
                "avg_lead_time_days": s.avg_lead_time_days,
                "effective_lead_time_days": s.effective_lead_time_days,
                "avg_delay_days": s.avg_delay_days,
                "on_time_rate_pct": s.on_time_rate_pct,
                "fulfilment_rate_pct": s.fulfilment_rate_pct,
                "reliability_score": s.reliability_score,
            }
            for s in scorecards
        ],
    }


def tool_get_impact_metrics(
    db: Session,
    session: ActiveSession,
) -> dict[str, Any]:
    if not _has_perm(session, "inventory:read"):
        return {"authorized": False, "error": "Missing inventory:read permission."}
    from app.api.v1.intelligence import get_impact_analytics

    impact = get_impact_analytics(session=session, db=db)
    return {
        "tool": "get_impact_metrics",
        "hospital_code": impact.hospital_code,
        "retrieved_at": _now_iso(),
        "units_dispensed_90d": impact.units_dispensed_90d,
        "stockout_events_90d": impact.stockout_events_90d,
        "fulfillment_rate_pct": impact.fulfillment_rate_pct,
        "value_protected_by_transfers_usd": impact.value_protected_by_transfers_usd,
        "expiry_value_at_risk_usd": impact.expiry_value_at_risk_usd,
        "avg_supplier_lead_time_days": impact.avg_supplier_lead_time_days,
    }


def tool_explain_recommendation(
    db: Session,
    session: ActiveSession,
    recommendation_type: str,
    medicine_query: str | None = None,
    medicine_id: int | None = None,
    batch_id: int | None = None,
    department_id: int | None = None,
) -> dict[str, Any]:
    """
    Produce transparent, evidence-backed explanations using actual calculation inputs,
    constraints, alternatives considered, and predicted outcomes if no action is taken.
    """
    rtype = recommendation_type.lower().strip()
    retrieved_at = _now_iso()

    if rtype == "stockout":
        if not _has_perm(session, "inventory:read"):
            return {"authorized": False, "error": "Missing inventory:read permission."}
        from app.api.v1.intelligence import _compute_scoped_forecasts

        _, pairs = _compute_scoped_forecasts(
            db,
            session.active_hospital,
            horizon_days=30,
            department_id=department_id,
            medicine_id_filter=medicine_id,
        )
        target = None
        if pairs:
            if medicine_query:
                needle = medicine_query.lower()
                target = next((p[0] for p in pairs if needle in p[0].medicine_name.lower()), pairs[0][0])
            else:
                target = pairs[0][0]
        if not target:
            return {"tool": "explain_recommendation", "found": False, "retrieved_at": retrieved_at}
        return {
            "tool": "explain_recommendation",
            "found": True,
            "recommendation_type": "stockout",
            "retrieved_at": retrieved_at,
            "subject": f"{target.medicine_name} ({target.strength})",
            "calculation_inputs": {
                "usable_stock": target.units_on_hand,
                "confirmed_incoming_units": target.confirmed_incoming_units,
                "expiring_within_30d": target.expiring_within_horizon_units,
                "ma_7": target.ma_7,
                "ma_30": target.ma_30,
                "ewma_daily": target.ewma_daily,
                "forecast_daily_avg": target.forecast_daily_avg,
                "safety_stock": max(target.configured_safety_stock, target.calculated_safety_stock),
                "supplier_lead_time_days": target.supplier_lead_time_days,
            },
            "constraints": [
                f"Trend: {target.trend_direction} ({target.trend_slope_weekly_pct}%/wk)",
                f"Confidence: {target.confidence_level} ({target.confidence_score}%)",
                f"Urgency Score: {target.urgency_score}/100 ({target.risk_level})",
            ],
            "predicted_outcome_if_no_action": (
                f"{target.predicted_stockout_date.isoformat()} stockout predicted "
                f"({target.days_of_supply} days of usable supply remaining)."
                if target.predicted_stockout_date
                else f"Projected ending stock of {target.projected_ending_stock} units over 30 days."
            ),
            "decision_summary": {
                "what_is_the_problem": (
                    f"{target.medicine_name} ({target.strength}) is at {target.risk_level} shortage risk."
                    if target.risk_level in {"CRITICAL", "HIGH", "WATCH"}
                    else f"{target.medicine_name} ({target.strength}) stock is currently {target.risk_level}."
                ),
                "why_is_it_happening": target.risk_explanation or (
                    f"Usable stock is {target.units_on_hand} {target.unit_of_measure}s against "
                    f"{target.forecast_daily_avg:.1f}/day predicted usage and {target.supplier_lead_time_days:.0f}d lead time."
                ),
                "what_action_is_recommended": target.recommended_action,
                "how_much_medicine_is_required": (
                    f"{target.recommended_order_qty} {target.unit_of_measure}(s)"
                    if target.recommended_order_qty > 0
                    else "0 additional units currently required"
                ),
                "why_is_the_recommendation_safe": (
                    f"Sized to cover the {target.supplier_lead_time_days:.0f}-day lead time plus safety stock "
                    f"({max(target.configured_safety_stock, target.calculated_safety_stock)} units) and "
                    f"confirmed incoming deliveries ({target.confirmed_incoming_units} units), requiring human approval."
                ),
            },
            "recommended_action": target.recommended_action,
        }

    if rtype == "expiry":
        if not _has_perm(session, "inventory:read"):
            return {"authorized": False, "error": "Missing inventory:read permission."}
        res = expiry_rescue_service.get_predictive_expiry_rescue(
            db, active_hospital=session.active_hospital, window_days=90, search=medicine_query
        )
        target = None
        if batch_id is not None:
            target = next((i for i in res.items if i.batch_id == batch_id), None)
        if target is None and res.items:
            target = res.items[0]
        if not target:
            return {"tool": "explain_recommendation", "found": False, "retrieved_at": retrieved_at}
        rec = target.recommended_recipient
        return {
            "tool": "explain_recommendation",
            "found": True,
            "recommendation_type": "expiry",
            "retrieved_at": retrieved_at,
            "subject": f"{target.medicine_name} — Batch {target.batch_number}",
            "calculation_inputs": {
                "department": target.department_name,
                "remaining_quantity": target.remaining_quantity,
                "days_until_expiry": target.days_until_expiry,
                "earlier_competing_batches": target.earlier_competing_batches_count,
                "earlier_competing_units": target.earlier_competing_units,
                "forecast_consumption_before_expiry": target.forecast_consumption_before_expiry,
                "predicted_unused_at_expiry": target.predicted_unused_at_expiry,
                "donor_safety_stock_cap": target.donor_safety_stock_cap,
                "rescue_score": target.rescue_score,
                "score_breakdown": target.score_breakdown,
            },
            "constraints": [
                f"Wastage classification: {target.wastage_type}",
                f"Cold-chain required: {target.cold_chain_required}",
                "Internal sister departments evaluated before external peer hospitals.",
            ],
            "alternatives_and_selection": (
                rec.selection_reason if rec else target.recommended_action
            ),
            "predicted_outcome_if_no_action": (
                f"{target.actual_expired_units} units are already expired (${target.actual_wastage_value_usd:.2f} actual wastage)."
                if target.wastage_type == "ACTUAL_WASTAGE"
                else f"Without rescue, {target.predicted_unused_at_expiry} units (${target.predicted_wastage_value_usd:.2f}) are predicted to expire unused on {target.expiry_date.isoformat()}."
            ),
            "decision_summary": {
                "what_is_the_problem": (
                    f"Batch {target.batch_number} of {target.medicine_name} in {target.department_name} "
                    f"has {target.predicted_unused_at_expiry} units at risk of expiring unused."
                ),
                "why_is_it_happening": (
                    f"{target.earlier_competing_units} earlier-expiring units compete for consumption "
                    f"before {target.expiry_date.isoformat()} ({target.days_until_expiry} days left)."
                ),
                "what_action_is_recommended": target.recommended_action,
                "how_much_medicine_is_required": (
                    f"{rec.recommended_transfer_qty} units to {rec.target_department_name or rec.target_hospital_name}"
                    if rec
                    else f"{target.predicted_unused_at_expiry} at-risk units"
                ),
                "why_is_the_recommendation_safe": (
                    f"Keeps donor safety stock protected (cap {target.donor_safety_stock_cap} units), "
                    f"verifies recipient demand before expiry, and requires pharmacist approval."
                ),
            },
            "recommended_action": target.recommended_action,
        }

    if rtype == "internal_transfer":
        if not _has_perm(session, "inventory:read"):
            return {"authorized": False, "error": "Missing inventory:read permission."}
        dash = redistribution_service.get_internal_transfers_dashboard(db, session.active_hospital)
        target = None
        for rec in dash.recommendations:
            if medicine_id and rec.medicine_id == medicine_id and (not department_id or rec.destination_department_id == department_id):
                target = rec
                break
            if medicine_query and medicine_query.lower() in rec.medicine_name.lower():
                target = rec
                break
        if target is None and dash.recommendations:
            target = dash.recommendations[0]
        if not target:
            return {"tool": "explain_recommendation", "found": False, "retrieved_at": retrieved_at}
        return {
            "tool": "explain_recommendation",
            "found": True,
            "recommendation_type": "internal_transfer",
            "retrieved_at": retrieved_at,
            "subject": f"{target.medicine_name} -> {target.destination_department_name}",
            "calculation_inputs": {
                "recipient_usable_stock": target.recipient_usable_stock,
                "recipient_forecast_daily": target.recipient_forecast_daily,
                "recipient_deficit_units": target.recipient_deficit_units,
                "total_coverable_internally": target.total_coverable_internally,
                "external_fallback_needed": target.external_fallback_needed_units,
            },
            "constraints": [
                "Donor forecast demand, minimum safety stock, emergency reserve, and active reservations are strictly protected.",
                "FEFO near-expiry lots prioritized only if recipient can safely consume before expiry.",
            ],
            "alternatives_and_selection": [
                {
                    "donor": d.source_department_name,
                    "batch": d.batch_number,
                    "qty": d.recommended_allocation_units,
                    "match_score": d.match_score,
                    "reason": (
                        f"Surplus {d.donor_protection.transferable_surplus} u above protected floor "
                        f"{d.donor_protection.total_protected_floor} u"
                    ),
                }
                for d in target.donors[:4]
            ],
            "predicted_outcome_if_no_action": (
                f"{target.destination_department_name} faces stockout on {target.recipient_predicted_stockout_date.isoformat()} "
                f"({target.recipient_days_of_supply}d supply left) if internal transfer is not approved."
                if target.recipient_predicted_stockout_date
                else f"{target.destination_department_name} remains in a {target.recipient_deficit_units}-unit deficit below safety stock."
            ),
            "decision_summary": {
                "what_is_the_problem": (
                    f"{target.destination_department_name} is short on {target.medicine_name} "
                    f"({target.recipient_usable_stock} units left, {target.recipient_days_of_supply} days of supply)."
                ),
                "why_is_it_happening": (
                    f"Daily usage is {target.recipient_forecast_daily:.1f} units/day against safety stock, "
                    f"creating a {target.recipient_deficit_units}-unit deficit."
                ),
                "what_action_is_recommended": f"Transfer stock internally from {target.donors[0].source_department_name}." if target.donors else target.reason,
                "how_much_medicine_is_required": f"{target.total_coverable_internally} units coverable internally (of {target.recipient_deficit_units} needed).",
                "why_is_the_recommendation_safe": (
                    "Each donor department keeps its full forecast demand, safety stock, emergency reserve, "
                    "and existing reservations, and human approval is required before stock moves."
                ),
            },
            "recommended_action": target.reason,
        }

    if rtype == "external_exchange":
        if not _has_perm(session, "inventory:read"):
            return {"authorized": False, "error": "Missing inventory:read permission."}
        ex = inter_hospital_service.get_smart_medicine_exchange(
            db, active_hospital=session.active_hospital, only_unresolved=False
        )
        target = None
        for p in ex.plans:
            if medicine_id and p.medicine_id == medicine_id:
                target = p
                break
            if medicine_query and medicine_query.lower() in p.medicine_name.lower():
                target = p
                break
        if target is None and ex.plans:
            target = ex.plans[0]
        if not target:
            return {"tool": "explain_recommendation", "found": False, "retrieved_at": retrieved_at}
        return {
            "tool": "explain_recommendation",
            "found": True,
            "recommendation_type": "external_exchange",
            "retrieved_at": retrieved_at,
            "subject": f"{target.medicine_name} ({target.strength})",
            "calculation_inputs": {
                "hospital_deficit_units": target.total_hospital_deficit_units,
                "internally_coverable_units": target.internal_redistribution_coverable_units,
                "unresolved_deficit_units": target.unresolved_external_deficit_units,
                "external_coverable_units": target.external_coverable_units,
                "days_of_supply": target.active_hospital_days_of_supply,
            },
            "constraints": [
                "Intra-hospital redistribution evaluated first before external hospitals.",
                "Donor hospitals retain forecast demand, safety stock, emergency reserve, and active reservations.",
                "Cold-chain compatibility, transit time, and expiry buffers validated.",
            ],
            "selected_donors": [
                {
                    "hospital": d.source_hospital_name,
                    "qty": d.allocated_units,
                    "distance_km": d.distance_km,
                    "transit_hours": d.estimated_transit_hours,
                    "reason": d.selection_reason,
                }
                for d in target.selected_donors[:4]
            ],
            "rejected_alternatives": [
                {"hospital": r.hospital_name, "reason": r.explanation}
                for r in target.rejected_donors[:4]
            ],
            "predicted_outcome_if_no_action": (
                f"Unresolved deficit of {target.unresolved_external_deficit_units} units leaves "
                f"{session.active_hospital.name} with {target.active_hospital_days_of_supply}d supply; "
                "rejection triggers automatic rematching or urgent procurement."
            ),
            "decision_summary": {
                "what_is_the_problem": (
                    f"{session.active_hospital.name} has an unresolved shortage of {target.medicine_name} ({target.strength})."
                ),
                "why_is_it_happening": (
                    f"Total deficit is {target.total_hospital_deficit_units} units; internal departments can cover "
                    f"{target.internal_redistribution_coverable_units} units, leaving {target.unresolved_external_deficit_units} units."
                ),
                "what_action_is_recommended": (
                    f"Request {target.external_coverable_units} units from peer network hospital(s)."
                    if target.selected_donors
                    else target.internal_priority_note
                ),
                "how_much_medicine_is_required": f"{target.unresolved_external_deficit_units} units needed externally.",
                "why_is_the_recommendation_safe": (
                    "Donors only share verified surplus above their own demand, safety stock, and reserves; "
                    "cold-chain, transit time, and expiry buffers are validated, and donor approval is mandatory."
                ),
            },
            "recommended_action": target.internal_priority_note,
        }

    if rtype == "procurement":
        if not _has_perm(session, "orders:read"):
            return {"authorized": False, "error": "Missing orders:read permission."}
        plan = procurement_service.get_procurement_plan(
            db, active_hospital=session.active_hospital, horizon_days=30, include_covered=True
        )
        target = None
        for r in plan.recommendations:
            if medicine_id and r.medicine_id == medicine_id:
                target = r
                break
            if medicine_query and medicine_query.lower() in r.medicine_name.lower():
                target = r
                break
        if target is None and plan.recommendations:
            target = plan.recommendations[0]
        if not target:
            return {"tool": "explain_recommendation", "found": False, "retrieved_at": retrieved_at}
        return {
            "tool": "explain_recommendation",
            "found": True,
            "recommendation_type": "procurement",
            "retrieved_at": retrieved_at,
            "subject": f"{target.medicine_name} ({target.strength})",
            "calculation_inputs": {
                "forecast_daily_avg": target.forecast_daily_avg,
                "current_usable_stock": target.current_usable_stock,
                "expiring_within_horizon": target.expiring_within_horizon_units,
                "min_safety_stock": target.min_safety_stock,
                "emergency_reserve": target.emergency_reserve_units,
                "confirmed_incoming_po_units": target.confirmed_incoming_po_units,
                "approved_incoming_transfer_units": target.approved_incoming_transfer_units,
                "feasible_intra_hospital_units": target.feasible_intra_hospital_units,
                "feasible_inter_hospital_units": target.feasible_inter_hospital_units,
                "recommended_order_qty": target.recommended_order_qty,
                "estimated_purchase_cost_usd": target.estimated_purchase_cost_usd,
            },
            "constraints": [
                f"Decision path: {target.decision_path}",
                f"Preferred supplier: {target.preferred_supplier_name} (Reliability {target.preferred_supplier_reliability}/100, {target.preferred_supplier_lead_days}d eff. lead)",
                "Unapproved draft POs are excluded from confirmed incoming stock.",
            ],
            "alternatives_and_selection": [
                {
                    "supplier": o.supplier_name,
                    "eligible": o.eligible,
                    "reliability": o.reliability_score,
                    "effective_lead_days": o.effective_lead_time_days,
                    "est_total_usd": o.estimated_total_cost_usd,
                    "ineligible_reason": o.ineligible_reason,
                }
                for o in target.supplier_options[:4]
            ],
            "predicted_outcome_if_no_action": target.shortage_risk_if_no_action,
            "decision_summary": {
                "what_is_the_problem": f"{target.medicine_name} ({target.strength}) requires external replenishment.",
                "why_is_it_happening": (
                    f"After accounting for {target.current_usable_stock} usable units, "
                    f"{target.feasible_intra_hospital_units} internal and {target.feasible_inter_hospital_units} external transfer units, "
                    f"and {target.confirmed_incoming_po_units} confirmed incoming PO units, unmet demand remains."
                ),
                "what_action_is_recommended": (
                    f"Create a purchase order with {target.preferred_supplier_name} "
                    f"(est. {target.preferred_supplier_lead_days} days delivery)."
                ),
                "how_much_medicine_is_required": f"{target.recommended_order_qty} units (est. ${target.estimated_purchase_cost_usd:.2f}).",
                "why_is_the_recommendation_safe": (
                    "Only recommends net unmet demand after redistribution, excludes unapproved draft POs from guaranteed stock, "
                    "and requires human approval before ordering."
                ),
            },
            "recommended_action": target.quantity_explanation,
        }

    return {"tool": "explain_recommendation", "found": False, "error": f"Unknown type '{rtype}'."}


# Tool registry & Gemini functionDeclarations schema
TOOL_DISPATCH = {
    "get_hospital_inventory": tool_get_hospital_inventory,
    "get_department_inventory": tool_get_department_inventory,
    "search_medicine": tool_search_medicine,
    "get_stockout_predictions": tool_get_stockout_predictions,
    "get_surplus_inventory": tool_get_surplus_inventory,
    "get_expiry_risks": tool_get_expiry_risks,
    "find_internal_donors": tool_find_internal_donors,
    "find_external_donors": tool_find_external_donors,
    "get_transfer_status": tool_get_transfer_status,
    "get_procurement_recommendations": tool_get_procurement_recommendations,
    "get_supplier_information": tool_get_supplier_information,
    "get_impact_metrics": tool_get_impact_metrics,
    "explain_recommendation": tool_explain_recommendation,
}


class _ToolArgsBase(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _HospitalInvArgs(_ToolArgsBase):
    medicine_query: str | None = Field(default=None, max_length=120)
    status: str | None = Field(default=None, max_length=32)
    limit: int = Field(default=12, ge=1, le=20)


class _DeptInvArgs(_ToolArgsBase):
    department: str = Field(..., min_length=1, max_length=80)
    medicine_query: str | None = Field(default=None, max_length=120)
    limit: int = Field(default=12, ge=1, le=20)


class _SearchMedArgs(_ToolArgsBase):
    query: str = Field(..., min_length=1, max_length=120)


class _StockoutPredArgs(_ToolArgsBase):
    horizon_days: int = Field(default=30, ge=7, le=30)
    department: str | None = Field(default=None, max_length=80)
    risk: str | None = Field(default=None, max_length=24)
    limit: int = Field(default=10, ge=1, le=20)


class _SurplusInvArgs(_ToolArgsBase):
    medicine_query: str | None = Field(default=None, max_length=120)
    department: str | None = Field(default=None, max_length=80)
    limit: int = Field(default=10, ge=1, le=20)


class _ExpiryRiskArgs(_ToolArgsBase):
    window_days: int = Field(default=30, ge=7, le=365)
    risk: str | None = Field(default=None, max_length=24)
    medicine_query: str | None = Field(default=None, max_length=120)
    limit: int = Field(default=10, ge=1, le=20)


class _InternalDonorArgs(_ToolArgsBase):
    medicine_query: str | None = Field(default=None, max_length=120)
    source_department: str | None = Field(default=None, max_length=80)
    destination_department: str | None = Field(default=None, max_length=80)


class _ExternalDonorArgs(_ToolArgsBase):
    medicine_query: str | None = Field(default=None, max_length=120)


class _TransferStatusArgs(_ToolArgsBase):
    transfer_code: str | None = Field(default=None, max_length=48)
    direction: str | None = Field(default=None, max_length=24)
    status: str | None = Field(default=None, max_length=32)
    limit: int = Field(default=10, ge=1, le=20)


class _ProcurementArgs(_ToolArgsBase):
    horizon_days: int = Field(default=30, ge=7, le=90)
    urgency: str | None = Field(default=None, max_length=24)
    medicine_query: str | None = Field(default=None, max_length=120)
    limit: int = Field(default=10, ge=1, le=20)


class _SupplierArgs(_ToolArgsBase):
    supplier_query: str | None = Field(default=None, max_length=120)
    cold_chain_only: bool = False


class _ImpactArgs(_ToolArgsBase):
    pass


class _ExplainArgs(_ToolArgsBase):
    recommendation_type: str = Field(..., min_length=1, max_length=32)
    medicine_query: str | None = Field(default=None, max_length=120)
    medicine_id: int | None = Field(default=None, ge=1)
    batch_id: int | None = Field(default=None, ge=1)
    department_id: int | None = Field(default=None, ge=1)


TOOL_ARG_SCHEMAS: dict[str, type[_ToolArgsBase]] = {
    "get_hospital_inventory": _HospitalInvArgs,
    "get_department_inventory": _DeptInvArgs,
    "search_medicine": _SearchMedArgs,
    "get_stockout_predictions": _StockoutPredArgs,
    "get_surplus_inventory": _SurplusInvArgs,
    "get_expiry_risks": _ExpiryRiskArgs,
    "find_internal_donors": _InternalDonorArgs,
    "find_external_donors": _ExternalDonorArgs,
    "get_transfer_status": _TransferStatusArgs,
    "get_procurement_recommendations": _ProcurementArgs,
    "get_supplier_information": _SupplierArgs,
    "get_impact_metrics": _ImpactArgs,
    "explain_recommendation": _ExplainArgs,
}


def validate_and_execute_tool(
    db: Session,
    session: ActiveSession,
    tool_name: str,
    raw_args: Any,
) -> dict[str, Any]:
    """Strictly validate model-supplied tool name and arguments before execution."""
    fn = TOOL_DISPATCH.get(tool_name)
    schema = TOOL_ARG_SCHEMAS.get(tool_name)
    if fn is None or schema is None:
        return {"authorized": False, "error": f"Disallowed or unknown tool '{tool_name}'."}
    if raw_args is None:
        raw_args = {}
    if not isinstance(raw_args, dict):
        return {"authorized": False, "error": "Invalid tool arguments: expected JSON object."}
    try:
        validated = schema.model_validate(raw_args)
    except ValidationError:
        return {"authorized": False, "error": f"Invalid arguments for tool '{tool_name}'."}
    return fn(db, session, **validated.model_dump())

GEMINI_FUNCTION_DECLARATIONS: list[dict[str, Any]] = [
    {
        "name": "get_hospital_inventory",
        "description": "Retrieve current hospital-wide usable and expired inventory totals across departments, optionally filtered by medicine name or stock status (SURPLUS, HEALTHY, AT_RISK, SHORTAGE).",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "medicine_query": {"type": "STRING"},
                "status": {"type": "STRING"},
                "limit": {"type": "INTEGER"},
            },
        },
    },
    {
        "name": "get_department_inventory",
        "description": "Retrieve inventory for a specific department inside the active hospital (Central Pharmacy, Cardiology, Emergency, ICU, OPD 1, OPD 2).",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "department": {"type": "STRING"},
                "medicine_query": {"type": "STRING"},
                "limit": {"type": "INTEGER"},
            },
            "required": ["department"],
        },
    },
    {
        "name": "search_medicine",
        "description": "Search for a specific medicine by brand name, generic name, NDC, or class in the active hospital inventory.",
        "parameters": {
            "type": "OBJECT",
            "properties": {"query": {"type": "STRING"}},
            "required": ["query"],
        },
    },
    {
        "name": "get_stockout_predictions",
        "description": "Get predictive stockout forecasts over 7, 14, or 30 days for the active hospital or a specific department.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "horizon_days": {"type": "INTEGER"},
                "department": {"type": "STRING"},
                "risk": {"type": "STRING"},
                "limit": {"type": "INTEGER"},
            },
        },
    },
    {
        "name": "get_surplus_inventory",
        "description": "Find departments inside the active hospital holding transferable surplus stock of a medicine.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "medicine_query": {"type": "STRING"},
                "department": {"type": "STRING"},
                "limit": {"type": "INTEGER"},
            },
        },
    },
    {
        "name": "get_expiry_risks",
        "description": "Get batch-level FEFO expiry risks, predicted wastage vs actual expired stock, and rescue scores.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "window_days": {"type": "INTEGER"},
                "risk": {"type": "STRING"},
                "medicine_query": {"type": "STRING"},
                "limit": {"type": "INTEGER"},
            },
        },
    },
    {
        "name": "find_internal_donors",
        "description": "Find feasible intra-hospital donor departments that can safely supply a recipient department without creating a donor shortage.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "medicine_query": {"type": "STRING"},
                "source_department": {"type": "STRING"},
                "destination_department": {"type": "STRING"},
            },
        },
    },
    {
        "name": "find_external_donors",
        "description": "Find external peer hospitals with shareable surplus that can supply an unresolved shortage, with selection and rejection reasons.",
        "parameters": {
            "type": "OBJECT",
            "properties": {"medicine_query": {"type": "STRING"}},
        },
    },
    {
        "name": "get_transfer_status",
        "description": "Check status of internal and external transfer requests for the active hospital.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "transfer_code": {"type": "STRING"},
                "direction": {"type": "STRING"},
                "status": {"type": "STRING"},
                "limit": {"type": "INTEGER"},
            },
        },
    },
    {
        "name": "get_procurement_recommendations",
        "description": "Get centralized procurement recommendations (quantities, urgency, order/delivery dates, preferred suppliers, estimated budget).",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "horizon_days": {"type": "INTEGER"},
                "urgency": {"type": "STRING"},
                "medicine_query": {"type": "STRING"},
                "limit": {"type": "INTEGER"},
            },
        },
    },
    {
        "name": "get_supplier_information",
        "description": "Get contracted supplier reliability scores, lead times, average delays, fulfilment rates, and cold-chain capabilities.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "supplier_query": {"type": "STRING"},
                "cold_chain_only": {"type": "BOOLEAN"},
            },
        },
    },
    {
        "name": "get_impact_metrics",
        "description": "Get 90-day supply reliability, stockout events, fulfillment rate, transfer value protected, and expiry value at risk.",
        "parameters": {"type": "OBJECT", "properties": {}},
    },
    {
        "name": "explain_recommendation",
        "description": "Explain why a stockout, expiry, internal_transfer, external_exchange, or procurement recommendation was generated using actual inputs, constraints, alternatives, and no-action outcome.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "recommendation_type": {"type": "STRING"},
                "medicine_query": {"type": "STRING"},
                "medicine_id": {"type": "INTEGER"},
                "batch_id": {"type": "INTEGER"},
                "department_id": {"type": "INTEGER"},
            },
            "required": ["recommendation_type"],
        },
    },
]
