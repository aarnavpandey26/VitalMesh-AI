from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session, joinedload

from app.api.deps import (
    ActiveSession,
    get_current_session,
    get_user_assigned_hospitals,
    record_audit_event,
    require_permission,
)
from app.core.config import get_settings
from app.core.database import get_db
from app.core.rate_limit import rate_limit
from app.core.security import create_access_token, get_permissions_for_role
from app.models import Hospital, UserAccount, UserHospitalAssignment
from app.schemas.auth import (
    DemoAccountRead,
    DepartmentBrief,
    HospitalBrief,
    SessionResponse,
    SwitchAccountRequest,
)
from app.services.seed import seed_database

router = APIRouter(prefix="/auth", tags=["Authentication & Demo Switcher"])


def _ensure_demo_mode_enabled() -> None:
    if not get_settings().is_demo_mode_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo account switching and demo reset are disabled outside demo mode.",
        )


def _to_demo_account(user: UserAccount) -> DemoAccountRead:
    assigned = get_user_assigned_hospitals(user)
    primary_hospital = user.hospital or (assigned[0] if assigned else None)
    return DemoAccountRead(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        title=user.title,
        role=user.role,
        hospital=HospitalBrief.model_validate(primary_hospital) if primary_hospital else None,
        assigned_hospitals=[HospitalBrief.model_validate(h) for h in assigned],
        assigned_department=(
            DepartmentBrief.model_validate(user.assigned_department)
            if user.assigned_department is not None
            else None
        ),
        permissions=get_permissions_for_role(user.role),
    )


@router.get(
    "/demo-accounts",
    response_model=list[DemoAccountRead],
    dependencies=[Depends(rate_limit("auth_demo", lambda s: s.rate_limit_auth_per_minute))],
)
def list_demo_accounts(db: Session = Depends(get_db)) -> list[DemoAccountRead]:
    """List available demo hospital accounts for the account switcher."""
    _ensure_demo_mode_enabled()
    users = (
        db.query(UserAccount)
        .options(
            joinedload(UserAccount.hospital),
            joinedload(UserAccount.assigned_department),
            joinedload(UserAccount.hospital_assignments).joinedload(UserHospitalAssignment.hospital),
        )
        .filter(UserAccount.is_active.is_(True))
        .order_by(UserAccount.hospital_id.asc(), UserAccount.id.asc())
        .all()
    )
    return [_to_demo_account(u) for u in users if len(get_user_assigned_hospitals(u)) > 0]


@router.post(
    "/switch",
    response_model=SessionResponse,
    dependencies=[Depends(rate_limit("auth_switch", lambda s: s.rate_limit_auth_per_minute))],
)
def switch_demo_account(
    payload: SwitchAccountRequest,
    db: Session = Depends(get_db),
) -> SessionResponse:
    """Issue a signed JWT for the chosen demo hospital account and log the session switch."""
    _ensure_demo_mode_enabled()
    user = (
        db.query(UserAccount)
        .options(
            joinedload(UserAccount.hospital),
            joinedload(UserAccount.assigned_department),
            joinedload(UserAccount.hospital_assignments).joinedload(UserHospitalAssignment.hospital),
        )
        .filter(UserAccount.id == payload.user_id, UserAccount.is_active.is_(True))
        .first()
    )
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Demo account not found")

    assigned_hospitals = get_user_assigned_hospitals(user)
    if not assigned_hospitals:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: no hospital is assigned to this account.",
        )

    assigned_by_id = {h.id: h for h in assigned_hospitals}
    if payload.target_hospital_id is not None:
        if payload.target_hospital_id not in assigned_by_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Hospital-scoped access violation: target hospital is not assigned to this account.",
            )
        target_hospital = assigned_by_id[payload.target_hospital_id]
    elif user.hospital_id in assigned_by_id:
        target_hospital = assigned_by_id[user.hospital_id]
    else:
        target_hospital = assigned_hospitals[0]

    token, expires_at = create_access_token(
        subject=str(user.id),
        role=user.role,
        hospital_id=target_hospital.id,
        extra_claims={
            "email": user.email,
            "hospital_code": target_hospital.code,
            "is_demo": True,
        },
    )

    record_audit_event(
        db,
        hospital_id=target_hospital.id,
        actor_email=user.email,
        actor_role=user.role,
        action="DEMO_ACCOUNT_SWITCH",
        resource_type="session",
        resource_id=target_hospital.code,
        details=f"Authenticated demo session as {user.full_name} ({user.role}) scoped to {target_hospital.name}.",
    )

    return SessionResponse(
        access_token=token,
        expires_at=expires_at,
        user=_to_demo_account(user),
        active_hospital=HospitalBrief.model_validate(target_hospital),
        assigned_hospitals=[HospitalBrief.model_validate(h) for h in assigned_hospitals],
        assigned_department=(
            DepartmentBrief.model_validate(user.assigned_department)
            if user.assigned_department is not None
            else None
        ),
        can_switch_hospitals=len(assigned_hospitals) > 1,
        is_demo_session=True,
    )


@router.get("/me", response_model=SessionResponse)
def get_me(session: ActiveSession = Depends(get_current_session)) -> SessionResponse:
    """Return the active authenticated account, role permissions, and scoped hospital."""
    token, expires_at = create_access_token(
        subject=str(session.user.id),
        role=session.user.role,
        hospital_id=session.active_hospital.id,
        extra_claims={
            "email": session.user.email,
            "hospital_code": session.active_hospital.code,
            "is_demo": session.is_demo_session,
        },
    )
    return SessionResponse(
        access_token=token,
        expires_at=expires_at,
        user=_to_demo_account(session.user),
        active_hospital=HospitalBrief.model_validate(session.active_hospital),
        assigned_hospitals=[HospitalBrief.model_validate(h) for h in session.assigned_hospitals],
        assigned_department=(
            DepartmentBrief.model_validate(session.assigned_department)
            if session.assigned_department is not None
            else None
        ),
        can_switch_hospitals=len(session.assigned_hospitals) > 1,
        is_demo_session=session.is_demo_session,
    )


@router.post(
    "/demo-reset",
    dependencies=[Depends(rate_limit("demo_reset", lambda s: s.rate_limit_destructive_per_minute))],
)
def reset_simulated_demo_data(
    session: ActiveSession = Depends(require_permission("audit:read")),
    db: Session = Depends(get_db),
) -> dict:
    """
    Authorized Demo Reset (HOSPITAL_ADMIN or NETWORK_ADMIN only, demo mode only).
    Restores ONLY the deterministic simulated demo dataset for repeatable hackathon presentations.
    """
    _ensure_demo_mode_enabled()
    actor_email = session.user.email
    actor_role = session.user.role
    active_hosp_code = session.active_hospital.code

    counts = seed_database(db, force=True)
    h_after = db.query(Hospital).filter(Hospital.code == active_hosp_code).first()
    record_audit_event(
        db,
        hospital_id=h_after.id if h_after else None,
        actor_email=actor_email,
        actor_role=actor_role,
        action="DEMO_DATA_RESET",
        resource_type="database",
        resource_id="SIMULATED_DEMO_SEED",
        details=f"Authorized admin {actor_email} ({actor_role}) reset simulated demo dataset to deterministic baseline.",
    )
    return {
        "status": "reset_complete",
        "message": "Simulated demo dataset restored to deterministic baseline.",
        "counts": counts,
    }
