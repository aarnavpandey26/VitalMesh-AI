from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import ActiveSession, record_audit_event, require_permission
from app.core.database import get_db
from app.models import DailyConsumption, InventoryBatch, Medicine, Supplier
from app.schemas.medicine import MedicineCatalogItem, MedicineCreate, SupplierRead
from app.services.geo import estimate_transit_hours, haversine_km

router = APIRouter(tags=["Medicines & Suppliers"])


@router.get("/medicines", response_model=list[MedicineCatalogItem])
def list_medicines(
    criticality: str | None = Query(default=None),
    search: str | None = Query(default=None),
    session: ActiveSession = Depends(require_permission("medicines:read")),
    db: Session = Depends(get_db),
) -> list[MedicineCatalogItem]:
    """List the 30-medicine formulary enriched with active-hospital stock and 30-day usage."""
    hospital_id = session.active_hospital.id
    cutoff_30d = date.today() - timedelta(days=29)

    query = db.query(Medicine)
    if criticality:
        query = query.filter(Medicine.criticality == criticality.upper())
    if search:
        pattern = f"%{search.strip()}%"
        query = query.filter(
            (Medicine.name.ilike(pattern))
            | (Medicine.generic_name.ilike(pattern))
            | (Medicine.therapeutic_class.ilike(pattern))
            | (Medicine.ndc_code.ilike(pattern))
        )
    medicines = query.order_by(Medicine.id.asc()).all()

    stock_by_med = {
        row.medicine_id: (int(row.units or 0), int(row.batches or 0))
        for row in db.query(
            InventoryBatch.medicine_id.label("medicine_id"),
            func.coalesce(func.sum(InventoryBatch.quantity_on_hand), 0).label("units"),
            func.count(InventoryBatch.id).label("batches"),
        )
        .filter(InventoryBatch.hospital_id == hospital_id)
        .group_by(InventoryBatch.medicine_id)
        .all()
    }

    usage_by_med = {
        row.medicine_id: float(row.units_30d or 0) / 30.0
        for row in db.query(
            DailyConsumption.medicine_id.label("medicine_id"),
            func.coalesce(func.sum(DailyConsumption.units_consumed), 0).label("units_30d"),
        )
        .filter(
            DailyConsumption.hospital_id == hospital_id,
            DailyConsumption.record_date >= cutoff_30d,
        )
        .group_by(DailyConsumption.medicine_id)
        .all()
    }

    items: list[MedicineCatalogItem] = []
    for med in medicines:
        units, batches = stock_by_med.get(med.id, (0, 0))
        avg_daily = round(usage_by_med.get(med.id, 0.0), 1)
        dos = round(units / avg_daily, 1) if avg_daily > 0 else None
        items.append(
            MedicineCatalogItem(
                id=med.id,
                ndc_code=med.ndc_code,
                name=med.name,
                generic_name=med.generic_name,
                strength=med.strength,
                therapeutic_class=med.therapeutic_class,
                dosage_form=med.dosage_form,
                unit_of_measure=med.unit_of_measure,
                criticality=med.criticality,
                storage_requirement=med.storage_requirement,
                unit_cost_usd=med.unit_cost_usd,
                default_reorder_days=med.default_reorder_days,
                shelf_life_days=med.shelf_life_days,
                hospital_units_on_hand=units,
                hospital_batch_count=batches,
                hospital_avg_daily_use_30d=avg_daily,
                estimated_days_of_supply=dos,
            )
        )
    return items


@router.post("/medicines", response_model=MedicineCatalogItem, status_code=status.HTTP_201_CREATED)
def create_medicine(
    payload: MedicineCreate,
    session: ActiveSession = Depends(require_permission("inventory:write")),
    db: Session = Depends(get_db),
) -> MedicineCatalogItem:
    """Register a new medicine in the formulary catalog."""
    existing = db.query(Medicine).filter(Medicine.ndc_code == payload.ndc_code.strip()).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Medicine with NDC code '{payload.ndc_code}' already exists.",
        )

    med = Medicine(
        ndc_code=payload.ndc_code.strip(),
        name=payload.name.strip(),
        generic_name=payload.generic_name.strip(),
        strength=payload.strength.strip(),
        therapeutic_class=payload.therapeutic_class.strip(),
        dosage_form=payload.dosage_form.strip(),
        unit_of_measure=payload.unit_of_measure.strip(),
        criticality=payload.criticality.upper(),
        storage_requirement=payload.storage_requirement.upper(),
        unit_cost_usd=round(payload.unit_cost_usd, 2),
        default_reorder_days=payload.default_reorder_days,
        shelf_life_days=payload.shelf_life_days,
    )
    db.add(med)
    db.commit()
    db.refresh(med)

    record_audit_event(
        db,
        hospital_id=session.active_hospital.id,
        actor_email=session.user.email,
        actor_role=session.user.role,
        action="MEDICINE_CREATED",
        resource_type="medicine",
        resource_id=med.ndc_code,
        details=f"Registered new formulary medicine {med.name} ({med.strength}, {med.dosage_form}).",
    )
    return MedicineCatalogItem.model_validate(med)


@router.get("/suppliers", response_model=list[SupplierRead])
def list_suppliers(
    session: ActiveSession = Depends(require_permission("suppliers:read")),
    db: Session = Depends(get_db),
) -> list[SupplierRead]:
    """List contracted pharmaceutical suppliers with calculated distance to the active hospital."""
    active_hosp = session.active_hospital
    suppliers = db.query(Supplier).order_by(Supplier.avg_lead_time_days.asc()).all()

    batch_counts = {
        row.supplier_id: int(row.cnt)
        for row in db.query(
            InventoryBatch.supplier_id.label("supplier_id"),
            func.count(InventoryBatch.id).label("cnt"),
        )
        .filter(InventoryBatch.hospital_id == active_hosp.id)
        .group_by(InventoryBatch.supplier_id)
        .all()
    }

    result: list[SupplierRead] = []
    for sup in suppliers:
        dist_km = haversine_km(active_hosp.latitude, active_hosp.longitude, sup.latitude, sup.longitude)
        transit_hrs = estimate_transit_hours(dist_km, cold_chain=sup.cold_chain_capable)
        result.append(
            SupplierRead(
                id=sup.id,
                code=sup.code,
                name=sup.name,
                city=sup.city,
                state=sup.state,
                latitude=sup.latitude,
                longitude=sup.longitude,
                avg_lead_time_days=sup.avg_lead_time_days,
                min_lead_time_days=sup.min_lead_time_days,
                max_lead_time_days=sup.max_lead_time_days,
                on_time_reliability=sup.on_time_reliability,
                cold_chain_capable=sup.cold_chain_capable,
                contact_email=sup.contact_email,
                contract_tier=sup.contract_tier,
                distance_to_hospital_km=dist_km,
                estimated_transit_hours=transit_hrs,
                active_batches_supplied=batch_counts.get(sup.id, 0),
            )
        )
    return result
