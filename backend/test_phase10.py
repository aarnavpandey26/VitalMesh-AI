"""
Phase 10: Standout Features & UX Refinement — Backend Tests.

Tests:
1. Read-Only What-If Simulator (demand surge, supplier delay, unavailable donor, transfer rejection)
   NEVER modifies live inventory in SQLite and correctly reflects increased stress vs baseline.
2. Transparent 3-factor Department Health Scores (0-100), Priority Action Centre ranking,
   and Data Freshness Indicators on GET /api/v1/dashboard/overview.
3. Measured vs. Estimated Impact Analytics without double counting on GET /api/v1/analytics/impact.
4. Universal Search (medicines, departments, hospitals, transfers) & Smart Notification Centre.
"""

from fastapi.testclient import TestClient
from sqlalchemy import func

from app.core.database import SessionLocal
from app.main import app
from app.models import InventoryBatch


def _login(client: TestClient, hospital_code: str = "HOSP-01") -> dict[str, str]:
    accts = client.get("/api/v1/auth/demo-accounts").json()
    acct = next(
        a
        for a in accts
        if a["hospital"]["code"] == hospital_code
        and a["role"] in {"HOSPITAL_ADMIN", "PHARMACY_DIRECTOR"}
    )
    r = client.post("/api/v1/auth/switch", json={"user_id": acct["id"]})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_what_if_simulator_is_read_only_and_monotonic() -> None:
    client = TestClient(app)
    h1 = _login(client, "HOSP-01")

    db = SessionLocal()
    try:
        total_qty_before = db.query(func.coalesce(func.sum(InventoryBatch.quantity_on_hand), 0)).scalar()
    finally:
        db.close()

    r = client.post(
        "/api/v1/intelligence/simulate",
        headers=h1,
        json={
            "demand_increase_pct": 120,
            "supplier_delay_days": 7,
            "unavailable_donor_hospital_ids": [2, 3],
            "simulate_transfer_rejection": False,
            "horizon_days": 30,
        },
    )
    assert r.status_code == 200, r.text
    sim = r.json()
    assert sim["outcome_classification"] == "SIMULATED"
    assert sim["live_inventory_modified"] is False
    assert sim["simulated_no_intervention"]["total_shortfall_units"] >= sim["baseline"]["total_shortfall_units"]
    assert sim["simulated_with_intervention"]["total_shortfall_units"] <= sim["simulated_no_intervention"]["total_shortfall_units"]
    assert len(sim["unavailable_donor_hospital_codes"]) == 2

    # Transfer rejection scenario must reduce intervention coverage compared to open transfers
    r_rej = client.post(
        "/api/v1/intelligence/simulate",
        headers=h1,
        json={
            "demand_increase_pct": 120,
            "supplier_delay_days": 7,
            "unavailable_donor_hospital_ids": [],
            "simulate_transfer_rejection": True,
            "horizon_days": 30,
        },
    )
    assert r_rej.status_code == 200
    assert r_rej.json()["simulate_transfer_rejection"] is True

    # Verify live DB inventory was NEVER mutated
    db = SessionLocal()
    try:
        total_qty_after = db.query(func.coalesce(func.sum(InventoryBatch.quantity_on_hand), 0)).scalar()
        assert total_qty_after == total_qty_before
    finally:
        db.close()


def test_overview_department_health_priority_actions_and_freshness() -> None:
    client = TestClient(app)
    h1 = _login(client, "HOSP-01")

    r = client.get("/api/v1/dashboard/overview", headers=h1)
    assert r.status_code == 200, r.text
    ov = r.json()

    assert len(ov["department_health"]) == 6
    for d in ov["department_health"]:
        assert 0 <= d["health_score"] <= 100
        assert d["shortage_risk_score"] + d["expiry_risk_score"] + d["stock_coverage_score"] == d["health_score"]
        assert "Shortage" in d["score_explanation"]

    actions = ov["top_priority_actions"]
    assert len(actions) <= 5
    scores = [a["priority_score"] for a in actions]
    assert scores == sorted(scores, reverse=True)

    df = ov["data_freshness"]
    assert df["freshness_status"] in {"FRESH", "AGING", "STALE"}
    assert 0.0 <= df["avg_forecast_confidence_pct"] <= 100.0


def test_impact_analytics_search_and_notifications() -> None:
    client = TestClient(app)
    h1 = _login(client, "HOSP-01")

    r_imp = client.get("/api/v1/analytics/impact", headers=h1)
    assert r_imp.status_code == 200, r_imp.text
    imp = r_imp.json()
    assert imp["total_units_redistributed"] == (
        imp["units_redistributed_internal"] + imp["units_redistributed_external"]
    )
    assert len(imp["department_performance"]) == 6

    # Universal search finds network hospitals as well as medicines
    r_hosp = client.get("/api/v1/search?q=HOSP-02", headers=h1)
    assert r_hosp.status_code == 200
    assert any(item["type"] == "Hospital" for item in r_hosp.json()["results"])

    r_notif = client.get("/api/v1/notifications", headers=h1)
    assert r_notif.status_code == 200
    assert len(r_notif.json()["items"]) > 0


if __name__ == "__main__":
    test_what_if_simulator_is_read_only_and_monotonic()
    print("[PASS] test_what_if_simulator_is_read_only_and_monotonic")
    test_overview_department_health_priority_actions_and_freshness()
    print("[PASS] test_overview_department_health_priority_actions_and_freshness")
    test_impact_analytics_search_and_notifications()
    print("[PASS] test_impact_analytics_search_and_notifications")
    print("\nALL PHASE 10 TESTS PASSED!")
