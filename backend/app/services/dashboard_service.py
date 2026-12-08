"""
Overview & Telemetry aggregation service.
Separates dashboard business logic and 3-factor department health scoring from the API router.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from app.api.deps import ActiveSession
from app.models import (
    AuditLog,
    DailyConsumption,
    Department,
    Hospital,
    InventoryBatch,
    Medicine,
    PurchaseOrder,
    TransferRequest,
)
from app.schemas.auth import HospitalBrief
from app.schemas.dashboard import (
    DashboardOverviewResponse,
    DataFreshnessSummary,
    DepartmentHealthSummary,
    InventoryHealthBucket,
    OverviewSummaryKPIs,
    PriorityActionItem,
)

HEALTH_BUCKETS = [
    ("ACTIVE", "Healthy"),
    ("LOW_STOCK", "Low Stock"),
    ("CRITICAL_LOW", "Critical Low"),
    ("EXPIRING_SOON", "Expiring ≤30d"),
    ("EXPIRED", "Expired"),
]

_CRIT_WEIGHT = {"CRITICAL": 30, "HIGH": 20, "MEDIUM": 12, "STANDARD": 6}


def _compute_department_health(
    departments: list[Department],
    batches: list[InventoryBatch],
    dept_usage_30d: dict[int, int],
    today: date,
) -> list[DepartmentHealthSummary]:
    """Compute transparent 3-factor health scores (Shortage 40 + Expiry 30 + Coverage 30)."""
    dept_batches: dict[int, list[InventoryBatch]] = defaultdict(list)
    for batch in batches:
        dept_batches[batch.department_id].append(batch)

    summaries: list[DepartmentHealthSummary] = []
    for dept in departments:
        dbatches = dept_batches[dept.id]
        total_lots = max(len(dbatches), 1)
        low_or_crit = sum(1 for b in dbatches if b.status in {"LOW_STOCK", "CRITICAL_LOW"})
        expired_cnt = sum(1 for b in dbatches if (b.expiry_date - today).days <= 0)
        expiring_30d_cnt = sum(1 for b in dbatches if 0 < (b.expiry_date - today).days <= 30)
        at_risk = sum(
            1
            for b in dbatches
            if b.status in {"LOW_STOCK", "CRITICAL_LOW", "EXPIRING_SOON", "EXPIRED"}
        )
        units = sum(b.quantity_on_hand for b in dbatches)
        unexpired_units = sum(
            b.quantity_on_hand for b in dbatches if (b.expiry_date - today).days > 0
        )
        consumed_30d = dept_usage_30d.get(dept.id, 0)
        daily_burn = consumed_30d / 30.0

        if not dbatches:
            shortage_pts, expiry_pts, coverage_pts = 40, 30, 30
        else:
            shortage_pts = max(0, 40 - min(40, round((low_or_crit / total_lots) * 65)))
            expiry_pts = max(
                0, 30 - min(30, round(((expired_cnt * 1.5 + expiring_30d_cnt) / total_lots) * 50))
            )
            dept_dos = (unexpired_units / daily_burn) if daily_burn > 0 else 30.0
            coverage_pts = max(6, min(30, round((dept_dos / 21.0) * 30)))

        score = max(0, min(100, shortage_pts + expiry_pts + coverage_pts))
        h_status = "OPTIMAL" if score >= 80 else ("WATCH" if score >= 62 else "AT_RISK")
        explanation = (
            f"Shortage {shortage_pts}/40 ({low_or_crit} low/crit) · "
            f"Expiry {expiry_pts}/30 ({expired_cnt} exp, {expiring_30d_cnt} ≤30d) · "
            f"Coverage {coverage_pts}/30"
        )

        summaries.append(
            DepartmentHealthSummary(
                department_id=dept.id,
                department_code=dept.code,
                department_name=dept.name,
                specialty=dept.specialty,
                bed_count=dept.bed_count,
                is_critical_care=dept.is_critical_care,
                active_batches=len(dbatches),
                at_risk_batches=at_risk,
                units_on_hand=units,
                units_consumed_30d=consumed_30d,
                health_score=score,
                health_status=h_status,
                shortage_risk_score=shortage_pts,
                expiry_risk_score=expiry_pts,
                stock_coverage_score=coverage_pts,
                score_explanation=explanation,
            )
        )
    return summaries


def _build_priority_actions(
    hosp: Hospital,
    shortage_candidates: list[tuple[float, int, float]],
    med_obj: dict[int, Medicine],
    med_stock: dict[int, int],
    expiry_risk_batches: list[InventoryBatch],
    open_pos_list: list[PurchaseOrder],
    pending_transfers_list: list[TransferRequest],
    today: date,
) -> list[PriorityActionItem]:
    """Rank top priority actions deterministically across shortages, expiry, POs, and transfers."""
    actions: list[PriorityActionItem] = []

    for dos, med_id, avg_daily in shortage_candidates[:3]:
        med = med_obj[med_id]
        urg_pts = max(0, min(50, round((1.0 - min(dos, 15.0) / 15.0) * 50)))
        p_score = min(100, _CRIT_WEIGHT.get(med.criticality, 10) + urg_pts + 18)
        actions.append(
            PriorityActionItem(
                id=f"shortage-{med_id}",
                severity="CRITICAL" if dos <= 5 or med.criticality == "CRITICAL" else "HIGH",
                category="Stockout Forecast",
                title=f"Projected shortage: {med.name}",
                subtitle=f"{med_stock[med_id]} {med.unit_of_measure}s left · avg {avg_daily:.1f}/day ({med.criticality} tier)",
                metric_label=f"{dos:.1f}d cover",
                target_route="/forecasts",
                action_label="Review Forecast",
                priority_score=p_score,
            )
        )

    for b in sorted(expiry_risk_batches, key=lambda x: x.expiry_date)[:3]:
        days_left = (b.expiry_date - today).days
        val = b.quantity_on_hand * b.unit_cost_usd
        exp_pts = 48 if days_left <= 0 else max(15, round((1.0 - min(days_left, 30) / 30.0) * 44))
        p_score = min(
            100,
            _CRIT_WEIGHT.get(b.medicine.criticality, 10) + exp_pts + (16 if days_left > 2 else 10),
        )
        actions.append(
            PriorityActionItem(
                id=f"expiry-{b.id}",
                severity="CRITICAL" if days_left <= 0 else "HIGH",
                category="Expiry Rescue",
                title=(
                    f"Quarantine expired lot {b.batch_number}"
                    if days_left <= 0
                    else f"Rescue expiring {b.medicine.name}"
                ),
                subtitle=f"{b.department.code} · {b.quantity_on_hand} units (${val:,.0f} at risk)",
                metric_label="Expired" if days_left <= 0 else f"{days_left}d left",
                target_route="/expiry-rescue",
                action_label="Open Rescue",
                priority_score=p_score,
            )
        )

    delayed_pos = [po for po in open_pos_list if po.status == "DELAYED"]
    if delayed_pos:
        po = delayed_pos[0]
        p_score = min(100, _CRIT_WEIGHT.get(po.medicine.criticality, 10) + 45 + 15)
        actions.append(
            PriorityActionItem(
                id=f"po-{po.id}",
                severity="HIGH",
                category="Procurement",
                title=f"Delayed order {po.po_number} ({po.medicine.name})",
                subtitle=f"{po.supplier.name} · {po.quantity_ordered} units expected {po.expected_delivery_date.isoformat()}",
                metric_label="Delayed",
                target_route="/procurement",
                action_label="Inspect Order",
                priority_score=p_score,
            )
        )

    pending_approvals = [
        t for t in pending_transfers_list if t.status in {"REQUESTED", "PENDING_APPROVAL"}
    ]
    for tr in pending_approvals[:2]:
        direction = "Inbound" if tr.destination_hospital_id == hosp.id else "Outbound"
        peer = (
            tr.source_hospital.code
            if tr.destination_hospital_id == hosp.id
            else tr.destination_hospital.code
        )
        p_score = min(
            100,
            _CRIT_WEIGHT.get(tr.medicine.criticality, 10)
            + (42 if tr.urgency in {"CRITICAL", "URGENT"} else 26)
            + 18,
        )
        actions.append(
            PriorityActionItem(
                id=f"transfer-{tr.id}",
                severity="HIGH" if tr.urgency in {"CRITICAL", "URGENT"} else "MEDIUM",
                category="Inter-Hospital Transfer",
                title=f"{direction} transfer {tr.transfer_code} ({tr.medicine.name})",
                subtitle=f"Peer {peer} · {tr.quantity_requested} units · {tr.distance_km} km (~{tr.estimated_transit_hours}h)",
                metric_label=tr.urgency.title(),
                target_route="/transfers",
                action_label="View Request",
                priority_score=p_score,
            )
        )

    actions.sort(key=lambda a: -a.priority_score)
    return actions


def _compute_data_freshness(
    db: Session,
    hosp_id: int,
    meds_with_cons: int,
) -> DataFreshnessSummary:
    """Compute telemetry freshness and completeness for the active hospital."""
    now_utc = datetime.now(timezone.utc)
    latest_batch_ts = (
        db.query(func.max(InventoryBatch.received_at))
        .filter(InventoryBatch.hospital_id == hosp_id)
        .scalar()
    )
    latest_audit_ts = (
        db.query(func.max(AuditLog.created_at))
        .filter(AuditLog.hospital_id == hosp_id)
        .scalar()
    )
    ts_list = [t for t in (latest_batch_ts, latest_audit_ts) if t is not None]
    last_ts = max(ts_list) if ts_list else None
    if last_ts is not None:
        if last_ts.tzinfo is None:
            last_ts = last_ts.replace(tzinfo=timezone.utc)
        hours_since = round(max(0.0, (now_utc - last_ts).total_seconds() / 3600.0), 1)
        fresh_status = "FRESH" if hours_since <= 24.0 else ("AGING" if hours_since <= 72.0 else "STALE")
        last_ts_iso = last_ts.replace(microsecond=0).isoformat()
    else:
        hours_since = None
        fresh_status = "STALE"
        last_ts_iso = None

    total_catalog = db.query(func.count(Medicine.id)).scalar() or 0
    incomplete_cnt = max(0, int(total_catalog) - meds_with_cons)
    completeness_pct = round((meds_with_cons / max(int(total_catalog), 1)) * 100.0, 1)
    incomplete_warn = (
        f"{incomplete_cnt} formulary medicine(s) have incomplete 30-day consumption telemetry."
        if incomplete_cnt > 0
        else None
    )

    return DataFreshnessSummary(
        last_inventory_update_at=last_ts_iso,
        hours_since_update=hours_since,
        freshness_status=fresh_status,
        incomplete_records_count=incomplete_cnt,
        incomplete_records_warning=incomplete_warn,
        avg_forecast_confidence_pct=min(98.0, round(completeness_pct * 0.92, 1)),
    )


def build_dashboard_overview(db: Session, session: ActiveSession) -> DashboardOverviewResponse:
    """Build executive KPIs, department health, priority actions, and telemetry freshness."""
    hosp = session.active_hospital
    today = date.today()
    cutoff_30d = today - timedelta(days=29)
    scoped_dept_id = session.assigned_department.id if session.assigned_department is not None else None

    batch_q = (
        db.query(InventoryBatch)
        .options(
            joinedload(InventoryBatch.department),
            joinedload(InventoryBatch.medicine),
            joinedload(InventoryBatch.supplier),
        )
        .filter(InventoryBatch.hospital_id == hosp.id)
    )
    if scoped_dept_id is not None:
        batch_q = batch_q.filter(InventoryBatch.department_id == scoped_dept_id)
    batches = batch_q.all()

    dept_q = db.query(Department).filter(Department.hospital_id == hosp.id)
    if scoped_dept_id is not None:
        dept_q = dept_q.filter(Department.id == scoped_dept_id)
    departments = dept_q.order_by(Department.id.asc()).all()

    med_usage_q = db.query(
        DailyConsumption.medicine_id.label("medicine_id"),
        func.coalesce(func.sum(DailyConsumption.units_consumed), 0).label("units"),
    ).filter(DailyConsumption.hospital_id == hosp.id, DailyConsumption.record_date >= cutoff_30d)
    if scoped_dept_id is not None:
        med_usage_q = med_usage_q.filter(DailyConsumption.department_id == scoped_dept_id)
    med_usage_30d = {
        row.medicine_id: float(row.units or 0) / 30.0
        for row in med_usage_q.group_by(DailyConsumption.medicine_id).all()
    }

    dept_usage_q = db.query(
        DailyConsumption.department_id.label("department_id"),
        func.coalesce(func.sum(DailyConsumption.units_consumed), 0).label("units"),
    ).filter(DailyConsumption.hospital_id == hosp.id, DailyConsumption.record_date >= cutoff_30d)
    if scoped_dept_id is not None:
        dept_usage_q = dept_usage_q.filter(DailyConsumption.department_id == scoped_dept_id)
    dept_usage_30d = {
        row.department_id: int(row.units or 0)
        for row in dept_usage_q.group_by(DailyConsumption.department_id).all()
    }

    med_stock: dict[int, int] = defaultdict(int)
    med_obj: dict[int, Medicine] = {}
    for b in batches:
        if (b.expiry_date - today).days > 0:
            med_stock[b.medicine_id] += b.quantity_on_hand
        med_obj[b.medicine_id] = b.medicine

    shortage_candidates: list[tuple[float, int, float]] = []
    critical_shortages = 0
    for med_id, med in med_obj.items():
        avg_daily = med_usage_30d.get(med_id, 0.0)
        if avg_daily <= 0:
            continue
        dos = med_stock[med_id] / avg_daily
        if dos <= med.default_reorder_days * 1.15:
            shortage_candidates.append((dos, med_id, avg_daily))
            if dos <= med.default_reorder_days * 0.6 or med.criticality == "CRITICAL":
                critical_shortages += 1
    shortage_candidates.sort(key=lambda item: item[0])

    bucket_map: dict[str, dict] = {
        key: {"count": 0, "units": 0, "value": 0.0} for key, _ in HEALTH_BUCKETS
    }
    total_units = 0
    total_value = 0.0
    expiry_risk_batches: list[InventoryBatch] = []
    expired_batches = 0
    expiry_risk_value = 0.0

    for b in batches:
        total_units += b.quantity_on_hand
        val = b.quantity_on_hand * b.unit_cost_usd
        total_value += val
        status_key = b.status if b.status in bucket_map else "ACTIVE"
        bucket_map[status_key]["count"] += 1
        bucket_map[status_key]["units"] += b.quantity_on_hand
        bucket_map[status_key]["value"] += val

        days_left = (b.expiry_date - today).days
        if days_left <= 30:
            expiry_risk_batches.append(b)
            expiry_risk_value += val
            if days_left <= 0:
                expired_batches += 1

    inventory_health = [
        InventoryHealthBucket(
            status=key,
            label=label,
            batch_count=bucket_map[key]["count"],
            units_on_hand=bucket_map[key]["units"],
            value_usd=round(bucket_map[key]["value"], 2),
        )
        for key, label in HEALTH_BUCKETS
    ]

    department_health = _compute_department_health(departments, batches, dept_usage_30d, today)

    pending_transfers_list = (
        db.query(TransferRequest)
        .options(
            joinedload(TransferRequest.source_hospital),
            joinedload(TransferRequest.destination_hospital),
            joinedload(TransferRequest.medicine),
        )
        .filter(
            or_(
                TransferRequest.source_hospital_id == hosp.id,
                TransferRequest.destination_hospital_id == hosp.id,
            ),
            TransferRequest.status.in_(
                ["REQUESTED", "PENDING_APPROVAL", "APPROVED", "DISPATCHED", "IN_TRANSIT", "RECEIVED"]
            ),
        )
        .order_by(TransferRequest.requested_at.desc())
        .all()
        if "transfers:read" in session.permissions
        else []
    )

    open_pos_list = (
        db.query(PurchaseOrder)
        .options(joinedload(PurchaseOrder.medicine), joinedload(PurchaseOrder.supplier))
        .filter(
            PurchaseOrder.hospital_id == hosp.id,
            PurchaseOrder.status.in_(["DRAFT", "SUBMITTED", "IN_TRANSIT", "DELAYED"]),
        )
        .order_by(PurchaseOrder.expected_delivery_date.asc())
        .all()
        if "orders:read" in session.permissions
        else []
    )

    actions = _build_priority_actions(
        hosp,
        shortage_candidates,
        med_obj,
        med_stock,
        expiry_risk_batches,
        open_pos_list,
        pending_transfers_list,
        today,
    )
    data_freshness = _compute_data_freshness(db, hosp.id, len(med_usage_30d))

    return DashboardOverviewResponse(
        hospital=HospitalBrief.model_validate(hosp),
        kpis=OverviewSummaryKPIs(
            total_inventory_units=total_units,
            total_inventory_value_usd=round(total_value, 2),
            active_batches=len(batches),
            predicted_shortages=len(shortage_candidates),
            critical_shortages=critical_shortages,
            expiry_risk_batches=len(expiry_risk_batches),
            expiry_risk_value_usd=round(expiry_risk_value, 2),
            expired_batches=expired_batches,
            pending_requests=len(pending_transfers_list) + len(open_pos_list),
            pending_transfers=len(pending_transfers_list),
            open_purchase_orders=len(open_pos_list),
        ),
        inventory_health=inventory_health,
        department_health=department_health,
        top_priority_actions=actions[:5],
        data_freshness=data_freshness,
    )
