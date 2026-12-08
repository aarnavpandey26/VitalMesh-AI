from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import ActiveSession, require_permission
from app.core.database import get_db
from app.schemas.redistribution import (
    ApproveTransferRequest,
    CompleteTransferRequest,
    DispatchTransferRequest,
    InternalTransferActionResponse,
    InternalTransferCreateRequest,
    InternalTransferRead,
    InternalTransfersDashboardResponse,
    ReceiveTransferRequest,
    RejectTransferRequest,
    SplitInternalTransferCreateRequest,
)
from app.services import redistribution_service

router = APIRouter(prefix="/intra-hospital/transfers", tags=["Intra-Hospital Redistribution"])


@router.get("", response_model=InternalTransfersDashboardResponse)
def get_internal_transfers_dashboard(
    session: ActiveSession = Depends(require_permission("inventory:read")),
    db: Session = Depends(get_db),
) -> InternalTransfersDashboardResponse:
    """Return ranked intra-hospital redistribution recommendations and persisted workflow records."""
    return redistribution_service.get_internal_transfers_dashboard(db, session.active_hospital)


@router.post("", response_model=InternalTransferRead, status_code=201)
def create_internal_transfer(
    payload: InternalTransferCreateRequest,
    session: ActiveSession = Depends(require_permission("inventory:write")),
    db: Session = Depends(get_db),
) -> InternalTransferRead:
    """Create a single intra-hospital transfer request (status = REQUESTED)."""
    return redistribution_service.create_internal_transfer(
        db,
        hospital=session.active_hospital,
        actor_email=session.user.email,
        actor_role=session.user.role,
        payload=payload,
    )


@router.post("/split", response_model=list[InternalTransferRead], status_code=201)
def create_split_internal_transfers(
    payload: SplitInternalTransferCreateRequest,
    session: ActiveSession = Depends(require_permission("inventory:write")),
    db: Session = Depends(get_db),
) -> list[InternalTransferRead]:
    """Atomically create multi-department split-fulfilment transfer requests."""
    return redistribution_service.create_split_internal_transfers(
        db,
        hospital=session.active_hospital,
        actor_email=session.user.email,
        actor_role=session.user.role,
        payload=payload,
    )


@router.post("/{transfer_id}/approve", response_model=InternalTransferActionResponse)
def approve_internal_transfer(
    transfer_id: int,
    payload: ApproveTransferRequest,
    session: ActiveSession = Depends(require_permission("inventory:write")),
    db: Session = Depends(get_db),
) -> InternalTransferActionResponse:
    """Approve (full or partial fulfilment) and atomically reserve donor batch stock."""
    return redistribution_service.approve_internal_transfer(
        db,
        hospital=session.active_hospital,
        transfer_id=transfer_id,
        actor_email=session.user.email,
        actor_role=session.user.role,
        payload=payload,
    )


@router.post("/{transfer_id}/reject", response_model=InternalTransferActionResponse)
def reject_internal_transfer(
    transfer_id: int,
    payload: RejectTransferRequest,
    session: ActiveSession = Depends(require_permission("inventory:write")),
    db: Session = Depends(get_db),
) -> InternalTransferActionResponse:
    """Reject an internal transfer and release any held stock reservation."""
    return redistribution_service.reject_internal_transfer(
        db,
        hospital=session.active_hospital,
        transfer_id=transfer_id,
        actor_email=session.user.email,
        actor_role=session.user.role,
        payload=payload,
    )


@router.post("/{transfer_id}/dispatch", response_model=InternalTransferActionResponse)
def dispatch_internal_transfer(
    transfer_id: int,
    payload: DispatchTransferRequest,
    session: ActiveSession = Depends(require_permission("inventory:write")),
    db: Session = Depends(get_db),
) -> InternalTransferActionResponse:
    """Deduct donor batch inventory upon dispatch and recalculate shortage forecasts."""
    return redistribution_service.dispatch_internal_transfer(
        db,
        hospital=session.active_hospital,
        transfer_id=transfer_id,
        actor_email=session.user.email,
        actor_role=session.user.role,
        payload=payload,
    )


@router.post("/{transfer_id}/receive", response_model=InternalTransferActionResponse)
def receive_internal_transfer(
    transfer_id: int,
    payload: ReceiveTransferRequest,
    session: ActiveSession = Depends(require_permission("inventory:write")),
    db: Session = Depends(get_db),
) -> InternalTransferActionResponse:
    """Credit recipient department inventory upon confirmed receipt and recalculate forecasts."""
    return redistribution_service.receive_internal_transfer(
        db,
        hospital=session.active_hospital,
        transfer_id=transfer_id,
        actor_email=session.user.email,
        actor_role=session.user.role,
        payload=payload,
    )


@router.post("/{transfer_id}/complete", response_model=InternalTransferActionResponse)
def complete_internal_transfer(
    transfer_id: int,
    payload: CompleteTransferRequest,
    session: ActiveSession = Depends(require_permission("inventory:write")),
    db: Session = Depends(get_db),
) -> InternalTransferActionResponse:
    """Mark a received internal transfer as COMPLETED with final forecast snapshot."""
    return redistribution_service.complete_internal_transfer(
        db,
        hospital=session.active_hospital,
        transfer_id=transfer_id,
        actor_email=session.user.email,
        actor_role=session.user.role,
        payload=payload,
    )
