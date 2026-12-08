"""Verification script for VitalMesh AI FastAPI foundation, intelligence endpoints & RBAC."""

from fastapi.testclient import TestClient

from app.main import app


def run_checks() -> None:
    with TestClient(app) as client:
        # 1. Health check
        health = client.get("/health")
        assert health.status_code == 200, health.text
        hdata = health.json()
        assert hdata["database"]["hospitals"] == 6, hdata
        assert hdata["database"]["departments"] == 36, hdata
        assert hdata["database"]["medicines"] == 30, hdata
        assert hdata["database"]["daily_consumption_records"] >= 43200, hdata

        # 2. Demo accounts
        accounts = client.get("/api/v1/auth/demo-accounts")
        assert accounts.status_code == 200, accounts.text
        acct_list = accounts.json()
        assert len(acct_list) == 9, len(acct_list)

        admin_h1 = next(a for a in acct_list if a["role"] == "HOSPITAL_ADMIN" and a["hospital"]["code"] == "HOSP-01")
        pharm_h1 = next(a for a in acct_list if a["role"] == "PHARMACY_DIRECTOR" and a["hospital"]["code"] == "HOSP-01")
        viewer_h1 = next(a for a in acct_list if a["role"] == "CLINICAL_VIEWER" and a["hospital"]["code"] == "HOSP-01")
        net_admin = next(a for a in acct_list if a["role"] == "NETWORK_ADMIN")
        hosp2_id = next(a["hospital"]["id"] for a in acct_list if a["hospital"]["code"] == "HOSP-02")

        # 3. Unauthenticated blocked
        assert client.get("/api/v1/dashboard/overview").status_code == 401

        # 4. Hospital Admin scoped access across ALL new endpoints
        s_admin = client.post("/api/v1/auth/switch", json={"user_id": admin_h1["id"]}).json()
        h_admin = {"Authorization": f"Bearer {s_admin['access_token']}"}

        ov = client.get("/api/v1/dashboard/overview", headers=h_admin)
        assert ov.status_code == 200, ov.text
        ov_json = ov.json()
        assert ov_json["hospital"]["code"] == "HOSP-01"
        assert len(ov_json["inventory_health"]) == 5
        assert len(ov_json["department_health"]) == 6
        assert 1 <= len(ov_json["top_priority_actions"]) <= 5

        fc = client.get("/api/v1/intelligence/forecasts", headers=h_admin)
        assert fc.status_code == 200 and fc.json()["total_medicines_evaluated"] == 30

        er = client.get("/api/v1/intelligence/expiry-rescue", headers=h_admin)
        assert er.status_code == 200 and er.json()["batches_at_risk"] > 0

        it = client.get("/api/v1/intra-hospital/transfers", headers=h_admin)
        assert it.status_code == 200

        net = client.get("/api/v1/network/hospitals", headers=h_admin)
        assert net.status_code == 200 and len(net.json()["nodes"]) == 6

        ex = client.get("/api/v1/network/exchange", headers=h_admin)
        assert ex.status_code == 200

        an = client.get("/api/v1/analytics/impact", headers=h_admin)
        assert an.status_code == 200 and len(an.json()["consumption_trend_90d"]) == 90

        srch = client.get("/api/v1/search?q=Propofol", headers=h_admin)
        assert srch.status_code == 200 and srch.json()["total"] > 0

        notif = client.get("/api/v1/notifications", headers=h_admin)
        assert notif.status_code == 200 and notif.json()["unread_count"] > 0

        # 5. Hospital-scoped isolation
        cross_scope = client.get(
            "/api/v1/inventory/batches",
            headers={**h_admin, "X-Hospital-Scope": str(hosp2_id)},
        )
        assert cross_scope.status_code == 403, cross_scope.text

        # 6. RBAC checks
        s_viewer = client.post("/api/v1/auth/switch", json={"user_id": viewer_h1["id"]}).json()
        h_viewer = {"Authorization": f"Bearer {s_viewer['access_token']}"}
        assert client.get("/api/v1/intelligence/forecasts", headers=h_viewer).status_code == 200
        assert client.get("/api/v1/purchase-orders", headers=h_viewer).status_code == 403
        assert client.get("/api/v1/transfers", headers=h_viewer).status_code == 403
        assert client.get("/api/v1/audit-logs", headers=h_viewer).status_code == 403

        s_pharm = client.post("/api/v1/auth/switch", json={"user_id": pharm_h1["id"]}).json()
        h_pharm = {"Authorization": f"Bearer {s_pharm['access_token']}"}
        assert client.get("/api/v1/purchase-orders", headers=h_pharm).status_code == 200
        assert client.get("/api/v1/transfers", headers=h_pharm).status_code == 200
        assert client.get("/api/v1/audit-logs", headers=h_pharm).status_code == 403

        s_net = client.post(
            "/api/v1/auth/switch",
            json={"user_id": net_admin["id"], "target_hospital_id": hosp2_id},
        ).json()
        h_net = {"Authorization": f"Bearer {s_net['access_token']}"}
        ov2 = client.get("/api/v1/dashboard/overview", headers=h_net)
        assert ov2.status_code == 200 and ov2.json()["hospital"]["code"] == "HOSP-02"

        print("ALL BACKEND INTELLIGENCE, NETWORK, SEARCH, NOTIFICATIONS & RBAC CHECKS PASSED!")


if __name__ == "__main__":
    run_checks()
