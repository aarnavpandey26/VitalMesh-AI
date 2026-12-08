from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import ActiveSession, require_permission
from app.core.database import get_db
from app.schemas.inter_hospital import (
    ExternalApproveRequest,
    ExternalCompleteRequest,
    ExternalDispatchRequest,
    ExternalReceiveRequest,
    ExternalRejectRequest,
    ExternalSplitTransferCreateRequest,
    ExternalTransferActionResponse,
    ExternalTransferCreateRequest,
    ExternalTransferRead,
    HospitalNetworkDirectoryResponse,
    SmartMedicineExchangeResponse,
)
from app.services import inter_hospital_service

router = APIRouter(tags=["Inter-Hospital Exchange & Network"])


@router.get("/network/hospitals", response_model=HospitalNetworkDirectoryResponse)
def get_hospital_network(
    medicine: str | None = Query(default=None),
    max_distance_km: float | None = Query(default=None, ge=1.0),
    only_available: bool = Query(default=False),
    cold_chain_only: bool = Query(default=False),
    session: ActiveSession = Depends(require_permission("hospital:read")),
    db: Session = Depends(get_db),
) -> HospitalNetworkDirectoryResponse:
    """
    List registered hospitals with locations, reliability, freshness, transport time & cost,
    and ONLY shareable transferable surplus (no private internal shortages exposed).
    """
    return inter_hospital_service.get_hospital_network_directory(
        db,
        active_hospital=session.active_hospital,
        medicine_query=medicine,
        max_distance_km=max_distance_km,
        only_available=only_available,
        cold_chain_only=cold_chain_only,
    )


@router.get("/network/exchange", response_model=SmartMedicineExchangeResponse)
def get_medicine_exchange(
    only_unresolved: bool = Query(default=False),
    session: ActiveSession = Depends(require_permission("inventory:read")),
    db: Session = Depends(get_db),
) -> SmartMedicineExchangeResponse:
    """
    Match external hospital donors for unresolved shortages after prioritizing feasible
    intra-hospital redistribution first, with selection and rejection explanations.
    """
    return inter_hospital_service.get_smart_medicine_exchange(
        db,
        active_hospital=session.active_hospital,
        only_unresolved=only_unresolved,
    )


@router.get("/transfers", response_model=list[ExternalTransferRead])
def list_external_transfers(
    direction: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    session: ActiveSession = Depends(require_permission("transfers:read")),
    db: Session = Depends(get_db),
) -> list[ExternalTransferRead]:
    """List incoming and outgoing inter-hospital transfer requests for the active hospital."""
    return inter_hospital_service.list_external_transfers(
        db,
        active_hospital=session.active_hospital,
        direction=direction,
        status_filter=status_filter,
    )


@router.post("/transfers", response_model=ExternalTransferRead, status_code=201)
def create_external_transfer(
    payload: ExternalTransferCreateRequest,
    session: ActiveSession = Depends(require_permission("transfers:write")),
    db: Session = Depends(get_db),
) -> ExternalTransferRead:
    """Propose a single inter-hospital medicine transfer request (requires donor human approval)."""
    return inter_hospital_service.create_external_transfer(
        db,
        active_hospital=session.active_hospital,
        actor_email=session.user.email,
        actor_role=session.user.role,
        payload=payload,
    )


@router.post("/transfers/split", response_model=list[ExternalTransferRead], status_code=201)
def create_split_external_transfers(
    payload: ExternalSplitTransferCreateRequest,
    session: ActiveSession = Depends(require_permission("transfers:write")),
    db: Session = Depends(get_db),
) -> list[ExternalTransferRead]:
    """Atomically propose multi-hospital split-fulfilment transfer requests."""
    return inter_hospital_service.create_split_external_transfers(
        db,
        active_hospital=session.active_hospital,
        actor_email=session.user.email,
        actor_role=session.user.role,
        payload=payload,
    )


@router.post("/transfers/{transfer_id}/approve", response_model=ExternalTransferActionResponse)
def approve_external_transfer(
    transfer_id: int,
    payload: ExternalApproveRequest,
    session: ActiveSession = Depends(require_permission("transfers:write")),
    db: Session = Depends(get_db),
) -> ExternalTransferActionResponse:
    """Donor hospital approves (full or partial) and atomically reserves batch stock."""
    return inter_hospital_service.approve_external_transfer(
        db,
        active_hospital=session.active_hospital,
        transfer_id=transfer_id,
        actor_email=session.user.email,
        actor_role=session.user.role,
        payload=payload,
    )


@router.post("/transfers/{transfer_id}/reject", response_model=ExternalTransferActionResponse)
def reject_external_transfer(
    transfer_id: int,
    payload: ExternalRejectRequest,
    session: ActiveSession = Depends(require_permission("transfers:write")),
    db: Session = Depends(get_db),
) -> ExternalTransferActionResponse:
    """Reject transfer, release any reservation, and compute automatic rematch plan."""
    return inter_hospital_service.reject_external_transfer(
        db,
        active_hospital=session.active_hospital,
        transfer_id=transfer_id,
        actor_email=session.user.email,
        actor_role=session.user.role,
        payload=payload,
    )


@router.post("/transfers/{transfer_id}/rematch", response_model=list[ExternalTransferRead], status_code=201)
def submit_rematch_for_rejected_transfer(
    transfer_id: int,
    session: ActiveSession = Depends(require_permission("transfers:write")),
    db: Session = Depends(get_db),
) -> list[ExternalTransferRead]:
    """Requesting hospital submits automatically rematched alternative donor proposal(s)."""
    return inter_hospital_service.submit_rematch_for_rejected_transfer(
        db,
        active_hospital=session.active_hospital,
        transfer_id=transfer_id,
        actor_email=session.user.email,
        actor_role=session.user.role,
    )


@router.post("/transfers/{transfer_id}/dispatch", response_model=ExternalTransferActionResponse)
def dispatch_external_transfer(
    transfer_id: int,
    payload: ExternalDispatchRequest,
    session: ActiveSession = Depends(require_permission("transfers:write")),
    db: Session = Depends(get_db),
) -> ExternalTransferActionResponse:
    """Donor hospital dispatches transfer, atomically deducting donor batch inventory."""
    return inter_hospital_service.dispatch_external_transfer(
        db,
        active_hospital=session.active_hospital,
        transfer_id=transfer_id,
        actor_email=session.user.email,
        actor_role=session.user.role,
        payload=payload,
    )


@router.post("/transfers/{transfer_id}/receive", response_model=ExternalTransferActionResponse)
def receive_external_transfer(
    transfer_id: int,
    payload: ExternalReceiveRequest,
    session: ActiveSession = Depends(require_permission("transfers:write")),
    db: Session = Depends(get_db),
) -> ExternalTransferActionResponse:
    """Recipient hospital confirms receipt, atomically crediting inventory & recalculating forecasts."""
    return inter_hospital_service.receive_external_transfer(
        db,
        active_hospital=session.active_hospital,
        transfer_id=transfer_id,
        actor_email=session.user.email,
        actor_role=session.user.role,
        payload=payload,
    )


@router.post("/transfers/{transfer_id}/complete", response_model=ExternalTransferActionResponse)
def complete_external_transfer(
    transfer_id: int,
    payload: ExternalCompleteRequest,
    session: ActiveSession = Depends(require_permission("transfers:write")),
    db: Session = Depends(get_db),
) -> ExternalTransferActionResponse:
    """Recipient hospital completes and reconciles a received inter-hospital transfer."""
    return inter_hospital_service.complete_external_transfer(
        db,
        active_hospital=session.active_hospital,
        transfer_id=transfer_id,
        actor_email=session.user.email,
        actor_role=session.user.role,
        payload=payload,
    )
