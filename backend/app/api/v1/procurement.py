from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import ActiveSession, require_permission, resolve_department_scope
from app.core.database import get_db
from app.schemas.procurement import (
    CreateDraftPurchaseOrderRequest,
    ProcurementPlanResponse,
    PurchaseOrderActionResponse,
    ReceivePurchaseOrderRequest,
)
from app.services import procurement_service

router = APIRouter(prefix="/procurement", tags=["Intelligent Procurement Planning"])


@router.get("/plan", response_model=ProcurementPlanResponse)
def get_procurement_plan(
    horizon_days: int = Query(default=30, ge=7, le=90),
    department_id: int | None = Query(default=None),
    urgency: str | None = Query(default=None),
    search: str | None = Query(default=None),
    include_covered: bool = Query(default=False),
    session: ActiveSession = Depends(require_permission("orders:read")),
    db: Session = Depends(get_db),
) -> ProcurementPlanResponse:
    """
    Centralized deterministic procurement planning engine.
    Evaluates usable inventory, safety stock, emergency reserves, confirmed incoming POs/transfers,
    and feasible intra/inter-hospital redistribution before recommending external procurement.
    """
    scoped_dept_id = resolve_department_scope(session, department_id, db)
    return procurement_service.get_procurement_plan(
        db,
        active_hospital=session.active_hospital,
        horizon_days=horizon_days,
        department_id=scoped_dept_id,
        urgency_filter=urgency,
        search=search,
        include_covered=include_covered,
    )


@router.post(
    "/orders",
    response_model=PurchaseOrderActionResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_draft_purchase_order(
    payload: CreateDraftPurchaseOrderRequest,
    session: ActiveSession = Depends(require_permission("orders:write")),
    db: Session = Depends(get_db),
) -> PurchaseOrderActionResponse:
    """Create a DRAFT (or approved) purchase order with duplicate procurement protection."""
    return procurement_service.create_draft_purchase_order(
        db,
        active_hospital=session.active_hospital,
        actor_email=session.user.email,
        actor_role=session.user.role,
        payload=payload,
    )


@router.post("/orders/{po_id}/approve", response_model=PurchaseOrderActionResponse)
def approve_purchase_order(
    po_id: int,
    session: ActiveSession = Depends(require_permission("orders:write")),
    db: Session = Depends(get_db),
) -> PurchaseOrderActionResponse:
    """Approve a DRAFT purchase order so it enters the confirmed incoming replenishment pipeline."""
    return procurement_service.approve_purchase_order(
        db,
        active_hospital=session.active_hospital,
        po_id=po_id,
        actor_email=session.user.email,
        actor_role=session.user.role,
    )


@router.post("/orders/{po_id}/cancel", response_model=PurchaseOrderActionResponse)
def cancel_purchase_order(
    po_id: int,
    session: ActiveSession = Depends(require_permission("orders:write")),
    db: Session = Depends(get_db),
) -> PurchaseOrderActionResponse:
    """Cancel an unreceived purchase order."""
    return procurement_service.cancel_purchase_order(
        db,
        active_hospital=session.active_hospital,
        po_id=po_id,
        actor_email=session.user.email,
        actor_role=session.user.role,
    )


@router.post("/orders/{po_id}/receive", response_model=PurchaseOrderActionResponse)
def receive_purchase_order(
    po_id: int,
    payload: ReceivePurchaseOrderRequest,
    session: ActiveSession = Depends(require_permission("orders:write")),
    db: Session = Depends(get_db),
) -> PurchaseOrderActionResponse:
    """Confirm delivery receipt and atomically credit hospital FEFO inventory."""
    return procurement_service.receive_purchase_order(
        db,
        active_hospital=session.active_hospital,
        po_id=po_id,
        actor_email=session.user.email,
        actor_role=session.user.role,
        payload=payload,
    )


@router.get("/export.csv")
def export_procurement_csv(
    export_type: str = Query(default="recommendations", pattern="^(recommendations|orders)$"),
    horizon_days: int = Query(default=30, ge=7, le=90),
    department_id: int | None = Query(default=None),
    session: ActiveSession = Depends(require_permission("orders:read")),
    db: Session = Depends(get_db),
) -> Response:
    """Download procurement recommendations or purchase order history as CSV."""
    scoped_dept_id = resolve_department_scope(session, department_id, db)
    csv_text = procurement_service.export_procurement_csv(
        db,
        active_hospital=session.active_hospital,
        export_type=export_type,
        horizon_days=horizon_days,
        department_id=scoped_dept_id,
    )
    filename = f"vitalmesh_{session.active_hospital.code.lower()}_procurement_{export_type}.csv"
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
