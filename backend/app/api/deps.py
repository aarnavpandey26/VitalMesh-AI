from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import UserRole, decode_access_token, get_permissions_for_role
from app.models import AuditLog, Department, Hospital, UserAccount, UserHospitalAssignment

bearer_scheme = HTTPBearer(auto_error=False)


@dataclass
class ActiveSession:
    user: UserAccount
    active_hospital: Hospital
    assigned_hospitals: list[Hospital]
    assigned_department: Department | None
    permissions: list[str]
    is_demo_session: bool = False

    @property
    def is_network_admin(self) -> bool:
        return self.user.role == UserRole.NETWORK_ADMIN.value

    @property
    def assigned_hospital_ids(self) -> set[int]:
        return {h.id for h in self.assigned_hospitals}


def get_user_assigned_hospitals(user: UserAccount) -> list[Hospital]:
    """Return sorted list of hospitals explicitly assigned to this user on the server."""
    hospitals = [
        assignment.hospital
        for assignment in user.hospital_assignments
        if assignment.hospital is not None
    ]
    hospitals.sort(key=lambda h: h.id)
    return hospitals


def resolve_department_scope(
    session: ActiveSession,
    requested_department_id: int | None,
    db: Session | None = None,
) -> int | None:
    """
    Enforce server-side department authorization.
    - Department-scoped users cannot request another department.
    - Hospital-wide users cannot query a department belonging to another hospital.
    """
    if session.assigned_department is not None:
        if requested_department_id is not None and requested_department_id != session.assigned_department.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"Department-scoped access violation: your account is restricted to "
                    f"{session.assigned_department.name} ({session.assigned_department.code})."
                ),
            )
        return session.assigned_department.id

    if requested_department_id is not None and db is not None:
        dept = db.get(Department, requested_department_id)
        if not dept or dept.hospital_id != session.active_hospital.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Department-scoped access violation: department does not belong to your active hospital.",
            )
    return requested_department_id


def record_audit_event(
    db: Session,
    *,
    hospital_id: int | None,
    actor_email: str,
    actor_role: str,
    action: str,
    resource_type: str,
    resource_id: str,
    details: str,
    status_label: str = "SUCCESS",
) -> None:
    db.add(
        AuditLog(
            hospital_id=hospital_id,
            actor_email=actor_email,
            actor_role=actor_role,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            status=status_label,
            details=details,
            created_at=datetime.now(timezone.utc),
        )
    )
    db.commit()


def get_current_session(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    x_hospital_scope: int | None = Header(default=None, alias="X-Hospital-Scope"),
    db: Session = Depends(get_db),
) -> ActiveSession:
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Select a demo hospital account to establish a signed session.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        payload = decode_access_token(credentials.credentials)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    user_id_raw = payload.get("sub")
    try:
        user_id = int(user_id_raw)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed session token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    user = (
        db.query(UserAccount)
        .options(
            joinedload(UserAccount.hospital),
            joinedload(UserAccount.assigned_department),
            joinedload(UserAccount.hospital_assignments).joinedload(UserHospitalAssignment.hospital),
        )
        .filter(UserAccount.id == user_id, UserAccount.is_active.is_(True))
        .first()
    )
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session user not found",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Never trust client-supplied or stale role claims; verify against server-side assignment
    token_role = payload.get("role")
    if not token_role or token_role != user.role:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session role mismatch with server-side assignment.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    is_demo_session = bool(payload.get("is_demo", False))
    if is_demo_session and not get_settings().is_demo_mode_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo sessions are disabled in this environment.",
        )

    assigned_hospitals = get_user_assigned_hospitals(user)
    if not assigned_hospitals:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: no hospital is assigned to your account.",
        )

    assigned_ids = {h.id for h in assigned_hospitals}
    token_hospital_raw = payload.get("hospital_id")
    if token_hospital_raw is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed session token: missing hospital scope claim.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        token_hospital_id = int(token_hospital_raw)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed session token: invalid hospital scope claim.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    requested_hospital_id = x_hospital_scope if x_hospital_scope is not None else token_hospital_id

    if requested_hospital_id not in assigned_ids:
        record_audit_event(
            db,
            hospital_id=assigned_hospitals[0].id,
            actor_email=user.email,
            actor_role=user.role,
            action="HOSPITAL_SCOPE_VIOLATION",
            resource_type="hospital",
            resource_id=str(requested_hospital_id),
            status_label="DENIED",
            details=(
                f"Blocked cross-hospital scope request for hospital_id={requested_hospital_id}; "
                f"user is assigned only to hospital_ids={sorted(assigned_ids)}."
            ),
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Hospital-scoped access violation: requested hospital is not assigned to your account.",
        )

    active_hospital = next(h for h in assigned_hospitals if h.id == requested_hospital_id)

    return ActiveSession(
        user=user,
        active_hospital=active_hospital,
        assigned_hospitals=assigned_hospitals,
        assigned_department=user.assigned_department,
        permissions=get_permissions_for_role(user.role),
        is_demo_session=is_demo_session,
    )


def require_permission(permission: str):
    """FastAPI dependency enforcing basic RBAC permission checks."""

    def _checker(
        session: ActiveSession = Depends(get_current_session),
        db: Session = Depends(get_db),
    ) -> ActiveSession:
        if permission not in session.permissions:
            record_audit_event(
                db,
                hospital_id=session.active_hospital.id,
                actor_email=session.user.email,
                actor_role=session.user.role,
                action="RBAC_PERMISSION_DENIED",
                resource_type=permission.split(":")[0],
                resource_id=permission,
                status_label="DENIED",
                details=f"Role '{session.user.role}' lacks required permission '{permission}'.",
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"Access restricted: role '{session.user.role}' does not have "
                    f"'{permission}' authorization."
                ),
            )
        return session

    return _checker
