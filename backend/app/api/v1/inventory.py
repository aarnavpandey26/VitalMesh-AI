from datetime import date, timedelta

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import case, func
from sqlalchemy.orm import Session, joinedload

from app.api.deps import ActiveSession, require_permission, resolve_department_scope
from app.core.database import get_db
from app.core.rate_limit import rate_limit
from app.models import DailyConsumption, InventoryBatch
from app.schemas.inventory import (
    ConsumptionCsvImportResponse,
    ConsumptionHistoryResponse,
    ConsumptionPoint,
    CsvImportResponse,
    DailyConsumptionRecordRequest,
    DailyConsumptionRecordResponse,
    FefoDispenseRequest,
    FefoDispenseResponse,
    HospitalInventorySummaryResponse,
    InventoryBatchCreate,
    InventoryBatchRead,
    InventoryBatchUpdate,
)
from app.services import inventory_service

router = APIRouter(prefix="/inventory", tags=["Inventory & FEFO Management"])


class CsvImportPayload(BaseModel):
    csv_content: str = Field(..., min_length=1, max_length=512_000)


def serialize_batch(batch: InventoryBatch, today: date) -> InventoryBatchRead:
    return inventory_service.serialize_batch_read(batch, today)


@router.get("/summary", response_model=HospitalInventorySummaryResponse)
def get_hospital_inventory_summary(
    search: str | None = Query(default=None),
    category: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    department_id: int | None = Query(default=None),
    sort_by: str = Query(default="medicine_name"),
    sort_dir: str = Query(default="asc"),
    session: ActiveSession = Depends(require_permission("inventory:read")),
    db: Session = Depends(get_db),
) -> HospitalInventorySummaryResponse:
    """
    Hospital-level medicine inventory strictly aggregated from department batch records
    with FEFO batch lists, consumption velocity, predicted days remaining, and status.
    """
    scoped_dept_id = resolve_department_scope(session, department_id, db)
    return inventory_service.get_hospital_inventory_summary(
        db,
        session.active_hospital,
        search=search,
        category=category,
        status_filter=status_filter,
        department_id=scoped_dept_id,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )


@router.get("/batches", response_model=list[InventoryBatchRead])
def list_inventory_batches(
    department_id: int | None = Query(default=None),
    medicine_id: int | None = Query(default=None),
    criticality: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None),
    session: ActiveSession = Depends(require_permission("inventory:read")),
    db: Session = Depends(get_db),
) -> list[InventoryBatchRead]:
    """List hospital-scoped inventory batches ordered by FEFO (earliest expiry first)."""
    query = (
        db.query(InventoryBatch)
        .options(
            joinedload(InventoryBatch.hospital),
            joinedload(InventoryBatch.department),
            joinedload(InventoryBatch.medicine),
            joinedload(InventoryBatch.supplier),
        )
        .filter(InventoryBatch.hospital_id == session.active_hospital.id)
    )

    scoped_dept_id = resolve_department_scope(session, department_id, db)
    if scoped_dept_id is not None:
        query = query.filter(InventoryBatch.department_id == scoped_dept_id)
    if medicine_id is not None:
        query = query.filter(InventoryBatch.medicine_id == medicine_id)
    if status_filter:
        query = query.filter(InventoryBatch.status == status_filter.upper())

    batches = query.order_by(InventoryBatch.expiry_date.asc(), InventoryBatch.id.asc()).all()
    today = date.today()
    serialized = [serialize_batch(b, today) for b in batches]

    if criticality:
        target_crit = criticality.upper()
        serialized = [b for b in serialized if b.criticality == target_crit]
    if search:
        needle = search.strip().lower()
        serialized = [
            b
            for b in serialized
            if needle in b.medicine_name.lower()
            or needle in b.batch_number.lower()
            or needle in b.ndc_code.lower()
            or needle in b.department_name.lower()
            or needle in b.strength.lower()
        ]

    return serialized


@router.post("/batches", response_model=InventoryBatchRead, status_code=201)
def create_inventory_batch(
    payload: InventoryBatchCreate,
    session: ActiveSession = Depends(require_permission("inventory:write")),
    db: Session = Depends(get_db),
) -> InventoryBatchRead:
    """Add a new department-level inventory batch (prevents negative stock & duplicate batch numbers)."""
    resolve_department_scope(session, payload.department_id, db)
    return inventory_service.create_inventory_batch(
        db,
        hospital=session.active_hospital,
        actor_email=session.user.email,
        actor_role=session.user.role,
        payload=payload,
    )


@router.put("/batches/{batch_id}", response_model=InventoryBatchRead)
def update_inventory_batch(
    batch_id: int,
    payload: InventoryBatchUpdate,
    session: ActiveSession = Depends(require_permission("inventory:write")),
    db: Session = Depends(get_db),
) -> InventoryBatchRead:
    """Update an existing inventory batch (quantity, expiry, department, safety stock)."""
    if session.assigned_department is not None:
        existing_batch = db.get(InventoryBatch, batch_id)
        if existing_batch and existing_batch.hospital_id == session.active_hospital.id:
            resolve_department_scope(session, existing_batch.department_id, db)
        if payload.department_id is not None:
            resolve_department_scope(session, payload.department_id, db)
    return inventory_service.update_inventory_batch(
        db,
        hospital=session.active_hospital,
        batch_id=batch_id,
        actor_email=session.user.email,
        actor_role=session.user.role,
        payload=payload,
    )


@router.delete(
    "/batches/{batch_id}",
    dependencies=[Depends(rate_limit("inventory_delete", lambda s: s.rate_limit_destructive_per_minute))],
)
def delete_inventory_batch(
    batch_id: int,
    session: ActiveSession = Depends(require_permission("inventory:write")),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Delete an inventory batch belonging to the active hospital."""
    if session.assigned_department is not None:
        existing_batch = db.get(InventoryBatch, batch_id)
        if existing_batch and existing_batch.hospital_id == session.active_hospital.id:
            resolve_department_scope(session, existing_batch.department_id, db)
    return inventory_service.delete_inventory_batch(
        db,
        hospital=session.active_hospital,
        batch_id=batch_id,
        actor_email=session.user.email,
        actor_role=session.user.role,
    )


@router.post("/dispense-fefo", response_model=FefoDispenseResponse)
def dispense_fefo_stock(
    payload: FefoDispenseRequest,
    session: ActiveSession = Depends(require_permission("inventory:write")),
    db: Session = Depends(get_db),
) -> FefoDispenseResponse:
    """Dispense units from a department using strict FEFO (First Expiry, First Out) logic."""
    resolve_department_scope(session, payload.department_id, db)
    return inventory_service.dispense_fefo(
        db,
        hospital=session.active_hospital,
        actor_email=session.user.email,
        actor_role=session.user.role,
        payload=payload,
    )


@router.get("/export-csv", response_class=PlainTextResponse)
def export_inventory_csv(
    department_id: int | None = Query(default=None),
    session: ActiveSession = Depends(require_permission("inventory:read")),
    db: Session = Depends(get_db),
) -> PlainTextResponse:
    """Export active hospital's (or assigned department's) batch inventory as CSV."""
    scoped_dept_id = resolve_department_scope(session, department_id, db)
    csv_body = inventory_service.export_inventory_csv(
        db, session.active_hospital, department_id=scoped_dept_id
    )
    filename = f"vitalmesh-{session.active_hospital.code.lower()}-inventory.csv"
    return PlainTextResponse(
        content=csv_body,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post(
    "/import-csv",
    response_model=CsvImportResponse,
    dependencies=[Depends(rate_limit("csv_import", lambda s: s.rate_limit_expensive_per_minute))],
)
def import_inventory_csv(
    payload: CsvImportPayload,
    session: ActiveSession = Depends(require_permission("inventory:write")),
    db: Session = Depends(get_db),
) -> CsvImportResponse:
    """Validate and import department batches from CSV (blocks negative & duplicate batches)."""
    return inventory_service.import_inventory_csv(
        db,
        hospital=session.active_hospital,
        actor_email=session.user.email,
        actor_role=session.user.role,
        csv_text=payload.csv_content,
    )


@router.get("/consumption", response_model=ConsumptionHistoryResponse)
def get_consumption_history(
    days: int = Query(default=90, ge=7, le=90),
    medicine_id: int | None = Query(default=None),
    department_id: int | None = Query(default=None),
    session: ActiveSession = Depends(require_permission("inventory:read")),
    db: Session = Depends(get_db),
) -> ConsumptionHistoryResponse:
    """Aggregate hospital-scoped daily consumption history over up to 90 days."""
    cutoff = date.today() - timedelta(days=days - 1)
    query = db.query(
        DailyConsumption.record_date.label("record_date"),
        func.coalesce(func.sum(DailyConsumption.units_consumed), 0).label("total_units"),
        func.coalesce(
            func.sum(case((DailyConsumption.stockout_occurred.is_(True), 1), else_=0)),
            0,
        ).label("stockouts"),
    ).filter(
        DailyConsumption.hospital_id == session.active_hospital.id,
        DailyConsumption.record_date >= cutoff,
    )

    scoped_dept_id = resolve_department_scope(session, department_id, db)
    if medicine_id is not None:
        query = query.filter(DailyConsumption.medicine_id == medicine_id)
    if scoped_dept_id is not None:
        query = query.filter(DailyConsumption.department_id == scoped_dept_id)

    rows = query.group_by(DailyConsumption.record_date).order_by(DailyConsumption.record_date.asc()).all()
    series = [
        ConsumptionPoint(
            record_date=row.record_date,
            total_units_consumed=int(row.total_units or 0),
            stockout_events=int(row.stockouts or 0),
        )
        for row in rows
    ]
    total_units = sum(p.total_units_consumed for p in series)
    total_stockouts = sum(p.stockout_events for p in series)
    avg_daily = round(total_units / len(series), 1) if series else 0.0

    return ConsumptionHistoryResponse(
        hospital_id=session.active_hospital.id,
        hospital_name=session.active_hospital.name,
        days=days,
        medicine_id=medicine_id,
        department_id=scoped_dept_id,
        total_units_consumed=total_units,
        avg_daily_units=avg_daily,
        total_stockout_events=total_stockouts,
        series=series,
    )


@router.post("/consumption", response_model=DailyConsumptionRecordResponse, status_code=201)
def record_daily_consumption(
    payload: DailyConsumptionRecordRequest,
    session: ActiveSession = Depends(require_permission("inventory:write")),
    db: Session = Depends(get_db),
) -> DailyConsumptionRecordResponse:
    """Record or update a daily consumption entry for a department and medicine."""
    scoped_dept_id = resolve_department_scope(session, payload.department_id, db)
    if scoped_dept_id != payload.department_id:
        payload = payload.model_copy(update={"department_id": scoped_dept_id})
    return inventory_service.record_daily_consumption(
        db,
        hospital=session.active_hospital,
        actor_email=session.user.email,
        actor_role=session.user.role,
        payload=payload,
    )


@router.post(
    "/consumption/import-csv",
    response_model=ConsumptionCsvImportResponse,
    dependencies=[Depends(rate_limit("csv_import", lambda s: s.rate_limit_expensive_per_minute))],
)
def import_consumption_csv(
    payload: CsvImportPayload,
    session: ActiveSession = Depends(require_permission("inventory:write")),
    db: Session = Depends(get_db),
) -> ConsumptionCsvImportResponse:
    """Bulk import historical daily consumption records from CSV."""
    scoped_dept_id = session.assigned_department.id if session.assigned_department else None
    return inventory_service.import_consumption_csv(
        db,
        hospital=session.active_hospital,
        actor_email=session.user.email,
        actor_role=session.user.role,
        csv_text=payload.csv_content,
        scoped_department_id=scoped_dept_id,
    )
