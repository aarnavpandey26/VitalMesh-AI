from datetime import datetime, timedelta, timezone
from enum import StrEnum
import secrets
from typing import Any

import jwt
from jwt import InvalidTokenError

from app.core.config import ALLOWED_JWT_ALGORITHMS, get_settings


class UserRole(StrEnum):
    NETWORK_ADMIN = "NETWORK_ADMIN"
    HOSPITAL_ADMIN = "HOSPITAL_ADMIN"
    PHARMACY_DIRECTOR = "PHARMACY_DIRECTOR"
    CLINICAL_VIEWER = "CLINICAL_VIEWER"


ROLE_PERMISSIONS: dict[UserRole, list[str]] = {
    UserRole.NETWORK_ADMIN: [
        "network:read",
        "hospital:read",
        "inventory:read",
        "inventory:write",
        "medicines:read",
        "suppliers:read",
        "orders:read",
        "orders:write",
        "transfers:read",
        "transfers:write",
        "audit:read",
    ],
    UserRole.HOSPITAL_ADMIN: [
        "hospital:read",
        "inventory:read",
        "inventory:write",
        "medicines:read",
        "suppliers:read",
        "orders:read",
        "orders:write",
        "transfers:read",
        "transfers:write",
        "audit:read",
    ],
    UserRole.PHARMACY_DIRECTOR: [
        "hospital:read",
        "inventory:read",
        "inventory:write",
        "medicines:read",
        "suppliers:read",
        "orders:read",
        "orders:write",
        "transfers:read",
        "transfers:write",
    ],
    UserRole.CLINICAL_VIEWER: [
        "hospital:read",
        "inventory:read",
        "medicines:read",
        "suppliers:read",
    ],
}


def get_permissions_for_role(role: str) -> list[str]:
    try:
        return list(ROLE_PERMISSIONS[UserRole(role)])
    except ValueError:
        return []


def create_access_token(
    subject: str,
    role: str,
    hospital_id: int,
    extra_claims: dict[str, Any] | None = None,
) -> tuple[str, datetime]:
    """Sign a short-lived JWT access token using the environment secret key."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=settings.access_token_expire_minutes)
    payload: dict[str, Any] = {
        "sub": subject,
        "role": role,
        "hospital_id": hospital_id,
        "iat": int(now.timestamp()),
        "nbf": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
        "iss": "vitalmesh-ai",
        "jti": secrets.token_urlsafe(12),
    }
    if extra_claims:
        payload.update(extra_claims)
    if settings.jwt_algorithm not in ALLOWED_JWT_ALGORITHMS:
        raise ValueError("Unsupported JWT signing algorithm configured.")
    token = jwt.encode(payload, settings.secret_key, algorithm=settings.jwt_algorithm)
    return token, expires_at


def decode_access_token(token: str) -> dict[str, Any]:
    """Validate and decode a signed JWT access token with strict claim & algorithm checks."""
    settings = get_settings()
    if settings.jwt_algorithm not in ALLOWED_JWT_ALGORITHMS:
        raise ValueError("Unsupported JWT verification algorithm configured.")
    try:
        header = jwt.get_unverified_header(token)
    except InvalidTokenError as exc:
        raise ValueError("Malformed session token") from exc

    if header.get("alg") != settings.jwt_algorithm:
        raise ValueError("Invalid token signing algorithm")

    try:
        return jwt.decode(
            token,
            settings.secret_key,
            algorithms=[settings.jwt_algorithm],
            issuer="vitalmesh-ai",
            options={"require": ["exp", "iat", "sub", "iss"]},
        )
    except InvalidTokenError as exc:
        raise ValueError("Invalid or expired session token") from exc
