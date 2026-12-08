from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import case, func
from sqlalchemy.orm import Session

from app.api.deps import ActiveSession, require_permission, resolve_department_scope
from app.core.database import get_db
from app.models import DailyConsumption, Department, DepartmentSafetyStock, Hospital, InventoryBatch
from app.schemas.hospital import (
    DepartmentAvailabilityMatrixResponse,
    DepartmentDetailResponse,
    DepartmentSummary,
    HospitalDetailRead,
    HospitalRead,
)
from app.schemas.inventory import DepartmentSafetyStockUpdate
from app.services import inventory_service
from app.services.geo import estimate_transit_hours, haversine_km

router = APIRouter(prefix="/hospitals", tags=["Hospitals & Departments"])


def _build_department_summaries(db: Session, hospital_id: int) -> list[DepartmentSummary]:
    cutoff_30d = date.today() - timedelta(days=29)
    departments = (
        db.query(Department)
        .filter(Department.hospital_id == hospital_id)
        .order_by(Department.id.asc())
        .all()
    )

    batch_stats = {
        row.department_id: row
        for row in db.query(
            InventoryBatch.department_id.label("department_id"),
            func.count(InventoryBatch.id).label("batch_count"),
            func.coalesce(func.sum(InventoryBatch.quantity_on_hand), 0).label("total_units"),
            func.coalesce(
                func.sum(
                    case(
                        (InventoryBatch.status.in_(["LOW_STOCK", "CRITICAL_LOW", "EXPIRING_SOON", "EXPIRED"]), 1),
                        else_=0,
                    )
                ),
                0,
            ).label("at_risk"),
        )
        .filter(InventoryBatch.hospital_id == hospital_id)
        .group_by(InventoryBatch.department_id)
        .all()
    }

    safety_totals = {
        row.department_id: int(row.safety_sum or 0)
        for row in db.query(
            DepartmentSafetyStock.department_id.label("department_id"),
            func.coalesce(func.sum(DepartmentSafetyStock.min_safety_stock), 0).label("safety_sum"),
        )
        .filter(DepartmentSafetyStock.hospital_id == hospital_id)
        .group_by(DepartmentSafetyStock.department_id)
        .all()
    }

    consumption_stats = {
        row.department_id: int(row.units_30d or 0)
        for row in db.query(
            DailyConsumption.department_id.label("department_id"),
            func.coalesce(func.sum(DailyConsumption.units_consumed), 0).label("units_30d"),
        )
        .filter(
            DailyConsumption.hospital_id == hospital_id,
            DailyConsumption.record_date >= cutoff_30d,
        )
        .group_by(DailyConsumption.department_id)
        .all()
    }

    results: list[DepartmentSummary] = []
    for dept in departments:
        b = batch_stats.get(dept.id)
        results.append(
            DepartmentSummary(
                id=dept.id,
                hospital_id=dept.hospital_id,
                code=dept.code,
                name=dept.name,
                specialty=dept.specialty,
                bed_count=dept.bed_count,
                demand_multiplier=dept.demand_multiplier,
                is_critical_care=dept.is_critical_care,
                active_batch_count=int(b.batch_count) if b else 0,
                total_units_on_hand=int(b.total_units) if b else 0,
                total_safety_stock=safety_totals.get(dept.id, 0),
                low_or_critical_batches=int(b.at_risk) if b else 0,
                units_consumed_30d=consumption_stats.get(dept.id, 0),
            )
        )
    return results


@router.get("", response_model=list[HospitalRead])
def list_hospitals(
    network_directory: bool = False,
    session: ActiveSession = Depends(require_permission("hospital:read")),
    db: Session = Depends(get_db),
) -> list[HospitalRead]:
    active = session.active_hospital
    if network_directory:
        if "network:read" not in session.permissions:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Missing required permission: network:read",
            )
        hospitals = db.query(Hospital).order_by(Hospital.id.asc()).all()
    else:
        hospitals = list(session.assigned_hospitals)

    dept_counts = {
        row.hospital_id: int(row.cnt)
        for row in db.query(
            Department.hospital_id.label("hospital_id"),
            func.count(Department.id).label("cnt"),
        )
        .group_by(Department.hospital_id)
        .all()
    }

    output: list[HospitalRead] = []
    for hosp in hospitals:
        if hosp.id == active.id:
            dist_km = 0.0
            transit_hrs = 0.0
        else:
            dist_km = haversine_km(active.latitude, active.longitude, hosp.latitude, hosp.longitude)
            transit_hrs = estimate_transit_hours(dist_km, cold_chain=True)
        output.append(
            HospitalRead(
                id=hosp.id,
                code=hosp.code,
                name=hosp.name,
                tier=hosp.tier,
                city=hosp.city,
                state=hosp.state,
                region=hosp.region,
                latitude=hosp.latitude,
                longitude=hosp.longitude,
                bed_capacity=hosp.bed_capacity,
                is_cold_chain_hub=hosp.is_cold_chain_hub,
                department_count=dept_counts.get(hosp.id, 0),
                distance_from_active_km=dist_km,
                estimated_transit_hours=transit_hrs,
            )
        )
    return output


@router.get("/current", response_model=HospitalDetailRead)
def get_active_hospital_detail(
    session: ActiveSession = Depends(require_permission("hospital:read")),
    db: Session = Depends(get_db),
) -> HospitalDetailRead:
    hosp = session.active_hospital
    departments = _build_department_summaries(db, hosp.id)
    if session.assigned_department is not None:
        departments = [d for d in departments if d.id == session.assigned_department.id]
    return HospitalDetailRead(
        id=hosp.id,
        code=hosp.code,
        name=hosp.name,
        tier=hosp.tier,
        city=hosp.city,
        state=hosp.state,
        region=hosp.region,
        latitude=hosp.latitude,
        longitude=hosp.longitude,
        bed_capacity=hosp.bed_capacity,
        is_cold_chain_hub=hosp.is_cold_chain_hub,
        department_count=len(departments),
        distance_from_active_km=0.0,
        estimated_transit_hours=0.0,
        departments=departments,
    )


@router.get("/current/availability-matrix", response_model=DepartmentAvailabilityMatrixResponse)
def get_department_availability_matrix(
    session: ActiveSession = Depends(require_permission("inventory:read")),
    db: Session = Depends(get_db),
) -> DepartmentAvailabilityMatrixResponse:
    """View medicine availability across departments within the selected hospital."""
    matrix = inventory_service.get_department_availability_matrix(db, session.active_hospital)
    if session.assigned_department is not None:
        allowed_id = session.assigned_department.id
        allowed_code = session.assigned_department.code
        matrix.departments = [d for d in matrix.departments if d.id == allowed_id]
        for row in matrix.rows:
            row.department_quantities = {
                k: v for k, v in row.department_quantities.items() if k == allowed_code
            }
            row.department_safety_stocks = {
                k: v for k, v in row.department_safety_stocks.items() if k == allowed_code
            }
    return matrix


@router.get("/current/departments/{department_id}", response_model=DepartmentDetailResponse)
def get_single_department_detail(
    department_id: int,
    session: ActiveSession = Depends(require_permission("inventory:read")),
    db: Session = Depends(get_db),
) -> DepartmentDetailResponse:
    """Return a department's own FEFO inventory, safety stocks, and 90-day consumption history."""
    scoped_dept_id = resolve_department_scope(session, department_id, db)
    dept = (
        db.query(Department)
        .filter(
            Department.id == scoped_dept_id,
            Department.hospital_id == session.active_hospital.id,
        )
        .first()
    )
    if not dept:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Department not found within the active hospital.",
        )
    return inventory_service.get_department_full_detail(db, session.active_hospital, dept)


@router.put("/current/departments/{department_id}/safety-stock/{medicine_id}")
def update_department_safety_stock(
    department_id: int,
    medicine_id: int,
    payload: DepartmentSafetyStockUpdate,
    session: ActiveSession = Depends(require_permission("inventory:write")),
    db: Session = Depends(get_db),
) -> dict:
    """Persist per-department minimum safety stock and par level for a medicine."""
    scoped_dept_id = resolve_department_scope(session, department_id, db)
    return inventory_service.update_department_safety_stock(
        db,
        hospital=session.active_hospital,
        department_id=scoped_dept_id,
        medicine_id=medicine_id,
        actor_email=session.user.email,
        actor_role=session.user.role,
        payload=payload,
    )


@router.get("/{hospital_id}/departments", response_model=list[DepartmentSummary])
def get_hospital_departments(
    hospital_id: int,
    session: ActiveSession = Depends(require_permission("hospital:read")),
    db: Session = Depends(get_db),
) -> list[DepartmentSummary]:
    if hospital_id not in session.assigned_hospital_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot inspect departments belonging to an unassigned hospital.",
        )
    target = db.get(Hospital, hospital_id)
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hospital not found")
    summaries = _build_department_summaries(db, hospital_id)
    if session.assigned_department is not None:
        summaries = [d for d in summaries if d.id == session.assigned_department.id]
    return summaries
