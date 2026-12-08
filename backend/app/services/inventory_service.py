"""Domain service for hospital & department inventory aggregation, FEFO tracking, CRUD, and CSV I/O."""

import csv
import io
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import case, func
from sqlalchemy.orm import Session, joinedload

from app.services import cache_service

from app.models import (
    AuditLog,
    DailyConsumption,
    Department,
    DepartmentSafetyStock,
    Hospital,
    InventoryBatch,
    Medicine,
    Supplier,
)
from app.schemas.hospital import (
    AvailabilityMatrixRow,
    DepartmentAvailabilityMatrixResponse,
    DepartmentBrief,
    DepartmentDetailResponse,
    DepartmentMedicineRow,
    DepartmentSummary,
)
from app.schemas.inventory import (
    ConsumptionCsvImportResponse,
    ConsumptionPoint,
    CsvImportResponse,
    CsvImportRowError,
    DailyConsumptionRecordRequest,
    DailyConsumptionRecordResponse,
    DepartmentSafetyStockUpdate,
    DepartmentStockSlice,
    FefoBatchSummary,
    FefoDeductionLine,
    FefoDispenseRequest,
    FefoDispenseResponse,
    HospitalInventorySummaryResponse,
    HospitalMedicineInventoryItem,
    InventoryBatchCreate,
    InventoryBatchRead,
    InventoryBatchUpdate,
)


def compute_batch_status(qty: int, min_safety: int, expiry_date: date, today: date) -> str:
    days_left = (expiry_date - today).days
    if days_left <= 0:
        return "EXPIRED"
    if qty <= 0:
        return "DEPLETED"
    if qty <= max(1, int(min_safety * 0.45)):
        return "CRITICAL_LOW"
    if days_left <= 30:
        return "EXPIRING_SOON"
    if qty <= min_safety:
        return "LOW_STOCK"
    return "ACTIVE"


def compute_stock_status(
    unexpired_qty: int,
    min_safety_stock: int,
    predicted_days: float | None,
    has_expiring_soon: bool = False,
) -> str:
    """
    Classify inventory strictly into SURPLUS, HEALTHY, AT_RISK, or SHORTAGE.
    """
    if unexpired_qty <= 0:
        return "SHORTAGE"
    if min_safety_stock > 0 and unexpired_qty < max(1, int(min_safety_stock * 0.6)):
        return "SHORTAGE"
    if predicted_days is not None and predicted_days < 6.0:
        return "SHORTAGE"

    if min_safety_stock > 0 and unexpired_qty <= int(min_safety_stock * 1.15):
        return "AT_RISK"
    if predicted_days is not None and predicted_days < 12.0:
        return "AT_RISK"
    if has_expiring_soon and (predicted_days is None or predicted_days < 18.0):
        return "AT_RISK"

    if (min_safety_stock > 0 and unexpired_qty >= int(min_safety_stock * 1.9)) and (
        predicted_days is None or predicted_days >= 16.0
    ):
        return "SURPLUS"

    return "HEALTHY"


def serialize_batch_read(batch: InventoryBatch, today: date) -> InventoryBatchRead:
    days_left = (batch.expiry_date - today).days
    return InventoryBatchRead(
        id=batch.id,
        batch_number=batch.batch_number,
        hospital_id=batch.hospital_id,
        hospital_code=batch.hospital.code,
        department_id=batch.department_id,
        department_code=batch.department.code,
        department_name=batch.department.name,
        medicine_id=batch.medicine_id,
        medicine_name=batch.medicine.name,
        strength=batch.medicine.strength,
        dosage_form=batch.medicine.dosage_form,
        ndc_code=batch.medicine.ndc_code,
        therapeutic_class=batch.medicine.therapeutic_class,
        criticality=batch.medicine.criticality,
        storage_requirement=batch.medicine.storage_requirement,
        supplier_id=batch.supplier_id,
        supplier_name=batch.supplier.name,
        quantity_on_hand=batch.quantity_on_hand,
        initial_quantity=batch.initial_quantity,
        reorder_threshold=batch.reorder_threshold,
        par_level=batch.par_level,
        unit_cost_usd=batch.unit_cost_usd,
        total_value_usd=round(batch.quantity_on_hand * batch.unit_cost_usd, 2),
        manufactured_date=batch.manufactured_date,
        expiry_date=batch.expiry_date,
        days_until_expiry=days_left,
        received_at=batch.received_at,
        status=batch.status,
    )


def _to_fefo_summary(batch: InventoryBatch, today: date) -> FefoBatchSummary:
    days_left = (batch.expiry_date - today).days
    return FefoBatchSummary(
        id=batch.id,
        batch_number=batch.batch_number,
        department_id=batch.department_id,
        department_code=batch.department.code,
        department_name=batch.department.name,
        supplier_id=batch.supplier_id,
        supplier_name=batch.supplier.name,
        quantity_on_hand=batch.quantity_on_hand,
        unit_cost_usd=batch.unit_cost_usd,
        manufactured_date=batch.manufactured_date,
        expiry_date=batch.expiry_date,
        days_until_expiry=days_left,
        is_expired=days_left <= 0,
        status=batch.status,
    )


def _load_hospital_consumption_30d(
    db: Session, hospital_id: int
) -> dict[tuple[int, int], float]:
    cutoff_30d = date.today() - timedelta(days=29)
    rows = (
        db.query(
            DailyConsumption.department_id.label("department_id"),
            DailyConsumption.medicine_id.label("medicine_id"),
            func.coalesce(func.sum(DailyConsumption.units_consumed), 0).label("units"),
        )
        .filter(
            DailyConsumption.hospital_id == hospital_id,
            DailyConsumption.record_date >= cutoff_30d,
        )
        .group_by(DailyConsumption.department_id, DailyConsumption.medicine_id)
        .all()
    )
    return {(r.department_id, r.medicine_id): float(r.units or 0) / 30.0 for r in rows}


def get_hospital_inventory_summary(
    db: Session,
    hospital: Hospital,
    *,
    search: str | None = None,
    category: str | None = None,
    status_filter: str | None = None,
    department_id: int | None = None,
    sort_by: str = "medicine_name",
    sort_dir: str = "asc",
) -> HospitalInventorySummaryResponse:
    """
    Calculate hospital-level medicine inventory strictly from department batch records
    and per-department safety stock policies (zero duplication).
    """
    today = date.today()
    medicines = db.query(Medicine).order_by(Medicine.name.asc()).all()
    departments = (
        db.query(Department)
        .filter(Department.hospital_id == hospital.id)
        .order_by(Department.id.asc())
        .all()
    )
    dept_by_id = {d.id: d for d in departments}

    batch_query = (
        db.query(InventoryBatch)
        .options(
            joinedload(InventoryBatch.department),
            joinedload(InventoryBatch.supplier),
            joinedload(InventoryBatch.medicine),
        )
        .filter(InventoryBatch.hospital_id == hospital.id)
    )
    if department_id is not None:
        batch_query = batch_query.filter(InventoryBatch.department_id == department_id)
    # FEFO ordering: earliest expiry date first, then batch id
    batches = batch_query.order_by(InventoryBatch.expiry_date.asc(), InventoryBatch.id.asc()).all()

    safety_query = db.query(DepartmentSafetyStock).filter(
        DepartmentSafetyStock.hospital_id == hospital.id
    )
    if department_id is not None:
        safety_query = safety_query.filter(DepartmentSafetyStock.department_id == department_id)
    safety_policies = safety_query.all()

    safety_by_dept_med: dict[tuple[int, int], DepartmentSafetyStock] = {
        (p.department_id, p.medicine_id): p for p in safety_policies
    }
    consumption_30d = _load_hospital_consumption_30d(db, hospital.id)

    batches_by_med: dict[int, list[InventoryBatch]] = defaultdict(list)
    batches_by_med_dept: dict[tuple[int, int], list[InventoryBatch]] = defaultdict(list)
    for b in batches:
        batches_by_med[b.medicine_id].append(b)
        batches_by_med_dept[(b.medicine_id, b.department_id)].append(b)

    all_categories = sorted({m.therapeutic_class for m in medicines})
    all_items: list[HospitalMedicineInventoryItem] = []
    status_counts = {"SURPLUS": 0, "HEALTHY": 0, "AT_RISK": 0, "SHORTAGE": 0}

    for med in medicines:
        med_batches = batches_by_med.get(med.id, [])
        # Collect all departments relevant to this medicine (either holding batches or having a safety stock policy)
        med_dept_ids = {
            b.department_id for b in med_batches
        } | {
            p.department_id for p in safety_policies if p.medicine_id == med.id
        }
        if department_id is not None and department_id not in med_dept_ids and not med_batches:
            continue

        dept_slices: list[DepartmentStockSlice] = []
        for did in sorted(med_dept_ids):
            dept = dept_by_id.get(did)
            if not dept:
                continue
            dbatches = batches_by_med_dept.get((med.id, did), [])
            policy = safety_by_dept_med.get((did, med.id))

            d_total = sum(b.quantity_on_hand for b in dbatches)
            d_unexpired = sum(b.quantity_on_hand for b in dbatches if (b.expiry_date - today).days > 0)
            d_expired = d_total - d_unexpired
            d_min_safety = policy.min_safety_stock if policy else 0
            d_par = policy.par_level if policy else max(d_min_safety * 2, 0)
            d_avg_daily = round(consumption_30d.get((did, med.id), 0.0), 2)
            d_pred_days = round(d_unexpired / d_avg_daily, 1) if d_avg_daily > 0 else None
            d_active_expiries = [
                b.expiry_date for b in dbatches if b.quantity_on_hand > 0 and (b.expiry_date - today).days > 0
            ]
            d_earliest = min(d_active_expiries) if d_active_expiries else (dbatches[0].expiry_date if dbatches else None)
            d_has_exp_soon = any(
                b.quantity_on_hand > 0 and 0 < (b.expiry_date - today).days <= 30 for b in dbatches
            )
            d_status = compute_stock_status(d_unexpired, d_min_safety, d_pred_days, d_has_exp_soon)

            dept_slices.append(
                DepartmentStockSlice(
                    department_id=dept.id,
                    department_code=dept.code,
                    department_name=dept.name,
                    total_quantity=d_total,
                    unexpired_quantity=d_unexpired,
                    expired_quantity=d_expired,
                    min_safety_stock=d_min_safety,
                    par_level=d_par,
                    avg_daily_consumption=d_avg_daily,
                    predicted_days_remaining=d_pred_days,
                    batch_count=len(dbatches),
                    earliest_expiry_date=d_earliest,
                    status=d_status,
                )
            )

        # Hospital totals STRICTLY computed as sum of department totals (zero duplication!)
        hosp_total_qty = sum(ds.total_quantity for ds in dept_slices)
        hosp_unexpired_qty = sum(ds.unexpired_quantity for ds in dept_slices)
        hosp_expired_qty = sum(ds.expired_quantity for ds in dept_slices)
        hosp_min_safety = sum(ds.min_safety_stock for ds in dept_slices)
        hosp_avg_daily = round(sum(ds.avg_daily_consumption for ds in dept_slices), 1)
        hosp_pred_days = (
            round(hosp_unexpired_qty / hosp_avg_daily, 1) if hosp_avg_daily > 0 else None
        )
        hosp_value = round(sum(b.quantity_on_hand * b.unit_cost_usd for b in med_batches), 2)

        unexpired_positive_batches = [
            b for b in med_batches if b.quantity_on_hand > 0 and (b.expiry_date - today).days > 0
        ]
        earliest_expiry = (
            unexpired_positive_batches[0].expiry_date
            if unexpired_positive_batches
            else (med_batches[0].expiry_date if med_batches else None)
        )
        earliest_days = (earliest_expiry - today).days if earliest_expiry else None
        has_exp_soon = any(
            b.quantity_on_hand > 0 and 0 < (b.expiry_date - today).days <= 30 for b in med_batches
        )
        hosp_status = compute_stock_status(
            hosp_unexpired_qty, hosp_min_safety, hosp_pred_days, has_exp_soon
        )

        status_counts[hosp_status] += 1
        fefo_batches = [_to_fefo_summary(b, today) for b in med_batches]

        all_items.append(
            HospitalMedicineInventoryItem(
                medicine_id=med.id,
                ndc_code=med.ndc_code,
                medicine_name=med.name,
                generic_name=med.generic_name,
                category=med.therapeutic_class,
                strength=med.strength,
                dosage_form=med.dosage_form,
                unit_of_measure=med.unit_of_measure,
                criticality=med.criticality,
                storage_requirement=med.storage_requirement,
                unit_cost_usd=med.unit_cost_usd,
                total_quantity=hosp_total_qty,
                available_unexpired_quantity=hosp_unexpired_qty,
                expired_quantity=hosp_expired_qty,
                total_value_usd=hosp_value,
                min_safety_stock=hosp_min_safety,
                avg_daily_consumption=hosp_avg_daily,
                predicted_days_remaining=hosp_pred_days,
                earliest_expiry_date=earliest_expiry,
                earliest_days_until_expiry=earliest_days,
                status=hosp_status,
                batch_numbers=[b.batch_number for b in med_batches],
                batches=fefo_batches,
                departments=dept_slices,
            )
        )

    # Filtering
    filtered = all_items
    if category:
        filtered = [i for i in filtered if i.category.lower() == category.strip().lower()]
    if status_filter:
        filtered = [i for i in filtered if i.status == status_filter.strip().upper()]
    if search:
        needle = search.strip().lower()
        filtered = [
            i
            for i in filtered
            if needle in i.medicine_name.lower()
            or needle in i.category.lower()
            or needle in i.strength.lower()
            or needle in i.dosage_form.lower()
            or needle in i.ndc_code.lower()
            or any(needle in bn.lower() for bn in i.batch_numbers)
            or any(needle in d.department_name.lower() or needle in d.department_code.lower() for d in i.departments)
        ]

    # Sorting
    reverse = sort_dir.lower() == "desc"
    status_order = {"SHORTAGE": 0, "AT_RISK": 1, "HEALTHY": 2, "SURPLUS": 3}

    def sort_key(item: HospitalMedicineInventoryItem):
        if sort_by == "total_quantity":
            return item.total_quantity
        if sort_by == "expiry_date":
            return item.earliest_expiry_date or date.max
        if sort_by == "avg_daily_consumption":
            return item.avg_daily_consumption
        if sort_by == "predicted_days_remaining":
            return item.predicted_days_remaining if item.predicted_days_remaining is not None else 99999.0
        if sort_by == "min_safety_stock":
            return item.min_safety_stock
        if sort_by == "status":
            return status_order.get(item.status, 9)
        return item.medicine_name.lower()

    filtered.sort(key=sort_key, reverse=reverse)

    return HospitalInventorySummaryResponse(
        hospital_code=hospital.code,
        hospital_name=hospital.name,
        total_medicines=len(all_items),
        total_batches=len(batches),
        total_units=sum(i.total_quantity for i in all_items),
        total_value_usd=round(sum(i.total_value_usd for i in all_items), 2),
        status_counts=status_counts,
        categories=all_categories,
        items=filtered,
    )


def get_department_full_detail(
    db: Session,
    hospital: Hospital,
    department: Department,
) -> DepartmentDetailResponse:
    """Return a single department's FEFO inventory, safety stock policies, and 90-day consumption."""
    today = date.today()
    cutoff_30d = today - timedelta(days=29)
    cutoff_90d = today - timedelta(days=89)

    batches = (
        db.query(InventoryBatch)
        .options(
            joinedload(InventoryBatch.department),
            joinedload(InventoryBatch.medicine),
            joinedload(InventoryBatch.supplier),
        )
        .filter(
            InventoryBatch.hospital_id == hospital.id,
            InventoryBatch.department_id == department.id,
        )
        .order_by(InventoryBatch.expiry_date.asc(), InventoryBatch.id.asc())
        .all()
    )

    policies = (
        db.query(DepartmentSafetyStock)
        .options(joinedload(DepartmentSafetyStock.medicine))
        .filter(
            DepartmentSafetyStock.hospital_id == hospital.id,
            DepartmentSafetyStock.department_id == department.id,
        )
        .all()
    )
    policy_by_med = {p.medicine_id: p for p in policies}

    usage_30d_by_med = {
        r.medicine_id: float(r.units or 0) / 30.0
        for r in db.query(
            DailyConsumption.medicine_id.label("medicine_id"),
            func.coalesce(func.sum(DailyConsumption.units_consumed), 0).label("units"),
        )
        .filter(
            DailyConsumption.hospital_id == hospital.id,
            DailyConsumption.department_id == department.id,
            DailyConsumption.record_date >= cutoff_30d,
        )
        .group_by(DailyConsumption.medicine_id)
        .all()
    }

    med_ids = {b.medicine_id for b in batches} | set(policy_by_med.keys())
    medicines = (
        db.query(Medicine).filter(Medicine.id.in_(med_ids)).order_by(Medicine.name.asc()).all()
        if med_ids
        else []
    )

    batches_by_med: dict[int, list[InventoryBatch]] = defaultdict(list)
    for b in batches:
        batches_by_med[b.medicine_id].append(b)

    med_rows: list[DepartmentMedicineRow] = []
    for med in medicines:
        mb = batches_by_med.get(med.id, [])
        pol = policy_by_med.get(med.id)
        total_qty = sum(b.quantity_on_hand for b in mb)
        unexpired_qty = sum(b.quantity_on_hand for b in mb if (b.expiry_date - today).days > 0)
        expired_qty = total_qty - unexpired_qty
        min_safety = pol.min_safety_stock if pol else 0
        par_level = pol.par_level if pol else max(min_safety * 2, 0)
        avg_daily = round(usage_30d_by_med.get(med.id, 0.0), 2)
        pred_days = round(unexpired_qty / avg_daily, 1) if avg_daily > 0 else None
        active_exp = [b.expiry_date for b in mb if b.quantity_on_hand > 0 and (b.expiry_date - today).days > 0]
        earliest = min(active_exp) if active_exp else (mb[0].expiry_date if mb else None)
        has_exp_soon = any(b.quantity_on_hand > 0 and 0 < (b.expiry_date - today).days <= 30 for b in mb)
        st = compute_stock_status(unexpired_qty, min_safety, pred_days, has_exp_soon)

        med_rows.append(
            DepartmentMedicineRow(
                medicine_id=med.id,
                ndc_code=med.ndc_code,
                medicine_name=med.name,
                category=med.therapeutic_class,
                strength=med.strength,
                dosage_form=med.dosage_form,
                unit_of_measure=med.unit_of_measure,
                criticality=med.criticality,
                total_quantity=total_qty,
                unexpired_quantity=unexpired_qty,
                expired_quantity=expired_qty,
                min_safety_stock=min_safety,
                par_level=par_level,
                avg_daily_consumption=avg_daily,
                predicted_days_remaining=pred_days,
                earliest_expiry_date=earliest,
                status=st,
                batches=[_to_fefo_summary(b, today) for b in mb],
            )
        )

    trend_rows = (
        db.query(
            DailyConsumption.record_date.label("record_date"),
            func.coalesce(func.sum(DailyConsumption.units_consumed), 0).label("units"),
            func.coalesce(
                func.sum(case((DailyConsumption.stockout_occurred.is_(True), 1), else_=0)),
                0,
            ).label("stockouts"),
        )
        .filter(
            DailyConsumption.hospital_id == hospital.id,
            DailyConsumption.department_id == department.id,
            DailyConsumption.record_date >= cutoff_90d,
        )
        .group_by(DailyConsumption.record_date)
        .order_by(DailyConsumption.record_date.asc())
        .all()
    )
    trend = [
        ConsumptionPoint(
            record_date=r.record_date,
            total_units_consumed=int(r.units or 0),
            stockout_events=int(r.stockouts or 0),
        )
        for r in trend_rows
    ]

    units_30d = sum(p.total_units_consumed for p in trend[-30:])
    at_risk_cnt = sum(
        1 for b in batches if b.status in {"LOW_STOCK", "CRITICAL_LOW", "EXPIRING_SOON", "EXPIRED"}
    )
    summary = DepartmentSummary(
        id=department.id,
        hospital_id=department.hospital_id,
        code=department.code,
        name=department.name,
        specialty=department.specialty,
        bed_count=department.bed_count,
        demand_multiplier=department.demand_multiplier,
        is_critical_care=department.is_critical_care,
        active_batch_count=len(batches),
        total_units_on_hand=sum(b.quantity_on_hand for b in batches),
        total_safety_stock=sum(p.min_safety_stock for p in policies),
        low_or_critical_batches=at_risk_cnt,
        units_consumed_30d=units_30d,
    )

    return DepartmentDetailResponse(
        department=summary,
        hospital_code=hospital.code,
        hospital_name=hospital.name,
        medicines=med_rows,
        consumption_trend_90d=trend,
    )


def get_department_availability_matrix(
    db: Session, hospital: Hospital
) -> DepartmentAvailabilityMatrixResponse:
    """Return medicine availability across all 6 departments, verifying hospital total == sum of departments."""
    departments = (
        db.query(Department)
        .filter(Department.hospital_id == hospital.id)
        .order_by(Department.id.asc())
        .all()
    )
    summary = get_hospital_inventory_summary(db, hospital, sort_by="medicine_name", sort_dir="asc")

    rows: list[AvailabilityMatrixRow] = []
    for item in summary.items:
        dept_qty = {d.code: 0 for d in departments}
        dept_safety = {d.code: 0 for d in departments}
        for ds in item.departments:
            dept_qty[ds.department_code] = ds.total_quantity
            dept_safety[ds.department_code] = ds.min_safety_stock

        rows.append(
            AvailabilityMatrixRow(
                medicine_id=item.medicine_id,
                ndc_code=item.ndc_code,
                medicine_name=item.medicine_name,
                category=item.category,
                strength=item.strength,
                dosage_form=item.dosage_form,
                criticality=item.criticality,
                department_quantities=dept_qty,
                department_safety_stocks=dept_safety,
                hospital_total_quantity=sum(dept_qty.values()),
                hospital_unexpired_quantity=item.available_unexpired_quantity,
                hospital_min_safety_stock=sum(dept_safety.values()),
                avg_daily_consumption=item.avg_daily_consumption,
                predicted_days_remaining=item.predicted_days_remaining,
                status=item.status,
            )
        )

    return DepartmentAvailabilityMatrixResponse(
        hospital_code=hospital.code,
        hospital_name=hospital.name,
        departments=[
            DepartmentBrief(
                id=d.id,
                code=d.code,
                name=d.name,
                specialty=d.specialty,
                is_critical_care=d.is_critical_care,
            )
            for d in departments
        ],
        rows=rows,
    )


def _sync_department_safety_policy(
    db: Session,
    *,
    hospital_id: int,
    department_id: int,
    medicine_id: int,
    min_safety_stock: int | None,
    par_level: int | None = None,
) -> DepartmentSafetyStock:
    policy = (
        db.query(DepartmentSafetyStock)
        .filter(
            DepartmentSafetyStock.department_id == department_id,
            DepartmentSafetyStock.medicine_id == medicine_id,
        )
        .first()
    )
    if policy is None:
        ms = min_safety_stock if min_safety_stock is not None else 15
        pl = par_level if par_level is not None else max(ms * 2, 20)
        policy = DepartmentSafetyStock(
            hospital_id=hospital_id,
            department_id=department_id,
            medicine_id=medicine_id,
            min_safety_stock=ms,
            par_level=pl,
            updated_at=datetime.now(timezone.utc),
        )
        db.add(policy)
        db.flush()
    else:
        if min_safety_stock is not None:
            policy.min_safety_stock = min_safety_stock
        if par_level is not None:
            policy.par_level = max(par_level, policy.min_safety_stock)
        elif min_safety_stock is not None and policy.par_level < min_safety_stock:
            policy.par_level = min_safety_stock * 2
        policy.updated_at = datetime.now(timezone.utc)
        db.flush()
    return policy


def _recompute_department_batch_statuses(
    db: Session, department_id: int, medicine_id: int, min_safety_stock: int, par_level: int
) -> None:
    today = date.today()
    batches = (
        db.query(InventoryBatch)
        .filter(
            InventoryBatch.department_id == department_id,
            InventoryBatch.medicine_id == medicine_id,
        )
        .all()
    )
    for b in batches:
        b.reorder_threshold = min_safety_stock
        b.par_level = par_level
        b.status = compute_batch_status(b.quantity_on_hand, min_safety_stock, b.expiry_date, today)


def create_inventory_batch(
    db: Session,
    *,
    hospital: Hospital,
    actor_email: str,
    actor_role: str,
    payload: InventoryBatchCreate,
) -> InventoryBatchRead:
    if payload.quantity_on_hand < 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Negative inventory quantity is not allowed.",
        )

    dept = (
        db.query(Department)
        .filter(Department.id == payload.department_id, Department.hospital_id == hospital.id)
        .first()
    )
    if not dept:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Department not found within the active hospital.",
        )

    med = db.get(Medicine, payload.medicine_id)
    if not med:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Medicine not found.")

    sup = db.get(Supplier, payload.supplier_id)
    if not sup:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Supplier not found.")

    cleaned_batch_num = payload.batch_number.strip().upper()
    existing = (
        db.query(InventoryBatch)
        .filter(func.upper(InventoryBatch.batch_number) == cleaned_batch_num)
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Batch number '{cleaned_batch_num}' already exists. Duplicate batches are prohibited to prevent double-counting.",
        )

    policy = _sync_department_safety_policy(
        db,
        hospital_id=hospital.id,
        department_id=dept.id,
        medicine_id=med.id,
        min_safety_stock=payload.min_safety_stock,
    )

    today = date.today()
    batch = InventoryBatch(
        hospital_id=hospital.id,
        department_id=dept.id,
        medicine_id=med.id,
        supplier_id=sup.id,
        batch_number=cleaned_batch_num,
        quantity_on_hand=payload.quantity_on_hand,
        initial_quantity=payload.quantity_on_hand,
        reorder_threshold=policy.min_safety_stock,
        par_level=policy.par_level,
        unit_cost_usd=round(payload.unit_cost_usd, 2),
        manufactured_date=payload.manufactured_date,
        expiry_date=payload.expiry_date,
        received_at=datetime.now(timezone.utc),
        status=compute_batch_status(
            payload.quantity_on_hand, policy.min_safety_stock, payload.expiry_date, today
        ),
    )
    db.add(batch)
    db.flush()

    db.add(
        AuditLog(
            hospital_id=hospital.id,
            actor_email=actor_email,
            actor_role=actor_role,
            action="INVENTORY_BATCH_CREATED",
            resource_type="inventory_batch",
            resource_id=batch.batch_number,
            status="SUCCESS",
            details=(
                f"Added batch {batch.batch_number} ({med.name}, {payload.quantity_on_hand} units, "
                f"exp {payload.expiry_date.isoformat()}) to {dept.name}."
            ),
            created_at=datetime.now(timezone.utc),
        )
    )
    db.commit()
    cache_service.invalidate_hospital(hospital.id)

    loaded = (
        db.query(InventoryBatch)
        .options(
            joinedload(InventoryBatch.hospital),
            joinedload(InventoryBatch.department),
            joinedload(InventoryBatch.medicine),
            joinedload(InventoryBatch.supplier),
        )
        .filter(InventoryBatch.id == batch.id)
        .one()
    )
    return serialize_batch_read(loaded, today)


def update_inventory_batch(
    db: Session,
    *,
    hospital: Hospital,
    batch_id: int,
    actor_email: str,
    actor_role: str,
    payload: InventoryBatchUpdate,
) -> InventoryBatchRead:
    batch = (
        db.query(InventoryBatch)
        .options(
            joinedload(InventoryBatch.hospital),
            joinedload(InventoryBatch.department),
            joinedload(InventoryBatch.medicine),
            joinedload(InventoryBatch.supplier),
        )
        .filter(InventoryBatch.id == batch_id, InventoryBatch.hospital_id == hospital.id)
        .first()
    )
    if not batch:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Inventory batch not found in active hospital.",
        )

    if payload.quantity_on_hand is not None and payload.quantity_on_hand < 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Negative inventory quantity is not allowed.",
        )

    if payload.department_id is not None and payload.department_id != batch.department_id:
        dept = (
            db.query(Department)
            .filter(Department.id == payload.department_id, Department.hospital_id == hospital.id)
            .first()
        )
        if not dept:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Target department not found in active hospital.",
            )
        batch.department_id = dept.id

    if payload.supplier_id is not None:
        if not db.get(Supplier, payload.supplier_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Supplier not found.")
        batch.supplier_id = payload.supplier_id

    if payload.batch_number is not None:
        cleaned = payload.batch_number.strip().upper()
        if cleaned != batch.batch_number.upper():
            dup = (
                db.query(InventoryBatch)
                .filter(
                    func.upper(InventoryBatch.batch_number) == cleaned,
                    InventoryBatch.id != batch.id,
                )
                .first()
            )
            if dup:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Batch number '{cleaned}' already exists.",
                )
            batch.batch_number = cleaned

    new_mfg = payload.manufactured_date or batch.manufactured_date
    new_exp = payload.expiry_date or batch.expiry_date
    if new_exp <= new_mfg:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="expiry_date must be after manufactured_date.",
        )
    batch.manufactured_date = new_mfg
    batch.expiry_date = new_exp

    if payload.quantity_on_hand is not None:
        batch.quantity_on_hand = payload.quantity_on_hand
    if payload.unit_cost_usd is not None:
        batch.unit_cost_usd = round(payload.unit_cost_usd, 2)

    policy = _sync_department_safety_policy(
        db,
        hospital_id=hospital.id,
        department_id=batch.department_id,
        medicine_id=batch.medicine_id,
        min_safety_stock=payload.min_safety_stock,
    )
    batch.reorder_threshold = policy.min_safety_stock
    batch.par_level = policy.par_level

    today = date.today()
    batch.status = compute_batch_status(
        batch.quantity_on_hand, policy.min_safety_stock, batch.expiry_date, today
    )

    if payload.min_safety_stock is not None:
        _recompute_department_batch_statuses(
            db, batch.department_id, batch.medicine_id, policy.min_safety_stock, policy.par_level
        )

    db.add(
        AuditLog(
            hospital_id=hospital.id,
            actor_email=actor_email,
            actor_role=actor_role,
            action="INVENTORY_BATCH_UPDATED",
            resource_type="inventory_batch",
            resource_id=batch.batch_number,
            status="SUCCESS",
            details=(
                f"Updated batch {batch.batch_number}: qty={batch.quantity_on_hand}, "
                f"exp={batch.expiry_date.isoformat()}, safety_stock={policy.min_safety_stock}."
            ),
            created_at=datetime.now(timezone.utc),
        )
    )
    db.commit()
    cache_service.invalidate_hospital(hospital.id)

    refreshed = (
        db.query(InventoryBatch)
        .options(
            joinedload(InventoryBatch.hospital),
            joinedload(InventoryBatch.department),
            joinedload(InventoryBatch.medicine),
            joinedload(InventoryBatch.supplier),
        )
        .filter(InventoryBatch.id == batch.id)
        .one()
    )
    return serialize_batch_read(refreshed, today)


def delete_inventory_batch(
    db: Session,
    *,
    hospital: Hospital,
    batch_id: int,
    actor_email: str,
    actor_role: str,
) -> dict[str, str]:
    batch = (
        db.query(InventoryBatch)
        .filter(InventoryBatch.id == batch_id, InventoryBatch.hospital_id == hospital.id)
        .first()
    )
    if not batch:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Inventory batch not found in active hospital.",
        )

    batch_num = batch.batch_number
    db.delete(batch)
    db.add(
        AuditLog(
            hospital_id=hospital.id,
            actor_email=actor_email,
            actor_role=actor_role,
            action="INVENTORY_BATCH_DELETED",
            resource_type="inventory_batch",
            resource_id=batch_num,
            status="SUCCESS",
            details=f"Removed inventory batch {batch_num} from hospital {hospital.code}.",
            created_at=datetime.now(timezone.utc),
        )
    )
    db.commit()
    cache_service.invalidate_hospital(hospital.id)
    return {"deleted_batch_number": batch_num}


def dispense_fefo(
    db: Session,
    *,
    hospital: Hospital,
    actor_email: str,
    actor_role: str,
    payload: FefoDispenseRequest,
) -> FefoDispenseResponse:
    """
    Deduct stock strictly following FEFO (First Expiry, First Out):
    - Consumes only non-expired batches ordered by earliest expiry_date ASC, id ASC.
    - Rejects requests exceeding available unexpired stock (strictly prevents negative inventory).
    - Records consumption into DailyConsumption for the active department & medicine.
    """
    dept = (
        db.query(Department)
        .filter(Department.id == payload.department_id, Department.hospital_id == hospital.id)
        .first()
    )
    if not dept:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Department not found in active hospital.",
        )

    med = db.get(Medicine, payload.medicine_id)
    if not med:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Medicine not found.")

    today = date.today()
    eligible_batches = (
        db.query(InventoryBatch)
        .filter(
            InventoryBatch.hospital_id == hospital.id,
            InventoryBatch.department_id == dept.id,
            InventoryBatch.medicine_id == med.id,
            InventoryBatch.quantity_on_hand > 0,
            InventoryBatch.expiry_date > today,
        )
        .order_by(InventoryBatch.expiry_date.asc(), InventoryBatch.id.asc())
        .all()
    )

    total_available = sum(b.quantity_on_hand for b in eligible_batches)
    if payload.units > total_available:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Insufficient unexpired stock in {dept.name} for {med.name}. "
                f"Requested {payload.units}, available unexpired: {total_available}. "
                "Negative inventory is strictly prevented."
            ),
        )

    policy = (
        db.query(DepartmentSafetyStock)
        .filter(
            DepartmentSafetyStock.department_id == dept.id,
            DepartmentSafetyStock.medicine_id == med.id,
        )
        .first()
    )
    min_safety = policy.min_safety_stock if policy else 10

    remaining_to_deduct = payload.units
    deductions: list[FefoDeductionLine] = []

    for batch in eligible_batches:
        if remaining_to_deduct <= 0:
            break
        take = min(batch.quantity_on_hand, remaining_to_deduct)
        batch.quantity_on_hand -= take
        assert batch.quantity_on_hand >= 0
        batch.status = compute_batch_status(
            batch.quantity_on_hand, min_safety, batch.expiry_date, today
        )
        remaining_to_deduct -= take
        deductions.append(
            FefoDeductionLine(
                batch_id=batch.id,
                batch_number=batch.batch_number,
                expiry_date=batch.expiry_date,
                units_deducted=take,
                remaining_quantity=batch.quantity_on_hand,
            )
        )

    remaining_dept_stock = total_available - payload.units

    # Record into today's DailyConsumption record for accurate velocity tracking
    today_consumption = (
        db.query(DailyConsumption)
        .filter(
            DailyConsumption.hospital_id == hospital.id,
            DailyConsumption.department_id == dept.id,
            DailyConsumption.medicine_id == med.id,
            DailyConsumption.record_date == today,
        )
        .first()
    )
    if today_consumption:
        today_consumption.units_consumed += payload.units
        today_consumption.closing_stock = remaining_dept_stock
        today_consumption.stockout_occurred = remaining_dept_stock == 0
    else:
        db.add(
            DailyConsumption(
                hospital_id=hospital.id,
                department_id=dept.id,
                medicine_id=med.id,
                record_date=today,
                units_consumed=payload.units,
                opening_stock=total_available,
                closing_stock=remaining_dept_stock,
                stockout_occurred=remaining_dept_stock == 0,
            )
        )

    batch_summary = ", ".join(f"{d.batch_number}(-{d.units_deducted})" for d in deductions)
    db.add(
        AuditLog(
            hospital_id=hospital.id,
            actor_email=actor_email,
            actor_role=actor_role,
            action="FEFO_DISPENSE",
            resource_type="inventory_batch",
            resource_id=f"{dept.code}:{med.ndc_code}",
            status="SUCCESS",
            details=(
                f"Dispensed {payload.units} units of {med.name} in {dept.name} via FEFO: "
                f"{batch_summary}."
            ),
            created_at=datetime.now(timezone.utc),
        )
    )
    db.commit()
    cache_service.invalidate_hospital(hospital.id)

    return FefoDispenseResponse(
        department_id=dept.id,
        department_code=dept.code,
        medicine_id=med.id,
        medicine_name=med.name,
        units_dispensed=payload.units,
        remaining_department_unexpired_stock=remaining_dept_stock,
        deductions=deductions,
    )


def update_department_safety_stock(
    db: Session,
    *,
    hospital: Hospital,
    department_id: int,
    medicine_id: int,
    actor_email: str,
    actor_role: str,
    payload: DepartmentSafetyStockUpdate,
) -> dict:
    dept = (
        db.query(Department)
        .filter(Department.id == department_id, Department.hospital_id == hospital.id)
        .first()
    )
    if not dept:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Department not found in active hospital.",
        )
    med = db.get(Medicine, medicine_id)
    if not med:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Medicine not found.")

    policy = _sync_department_safety_policy(
        db,
        hospital_id=hospital.id,
        department_id=dept.id,
        medicine_id=med.id,
        min_safety_stock=payload.min_safety_stock,
        par_level=payload.par_level,
    )
    _recompute_department_batch_statuses(
        db, dept.id, med.id, policy.min_safety_stock, policy.par_level
    )

    db.add(
        AuditLog(
            hospital_id=hospital.id,
            actor_email=actor_email,
            actor_role=actor_role,
            action="SAFETY_STOCK_UPDATED",
            resource_type="department_safety_stock",
            resource_id=f"{dept.code}:{med.ndc_code}",
            status="SUCCESS",
            details=(
                f"Updated {dept.name} safety stock for {med.name}: "
                f"min_safety_stock={policy.min_safety_stock}, par_level={policy.par_level}."
            ),
            created_at=datetime.now(timezone.utc),
        )
    )
    db.commit()
    cache_service.invalidate_hospital(hospital.id)

    return {
        "department_id": dept.id,
        "department_code": dept.code,
        "medicine_id": med.id,
        "min_safety_stock": policy.min_safety_stock,
        "par_level": policy.par_level,
    }


CSV_HEADERS = [
    "batch_number",
    "department_code",
    "ndc_code",
    "medicine_name",
    "strength",
    "dosage_form",
    "category",
    "quantity_on_hand",
    "min_safety_stock",
    "unit_cost_usd",
    "manufactured_date",
    "expiry_date",
    "supplier_code",
    "status",
]


MAX_CSV_IMPORT_ROWS = 2000


def sanitize_csv_cell(value: object) -> str:
    """Neutralize spreadsheet formula injection (=, +, -, @, tab, CR) in exported CSV cells."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{text}"
    return text


def export_inventory_csv(
    db: Session, hospital: Hospital, department_id: int | None = None
) -> str:
    """Export active hospital's (or assigned department's) FEFO-ordered batch inventory to CSV."""
    query = (
        db.query(InventoryBatch)
        .options(
            joinedload(InventoryBatch.department),
            joinedload(InventoryBatch.medicine),
            joinedload(InventoryBatch.supplier),
        )
        .filter(InventoryBatch.hospital_id == hospital.id)
    )
    if department_id is not None:
        query = query.filter(InventoryBatch.department_id == department_id)
    batches = query.order_by(InventoryBatch.expiry_date.asc(), InventoryBatch.id.asc()).all()
    policies = {
        (p.department_id, p.medicine_id): p.min_safety_stock
        for p in db.query(DepartmentSafetyStock)
        .filter(DepartmentSafetyStock.hospital_id == hospital.id)
        .all()
    }

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(CSV_HEADERS)
    for b in batches:
        writer.writerow(
            [
                sanitize_csv_cell(b.batch_number),
                sanitize_csv_cell(b.department.code),
                sanitize_csv_cell(b.medicine.ndc_code),
                sanitize_csv_cell(b.medicine.name),
                sanitize_csv_cell(b.medicine.strength),
                sanitize_csv_cell(b.medicine.dosage_form),
                sanitize_csv_cell(b.medicine.therapeutic_class),
                b.quantity_on_hand,
                policies.get((b.department_id, b.medicine_id), b.reorder_threshold),
                f"{b.unit_cost_usd:.2f}",
                b.manufactured_date.isoformat(),
                b.expiry_date.isoformat(),
                sanitize_csv_cell(b.supplier.code),
                sanitize_csv_cell(b.status),
            ]
        )
    return buffer.getvalue()


def import_inventory_csv(
    db: Session,
    *,
    hospital: Hospital,
    actor_email: str,
    actor_role: str,
    csv_text: str,
) -> CsvImportResponse:
    """
    Validate and import department batch rows from CSV.
    Strictly prevents negative quantities, duplicate batch numbers (within CSV or DB),
    invalid dates, and cross-hospital department injection.
    """
    if not csv_text.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="CSV content is empty.",
        )

    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    required_cols = {"batch_number", "department_code", "ndc_code", "quantity_on_hand", "expiry_date"}
    if not reader.fieldnames or not required_cols.issubset({f.strip() for f in reader.fieldnames}):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "CSV header must include: batch_number, department_code, ndc_code, "
                "quantity_on_hand, expiry_date."
            ),
        )

    depts_by_code = {
        d.code.upper(): d
        for d in db.query(Department).filter(Department.hospital_id == hospital.id).all()
    }
    meds_by_ndc = {m.ndc_code.upper(): m for m in db.query(Medicine).all()}
    suppliers_by_code = {s.code.upper(): s for s in db.query(Supplier).all()}
    default_supplier = next(iter(suppliers_by_code.values()), None)
    existing_batches = {
        row[0].upper() for row in db.query(InventoryBatch.batch_number).all()
    }

    seen_in_csv: set[str] = set()
    errors: list[CsvImportRowError] = []
    created_count = 0
    skipped_count = 0
    today = date.today()

    for idx, raw_row in enumerate(reader, start=2):
        if idx - 1 > MAX_CSV_IMPORT_ROWS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"CSV upload exceeds maximum allowed {MAX_CSV_IMPORT_ROWS} rows.",
            )
        row = {(k or "").strip(): (v or "").strip() for k, v in raw_row.items()}
        batch_num = row.get("batch_number", "").upper()
        dept_code = row.get("department_code", "").upper()
        ndc_code = row.get("ndc_code", "").upper()

        if not batch_num:
            errors.append(CsvImportRowError(row_number=idx, error="Missing batch_number."))
            skipped_count += 1
            continue
        if batch_num in existing_batches or batch_num in seen_in_csv:
            errors.append(
                CsvImportRowError(
                    row_number=idx,
                    batch_number=batch_num,
                    error="Duplicate batch_number rejected to prevent double-counting.",
                )
            )
            skipped_count += 1
            continue

        dept = depts_by_code.get(dept_code)
        if not dept:
            errors.append(
                CsvImportRowError(
                    row_number=idx,
                    batch_number=batch_num,
                    error=f"Unknown department_code '{dept_code}' for hospital {hospital.code}.",
                )
            )
            skipped_count += 1
            continue

        med = meds_by_ndc.get(ndc_code)
        if not med:
            errors.append(
                CsvImportRowError(
                    row_number=idx,
                    batch_number=batch_num,
                    error=f"Unknown medicine ndc_code '{ndc_code}'.",
                )
            )
            skipped_count += 1
            continue

        try:
            qty = int(row.get("quantity_on_hand", ""))
        except ValueError:
            errors.append(
                CsvImportRowError(
                    row_number=idx,
                    batch_number=batch_num,
                    error="quantity_on_hand must be an integer.",
                )
            )
            skipped_count += 1
            continue

        if qty < 0:
            errors.append(
                CsvImportRowError(
                    row_number=idx,
                    batch_number=batch_num,
                    error="Negative quantity_on_hand is not permitted.",
                )
            )
            skipped_count += 1
            continue

        try:
            exp_date = date.fromisoformat(row.get("expiry_date", ""))
        except ValueError:
            errors.append(
                CsvImportRowError(
                    row_number=idx,
                    batch_number=batch_num,
                    error="expiry_date must be ISO format YYYY-MM-DD.",
                )
            )
            skipped_count += 1
            continue

        mfg_str = row.get("manufactured_date", "")
        if mfg_str:
            try:
                mfg_date = date.fromisoformat(mfg_str)
            except ValueError:
                errors.append(
                    CsvImportRowError(
                        row_number=idx,
                        batch_number=batch_num,
                        error="manufactured_date must be ISO format YYYY-MM-DD.",
                    )
                )
                skipped_count += 1
                continue
        else:
            mfg_date = exp_date - timedelta(days=med.shelf_life_days)

        if exp_date <= mfg_date:
            errors.append(
                CsvImportRowError(
                    row_number=idx,
                    batch_number=batch_num,
                    error="expiry_date must be after manufactured_date.",
                )
            )
            skipped_count += 1
            continue

        cost_str = row.get("unit_cost_usd", "")
        try:
            unit_cost = float(cost_str) if cost_str else med.unit_cost_usd
            if unit_cost <= 0:
                raise ValueError
        except ValueError:
            errors.append(
                CsvImportRowError(
                    row_number=idx,
                    batch_number=batch_num,
                    error="unit_cost_usd must be a positive number.",
                )
            )
            skipped_count += 1
            continue

        safety_str = row.get("min_safety_stock", "")
        min_safety_override: int | None = None
        if safety_str:
            try:
                min_safety_override = int(safety_str)
                if min_safety_override < 0:
                    raise ValueError
            except ValueError:
                errors.append(
                    CsvImportRowError(
                        row_number=idx,
                        batch_number=batch_num,
                        error="min_safety_stock must be a non-negative integer.",
                    )
                )
                skipped_count += 1
                continue

        sup_code = row.get("supplier_code", "").upper()
        sup = suppliers_by_code.get(sup_code) if sup_code else default_supplier
        if not sup:
            errors.append(
                CsvImportRowError(
                    row_number=idx,
                    batch_number=batch_num,
                    error=f"Unknown supplier_code '{sup_code}'.",
                )
            )
            skipped_count += 1
            continue

        policy = _sync_department_safety_policy(
            db,
            hospital_id=hospital.id,
            department_id=dept.id,
            medicine_id=med.id,
            min_safety_stock=min_safety_override,
        )

        batch = InventoryBatch(
            hospital_id=hospital.id,
            department_id=dept.id,
            medicine_id=med.id,
            supplier_id=sup.id,
            batch_number=batch_num,
            quantity_on_hand=qty,
            initial_quantity=qty,
            reorder_threshold=policy.min_safety_stock,
            par_level=policy.par_level,
            unit_cost_usd=round(unit_cost, 2),
            manufactured_date=mfg_date,
            expiry_date=exp_date,
            received_at=datetime.now(timezone.utc),
            status=compute_batch_status(qty, policy.min_safety_stock, exp_date, today),
        )
        db.add(batch)
        seen_in_csv.add(batch_num)
        existing_batches.add(batch_num)
        created_count += 1

    if created_count > 0:
        db.add(
            AuditLog(
                hospital_id=hospital.id,
                actor_email=actor_email,
                actor_role=actor_role,
                action="INVENTORY_CSV_IMPORT",
                resource_type="inventory_batch",
                resource_id=f"{hospital.code}:CSV",
                status="SUCCESS",
                details=f"Imported {created_count} batch(es) via CSV ({skipped_count} row(s) skipped).",
                created_at=datetime.now(timezone.utc),
            )
        )
        db.commit()
    cache_service.invalidate_hospital(hospital.id)

    return CsvImportResponse(
        created_count=created_count,
        skipped_count=skipped_count,
        errors=errors,
    )


def record_daily_consumption(
    db: Session,
    *,
    hospital: Hospital,
    actor_email: str,
    actor_role: str,
    payload: DailyConsumptionRecordRequest,
) -> DailyConsumptionRecordResponse:
    """Record or update a daily consumption entry for a department and medicine, then invalidate forecast cache."""
    dept = (
        db.query(Department)
        .filter(Department.id == payload.department_id, Department.hospital_id == hospital.id)
        .first()
    )
    if not dept:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Department not found in active hospital.",
        )

    med = db.get(Medicine, payload.medicine_id)
    if not med:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Medicine not found.")

    existing = (
        db.query(DailyConsumption)
        .filter(
            DailyConsumption.hospital_id == hospital.id,
            DailyConsumption.department_id == dept.id,
            DailyConsumption.medicine_id == med.id,
            DailyConsumption.record_date == payload.record_date,
        )
        .first()
    )
    if existing:
        existing.units_consumed = payload.units_consumed
        existing.stockout_occurred = payload.stockout_occurred
        action_label = "UPDATED"
    else:
        current_stock = int(
            db.query(func.coalesce(func.sum(InventoryBatch.quantity_on_hand), 0))
            .filter(
                InventoryBatch.hospital_id == hospital.id,
                InventoryBatch.department_id == dept.id,
                InventoryBatch.medicine_id == med.id,
            )
            .scalar()
            or 0
        )
        db.add(
            DailyConsumption(
                hospital_id=hospital.id,
                department_id=dept.id,
                medicine_id=med.id,
                record_date=payload.record_date,
                units_consumed=payload.units_consumed,
                opening_stock=current_stock + payload.units_consumed,
                closing_stock=current_stock,
                stockout_occurred=payload.stockout_occurred,
            )
        )
        action_label = "CREATED"

    db.add(
        AuditLog(
            hospital_id=hospital.id,
            actor_email=actor_email,
            actor_role=actor_role,
            action="DAILY_CONSUMPTION_RECORDED",
            resource_type="daily_consumption",
            resource_id=f"{dept.code}:{med.ndc_code}:{payload.record_date.isoformat()}",
            status="SUCCESS",
            details=(
                f"{action_label} daily usage: {payload.units_consumed} {med.unit_of_measure}(s) of "
                f"{med.name} in {dept.name} on {payload.record_date.isoformat()}."
            ),
            created_at=datetime.now(timezone.utc),
        )
    )
    db.commit()
    cache_service.invalidate_hospital(hospital.id)

    return DailyConsumptionRecordResponse(
        department_id=dept.id,
        department_code=dept.code,
        medicine_id=med.id,
        medicine_name=med.name,
        record_date=payload.record_date,
        units_consumed=payload.units_consumed,
        stockout_occurred=payload.stockout_occurred,
        action=action_label,
    )


def import_consumption_csv(
    db: Session,
    *,
    hospital: Hospital,
    actor_email: str,
    actor_role: str,
    csv_text: str,
    scoped_department_id: int | None = None,
) -> ConsumptionCsvImportResponse:
    """
    Bulk import historical daily consumption records from CSV.
    Required columns: department_code, medicine_ndc, record_date (YYYY-MM-DD), units_consumed.
    Optional column: stockout_occurred (true/false/1/0).
    """
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    required_cols = {"department_code", "medicine_ndc", "record_date", "units_consumed"}
    if not reader.fieldnames or not required_cols.issubset({c.strip() for c in reader.fieldnames}):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"CSV missing required columns: {', '.join(sorted(required_cols))}",
        )

    dept_by_code = {
        d.code.upper(): d
        for d in db.query(Department).filter(Department.hospital_id == hospital.id).all()
    }
    med_by_ndc = {m.ndc_code.strip(): m for m in db.query(Medicine).all()}

    upserted_count = 0
    skipped_count = 0
    errors: list[CsvImportRowError] = []

    for row_num, raw_row in enumerate(reader, start=2):
        if row_num - 1 > MAX_CSV_IMPORT_ROWS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"CSV upload exceeds maximum allowed {MAX_CSV_IMPORT_ROWS} rows.",
            )
        row = {k.strip(): (v.strip() if v is not None else "") for k, v in raw_row.items() if k}
        dept = dept_by_code.get(row.get("department_code", "").upper())
        if not dept:
            errors.append(CsvImportRowError(row_number=row_num, error="Unknown department_code in active hospital"))
            skipped_count += 1
            continue
        if scoped_department_id is not None and dept.id != scoped_department_id:
            errors.append(CsvImportRowError(row_number=row_num, error="Department outside your assigned scope"))
            skipped_count += 1
            continue

        med = med_by_ndc.get(row.get("medicine_ndc", ""))
        if not med:
            errors.append(CsvImportRowError(row_number=row_num, error="Unknown medicine_ndc"))
            skipped_count += 1
            continue

        try:
            rec_date = date.fromisoformat(row.get("record_date", ""))
        except ValueError:
            errors.append(CsvImportRowError(row_number=row_num, error="Invalid record_date (use YYYY-MM-DD)"))
            skipped_count += 1
            continue

        try:
            units = int(row.get("units_consumed", ""))
            if units < 0:
                raise ValueError("negative")
        except ValueError:
            errors.append(CsvImportRowError(row_number=row_num, error="units_consumed must be a non-negative integer"))
            skipped_count += 1
            continue

        stockout_flag = row.get("stockout_occurred", "").lower() in {"true", "1", "yes"}
        existing = (
            db.query(DailyConsumption)
            .filter(
                DailyConsumption.hospital_id == hospital.id,
                DailyConsumption.department_id == dept.id,
                DailyConsumption.medicine_id == med.id,
                DailyConsumption.record_date == rec_date,
            )
            .first()
        )
        if existing:
            existing.units_consumed = units
            existing.stockout_occurred = stockout_flag
        else:
            db.add(
                DailyConsumption(
                    hospital_id=hospital.id,
                    department_id=dept.id,
                    medicine_id=med.id,
                    record_date=rec_date,
                    units_consumed=units,
                    opening_stock=units,
                    closing_stock=0,
                    stockout_occurred=stockout_flag,
                )
            )
        upserted_count += 1

    if upserted_count > 0:
        db.add(
            AuditLog(
                hospital_id=hospital.id,
                actor_email=actor_email,
                actor_role=actor_role,
                action="CONSUMPTION_CSV_IMPORT",
                resource_type="daily_consumption",
                resource_id=f"{hospital.code}:CONSUMPTION_CSV",
                status="SUCCESS",
                details=f"Imported {upserted_count} daily consumption record(s) via CSV ({skipped_count} skipped).",
                created_at=datetime.now(timezone.utc),
            )
        )
        db.commit()
        cache_service.invalidate_hospital(hospital.id)

    return ConsumptionCsvImportResponse(
        upserted_count=upserted_count,
        skipped_count=skipped_count,
        errors=errors,
    )
