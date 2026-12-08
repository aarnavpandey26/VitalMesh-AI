from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session, joinedload

from app.api.deps import ActiveSession, require_permission
from app.core.database import get_db
from app.models import AuditLog, PurchaseOrder
from app.schemas.operations import AuditLogRead, PurchaseOrderRead

router = APIRouter(tags=["Operations & Governance"])


@router.get("/purchase-orders", response_model=list[PurchaseOrderRead])
def list_purchase_orders(
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=200, ge=1, le=500),
    session: ActiveSession = Depends(require_permission("orders:read")),
    db: Session = Depends(get_db),
) -> list[PurchaseOrderRead]:
    """List hospital-scoped purchase orders (requires orders:read permission)."""
    query = (
        db.query(PurchaseOrder)
        .options(
            joinedload(PurchaseOrder.hospital),
            joinedload(PurchaseOrder.supplier),
            joinedload(PurchaseOrder.medicine),
        )
        .filter(PurchaseOrder.hospital_id == session.active_hospital.id)
    )
    if status_filter:
        query = query.filter(PurchaseOrder.status == status_filter.upper())

    orders = query.order_by(PurchaseOrder.ordered_at.desc()).limit(limit).all()
    return [
        PurchaseOrderRead(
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
        )
        for po in orders
    ]


@router.get("/audit-logs", response_model=list[AuditLogRead])
def list_audit_logs(
    limit: int = Query(default=50, ge=1, le=200),
    all_hospitals: bool = Query(default=False),
    session: ActiveSession = Depends(require_permission("audit:read")),
    db: Session = Depends(get_db),
) -> list[AuditLogRead]:
    """List governance audit logs (requires audit:read — HOSPITAL_ADMIN or NETWORK_ADMIN)."""
    query = db.query(AuditLog).options(joinedload(AuditLog.hospital))
    if all_hospitals and session.is_network_admin:
        query = query.filter(AuditLog.hospital_id.in_(session.assigned_hospital_ids))
    else:
        query = query.filter(AuditLog.hospital_id == session.active_hospital.id)

    logs = query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit).all()
    return [
        AuditLogRead(
            id=entry.id,
            hospital_id=entry.hospital_id,
            hospital_code=entry.hospital.code if entry.hospital else "NETWORK",
            actor_email=entry.actor_email,
            actor_role=entry.actor_role,
            action=entry.action,
            resource_type=entry.resource_type,
            resource_id=entry.resource_id,
            status=entry.status,
            details=entry.details,
            created_at=entry.created_at,
        )
        for entry in logs
    ]
