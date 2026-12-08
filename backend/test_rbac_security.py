"""
Comprehensive Role-Based Access Control (RBAC), Hospital/Department Scoping,
IDOR Prevention, Demo Isolation, and Copilot Authorization Tests.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import jwt
from fastapi.testclient import TestClient

from app.api.deps import ActiveSession
from app.core.config import Settings, get_settings
from app.core.database import SessionLocal
from app.core.security import UserRole, create_access_token, get_permissions_for_role
from app.main import app
from app.models import Department, Hospital, UserAccount
from app.services.copilot_tools import (
    tool_get_department_inventory,
    tool_get_procurement_recommendations,
    tool_get_transfer_status,
)
from app.services.seed import seed_database


def _switch(client: TestClient, user_id: int, target_hospital_id: int | None = None):
    payload: dict = {"user_id": user_id}
    if target_hospital_id is not None:
        payload["target_hospital_id"] = target_hospital_id
    return client.post("/api/v1/auth/switch", json=payload)


def _auth_headers(token: str, hospital_scope: int | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    if hospital_scope is not None:
        headers["X-Hospital-Scope"] = str(hospital_scope)
    return headers


def run_rbac_security_suite() -> None:
    with TestClient(app) as client:
        db = SessionLocal()
        try:
            seed_database(db, force=True)
        finally:
            db.close()

        accounts = client.get("/api/v1/auth/demo-accounts").json()
        assert len(accounts) == 9, f"Expected 9 active demo accounts, got {len(accounts)}"

        h1_admin = next(a for a in accounts if a["role"] == "HOSPITAL_ADMIN" and a["hospital"]["code"] == "HOSP-01")
        h1_pharm = next(a for a in accounts if a["role"] == "PHARMACY_DIRECTOR" and a["hospital"]["code"] == "HOSP-01")
        h1_viewer = next(a for a in accounts if a["role"] == "CLINICAL_VIEWER" and a["hospital"]["code"] == "HOSP-01")
        h2_admin = next(a for a in accounts if a["role"] == "HOSPITAL_ADMIN" and a["hospital"]["code"] == "HOSP-02")
        h6_ed_viewer = next(a for a in accounts if a["email"] == "j.brennan@yakima.vitalmesh.org")
        net_admin = next(a for a in accounts if a["role"] == "NETWORK_ADMIN")

        h1_id = h1_admin["hospital"]["id"]
        h2_id = h2_admin["hospital"]["id"]
        h6_id = h6_ed_viewer["hospital"]["id"]

        # 1. Assigned hospital filtering & unauthorized hospital selection
        s_h1 = _switch(client, h1_admin["id"]).json()
        assert len(s_h1["assigned_hospitals"]) == 1
        assert s_h1["can_switch_hospitals"] is False
        assert s_h1["is_demo_session"] is True

        # Single-hospital user cannot switch to HOSP-02
        bad_switch = _switch(client, h1_admin["id"], target_hospital_id=h2_id)
        assert bad_switch.status_code == 403, bad_switch.text

        # Single-hospital user cannot spoof X-Hospital-Scope
        bad_scope = client.get(
            "/api/v1/inventory/summary",
            headers=_auth_headers(s_h1["access_token"], hospital_scope=h2_id),
        )
        assert bad_scope.status_code == 403, bad_scope.text

        # GET /hospitals (non-directory) returns ONLY assigned hospitals
        my_hosps = client.get("/api/v1/hospitals", headers=_auth_headers(s_h1["access_token"]))
        assert my_hosps.status_code == 200
        assert [h["id"] for h in my_hosps.json()] == [h1_id]

        # NETWORK_ADMIN sees all 6 assigned hospitals and can switch
        s_net = _switch(client, net_admin["id"], target_hospital_id=h2_id).json()
        assert len(s_net["assigned_hospitals"]) == 6
        assert s_net["can_switch_hospitals"] is True
        assert s_net["active_hospital"]["id"] == h2_id

        # 2. Direct API IDOR access using another hospital's ID or department ID
        idor_depts = client.get(
            f"/api/v1/hospitals/{h2_id}/departments",
            headers=_auth_headers(s_h1["access_token"]),
        )
        assert idor_depts.status_code == 403, idor_depts.text

        db = SessionLocal()
        try:
            h2_dept = db.query(Department).filter(Department.hospital_id == h2_id).first()
            h6_ed = db.query(Department).filter(Department.hospital_id == h6_id, Department.code == "ED").first()
            h6_icu = db.query(Department).filter(Department.hospital_id == h6_id, Department.code == "ICU").first()
            assert h2_dept and h6_ed and h6_icu
            h2_dept_id, h6_ed_id, h6_icu_id = h2_dept.id, h6_ed.id, h6_icu.id
        finally:
            db.close()

        idor_batches = client.get(
            f"/api/v1/inventory/batches?department_id={h2_dept_id}",
            headers=_auth_headers(s_h1["access_token"]),
        )
        assert idor_batches.status_code == 403, idor_batches.text

        # 3. Department-level restrictions (HOSP-06 ED-scoped CLINICAL_VIEWER)
        s_ed = _switch(client, h6_ed_viewer["id"]).json()
        assert s_ed["assigned_department"]["code"] == "ED"
        ed_headers = _auth_headers(s_ed["access_token"])

        # Allowed: own ED department
        ok_ed = client.get(f"/api/v1/hospitals/current/departments/{h6_ed_id}", headers=ed_headers)
        assert ok_ed.status_code == 200, ok_ed.text

        # Blocked: HOSP-06 ICU department across endpoints & exports
        for blocked_url in (
            f"/api/v1/hospitals/current/departments/{h6_icu_id}",
            f"/api/v1/inventory/batches?department_id={h6_icu_id}",
            f"/api/v1/inventory/summary?department_id={h6_icu_id}",
            f"/api/v1/inventory/export-csv?department_id={h6_icu_id}",
            f"/api/v1/intelligence/forecasts?department_id={h6_icu_id}",
        ):
            r = client.get(blocked_url, headers=ed_headers)
            assert r.status_code == 403, f"Expected 403 for {blocked_url}, got {r.status_code}"

        # Availability matrix filtered to ED only
        matrix = client.get("/api/v1/hospitals/current/availability-matrix", headers=ed_headers).json()
        assert [d["id"] for d in matrix["departments"]] == [h6_ed_id]

        # 4. Unassigned user access-denied state (0 hospital assignments)
        db = SessionLocal()
        try:
            orphan = UserAccount(
                email="orphan.user@vitalmesh.org",
                full_name="Unassigned Clinician",
                title="Staff",
                role=UserRole.CLINICAL_VIEWER.value,
                hospital_id=None,
                is_active=True,
            )
            db.add(orphan)
            db.commit()
            db.refresh(orphan)
            orphan_id = orphan.id
        finally:
            db.close()

        orphan_switch = _switch(client, orphan_id)
        assert orphan_switch.status_code == 403, orphan_switch.text
        orphan_token, _ = create_access_token(
            subject=str(orphan_id),
            role=UserRole.CLINICAL_VIEWER.value,
            hospital_id=h1_id,
        )
        orphan_me = client.get("/api/v1/auth/me", headers=_auth_headers(orphan_token))
        assert orphan_me.status_code == 403, orphan_me.text

        # 5. Privilege escalation attempts
        s_viewer = _switch(client, h1_viewer["id"]).json()
        viewer_headers = _auth_headers(s_viewer["access_token"])

        # Tampered JWT claiming NETWORK_ADMIN for CLINICAL_VIEWER user
        tampered_token, _ = create_access_token(
            subject=str(h1_viewer["id"]),
            role=UserRole.NETWORK_ADMIN.value,
            hospital_id=h1_id,
        )
        tampered_resp = client.get("/api/v1/auth/me", headers=_auth_headers(tampered_token))
        assert tampered_resp.status_code == 401, tampered_resp.text

        # CLINICAL_VIEWER blocked from procurement, transfers, audit/demo-reset, and writes
        for blocked_get in (
            "/api/v1/procurement/plan",
            "/api/v1/procurement/export.csv",
            "/api/v1/transfers",
            "/api/v1/audit-logs",
        ):
            r = client.get(blocked_get, headers=viewer_headers)
            assert r.status_code == 403, f"Expected 403 for {blocked_get}, got {r.status_code}"

        reset_denied = client.post("/api/v1/auth/demo-reset", headers=viewer_headers)
        assert reset_denied.status_code == 403, reset_denied.text

        # 6. Chatbot tool authorization (RBAC + department scope)
        db = SessionLocal()
        try:
            ed_user = db.get(UserAccount, h6_ed_viewer["id"])
            h6_hosp = db.get(Hospital, h6_id)
            ed_session = ActiveSession(
                user=ed_user,
                active_hospital=h6_hosp,
                assigned_hospitals=[h6_hosp],
                assigned_department=db.get(Department, h6_ed_id),
                permissions=get_permissions_for_role(ed_user.role),
                is_demo_session=True,
            )
            assert tool_get_procurement_recommendations(db, ed_session)["authorized"] is False
            assert tool_get_transfer_status(db, ed_session)["authorized"] is False
            assert tool_get_department_inventory(db, ed_session, department="ICU")["authorized"] is False
            ok_tool = tool_get_department_inventory(db, ed_session, department="ED")
            assert ok_tool.get("found") is True
            assert ok_tool["department_id"] == h6_ed_id
        finally:
            db.close()

        # 7. Demo mode isolation (production environment blocks demo endpoints & demo tokens)
        settings = get_settings()
        orig_env = settings.environment
        try:
            settings.environment = "production"
            assert client.get("/api/v1/auth/demo-accounts").status_code == 403
            assert _switch(client, h1_admin["id"]).status_code == 403
            assert client.get("/api/v1/inventory/summary", headers=_auth_headers(s_h1["access_token"])).status_code == 403
        finally:
            settings.environment = orig_env

        # 8. Legitimate inter-hospital network surplus discovery & authorized transfer approval
        s_pharm = _switch(client, h1_pharm["id"]).json()
        pharm_headers = _auth_headers(s_pharm["access_token"])
        net_list = client.get("/api/v1/network/hospitals", headers=pharm_headers)
        assert net_list.status_code == 200
        exchange = client.get("/api/v1/network/exchange", headers=pharm_headers)
        assert exchange.status_code == 200

        # Ensure HOSP-01 cannot approve an inbound transfer from HOSP-02 (donor must approve)
        transfers_h1 = client.get("/api/v1/transfers", headers=pharm_headers).json()
        pending_inbound = next(
            (t for t in transfers_h1 if t["destination_hospital_id"] == h1_id and t["status"] == "REQUESTED"),
            None,
        )
        if pending_inbound:
            bad_approve = client.post(
                f"/api/v1/transfers/{pending_inbound['id']}/approve",
                json={"approved_quantity": pending_inbound["quantity_requested"], "notes": "Self-approve test"},
                headers=pharm_headers,
            )
            assert bad_approve.status_code in (400, 403), bad_approve.text

        # 9. Authentication, JWT & Production Configuration Security
        # Missing auth header -> 401 + WWW-Authenticate: Bearer
        unauth = client.get("/api/v1/auth/me")
        assert unauth.status_code == 401
        assert unauth.headers.get("www-authenticate") == "Bearer"

        # Invalid signature -> 401
        bad_sig = jwt.encode(
            {
                "sub": str(h1_admin["id"]),
                "role": h1_admin["role"],
                "hospital_id": h1_id,
                "iat": int(datetime.now(timezone.utc).timestamp()),
                "exp": int((datetime.now(timezone.utc) + timedelta(minutes=10)).timestamp()),
                "iss": "vitalmesh-ai",
            },
            "wrong-signing-secret-key-for-test-12345",
            algorithm="HS256",
        )
        assert client.get("/api/v1/auth/me", headers=_auth_headers(bad_sig)).status_code == 401

        # Expired token -> 401
        expired_tok = jwt.encode(
            {
                "sub": str(h1_admin["id"]),
                "role": h1_admin["role"],
                "hospital_id": h1_id,
                "iat": int((datetime.now(timezone.utc) - timedelta(hours=2)).timestamp()),
                "exp": int((datetime.now(timezone.utc) - timedelta(minutes=5)).timestamp()),
                "iss": "vitalmesh-ai",
            },
            settings.secret_key,
            algorithm=settings.jwt_algorithm,
        )
        assert client.get("/api/v1/auth/me", headers=_auth_headers(expired_tok)).status_code == 401

        # Algorithm confusion (HS384 when configured for HS256, and unsigned 'none') -> 401
        wrong_alg = jwt.encode(
            {
                "sub": str(h1_admin["id"]),
                "role": h1_admin["role"],
                "hospital_id": h1_id,
                "iat": int(datetime.now(timezone.utc).timestamp()),
                "exp": int((datetime.now(timezone.utc) + timedelta(minutes=10)).timestamp()),
                "iss": "vitalmesh-ai",
            },
            settings.secret_key,
            algorithm="HS384",
        )
        assert client.get("/api/v1/auth/me", headers=_auth_headers(wrong_alg)).status_code == 401
        none_alg = jwt.encode(
            {"sub": str(h1_admin["id"]), "role": h1_admin["role"], "hospital_id": h1_id, "iss": "vitalmesh-ai"},
            "",
            algorithm="none",
        )
        assert client.get("/api/v1/auth/me", headers=_auth_headers(none_alg)).status_code == 401

        # Malformed claims (non-int sub, non-int hospital_id, missing exp, missing role) -> 401 (never 500)
        for bad_claims in (
            {"sub": "not-an-int", "role": h1_admin["role"], "hospital_id": h1_id, "iat": 1, "exp": 9999999999, "iss": "vitalmesh-ai"},
            {"sub": str(h1_admin["id"]), "role": h1_admin["role"], "hospital_id": "bad", "iat": 1, "exp": 9999999999, "iss": "vitalmesh-ai"},
            {"sub": str(h1_admin["id"]), "role": h1_admin["role"], "hospital_id": h1_id, "iat": 1, "iss": "vitalmesh-ai"},
            {"sub": str(h1_admin["id"]), "hospital_id": h1_id, "iat": 1, "exp": 9999999999, "iss": "vitalmesh-ai"},
        ):
            malformed = jwt.encode(bad_claims, settings.secret_key, algorithm=settings.jwt_algorithm)
            assert client.get("/api/v1/auth/me", headers=_auth_headers(malformed)).status_code == 401, bad_claims

        # Production config validation must fail safely on weak/placeholder secrets, wildcard CORS, or bad alg
        for bad_kwargs in (
            {"environment": "production", "secret_key": "too-short-secret-16"},
            {"environment": "production", "secret_key": "replace-with-a-strong-64-char-random-secret-key"},
            {"environment": "production", "secret_key": "A" * 40},
            {"environment": "production", "secret_key": "X9$mK2!pQ7@vL4#nR8&wZ5*tB3^yC6_d", "cors_origins": "*"},
            {"environment": "development", "secret_key": "X9$mK2!pQ7@vL4#nR8&wZ5*tB3^yC6_d", "jwt_algorithm": "none"},
        ):
            try:
                Settings(**bad_kwargs)
                raise AssertionError(f"Expected Settings validation failure for {bad_kwargs}")
            except ValueError:
                pass

        # 10. Dashboard, Global Search, and Batch Mutation Department/Role Enforcement
        # HOSP-06 ED-scoped CLINICAL_VIEWER: overview shows only ED department & no PO/Transfer items
        ov_ed = client.get("/api/v1/dashboard/overview", headers=ed_headers)
        assert ov_ed.status_code == 200, ov_ed.text
        ov_json = ov_ed.json()
        assert [d["department_code"] for d in ov_json["department_health"]] == ["ED"]

        # Global search for ICU must not return ICU department or ICU batches to ED-scoped user
        search_icu = client.get("/api/v1/search?q=ICU", headers=ed_headers)
        assert search_icu.status_code == 200
        icu_leaks = [
            r for r in search_icu.json()["results"]
            if r["type"] == "Department" or (r["type"] == "Inventory Batch" and r["subtitle"].startswith("ICU"))
        ]
        assert len(icu_leaks) == 0, icu_leaks

        # CLINICAL_VIEWER cannot mutate inventory or dispense FEFO
        assert client.post(
            "/api/v1/inventory/dispense-fefo",
            json={"department_id": h6_ed_id, "medicine_id": 1, "units": 1},
            headers=ed_headers,
        ).status_code == 403

        # Department-scoped writer cannot create a batch in another department (ICU)
        db = SessionLocal()
        try:
            dept_writer = UserAccount(
                email="ed.pharm@stjude.vitalmesh.org",
                full_name="ED Pharmacist",
                title="Unit Pharmacist",
                role=UserRole.PHARMACY_DIRECTOR.value,
                hospital_id=h1_id,
                assigned_department_id=db.query(Department).filter(Department.hospital_id == h1_id, Department.code == "ED").first().id,
                is_active=True,
            )
            db.add(dept_writer)
            db.flush()
            from app.models import UserHospitalAssignment
            db.add(UserHospitalAssignment(user_id=dept_writer.id, hospital_id=h1_id))
            db.commit()
            dept_writer_id = dept_writer.id
            h1_icu_id = db.query(Department).filter(Department.hospital_id == h1_id, Department.code == "ICU").first().id
        finally:
            db.close()

        s_dw = _switch(client, dept_writer_id).json()
        dw_headers = _auth_headers(s_dw["access_token"])
        cross_dept_dispense = client.post(
            "/api/v1/inventory/dispense-fefo",
            json={"department_id": h1_icu_id, "medicine_id": 1, "units": 1},
            headers=dw_headers,
        )
        assert cross_dept_dispense.status_code == 403, cross_dept_dispense.text

        db = SessionLocal()
        try:
            seed_database(db, force=True)
        finally:
            db.close()

    print("ALL RBAC & SECURITY TESTS PASSED!")


if __name__ == "__main__":
    run_rbac_security_suite()
