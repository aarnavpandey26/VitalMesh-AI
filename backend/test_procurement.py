"""
Phase 8: Intelligent Procurement Planning — Unit & Integration Tests.

Tests:
1. Deterministic procurement calculations, decision hierarchy (intra -> inter -> procure),
   parallel urgent procurement when transfers cannot beat stockout, expiry deduction,
   and confirmed incoming stock handling.
2. Supplier reliability scoring with simulated delivery history, fulfilment rate, and delays.
3. Full API workflow: GET /api/v1/procurement/plan, DRAFT PO (NOT guaranteed stock, no inventory credit),
   duplicate procurement prevention (409 Conflict), PO approval -> confirmed incoming stock,
   atomic simulated receipt -> InventoryBatch created & idempotent 409 on double receipt,
   CSV export, and RBAC enforcement.
"""

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.main import app
from app.models import AuditLog, InventoryBatch
from app.services.procurement_service import (
    calculate_procurement_requirement,
    compute_supplier_reliability_score,
)
from app.services.seed import seed_database


def _reseed() -> None:
    db = SessionLocal()
    try:
        seed_database(db, force=True)
    finally:
        db.close()


def _login(client: TestClient, hospital_code: str = "HOSP-01", role: str | None = None) -> dict[str, str]:
    accts = client.get("/api/v1/auth/demo-accounts").json()
    if role:
        acct = next(a for a in accts if a["role"] == role)
    else:
        acct = next(
            a
            for a in accts
            if a["hospital"]["code"] == hospital_code
            and a["role"] in {"HOSPITAL_ADMIN", "PHARMACY_DIRECTOR"}
        )
    r = client.post("/api/v1/auth/switch", json={"user_id": acct["id"]})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_procurement_hierarchy_and_incoming_stock() -> None:
    """Verify 3-step decision hierarchy, batch expiry deduction, confirmed incoming stock, and parallel urgency."""
    today = date.today()

    # Case 1: Confirmed incoming POs + approved transfers fully cover demand -> 0 to procure
    # Gross req = ceil(10 * (30 + 3)) + 50 safety + 30 emergency (HIGH=3d) = 330 + 50 + 30 = 410
    # Usable = 120 - 20 expiring = 100; Confirmed incoming = 250 PO + 80 transfer = 330 -> total 430 >= 410
    res_cov = calculate_procurement_requirement(
        forecast_daily_avg=10.0,
        horizon_days=30,
        supplier_lead_time_days=3.0,
        min_safety_stock=50,
        criticality="HIGH",
        current_usable_stock=120,
        expiring_within_horizon_units=20,
        confirmed_incoming_po_units=250,
        approved_incoming_transfer_units=80,
        feasible_intra_hospital_units=0,
        feasible_inter_hospital_units=0,
        min_inter_transfer_days=None,
        days_of_supply=12.0,
        today=today,
    )
    assert res_cov.gross_requirement_units == 410
    assert res_cov.net_shortfall_before_redistribution == 0
    assert res_cov.decision_path == "COVERED_BY_INCOMING"
    assert res_cov.recommended_order_qty == 0

    # Case 2: Intra-hospital redistribution resolves full shortfall -> 0 to procure
    res_intra = calculate_procurement_requirement(
        forecast_daily_avg=10.0,
        horizon_days=30,
        supplier_lead_time_days=3.0,
        min_safety_stock=50,
        criticality="HIGH",
        current_usable_stock=300,
        expiring_within_horizon_units=0,
        confirmed_incoming_po_units=0,
        approved_incoming_transfer_units=0,
        feasible_intra_hospital_units=150,
        feasible_inter_hospital_units=100,
        min_inter_transfer_days=1.0,
        days_of_supply=25.0,
        today=today,
    )
    assert res_intra.net_shortfall_before_redistribution == 110
    assert res_intra.decision_path == "INTRA_RESOLVED"
    assert res_intra.recommended_order_qty == 0

    # Case 3: Inter-hospital resolves what intra cannot -> 0 to procure
    res_inter = calculate_procurement_requirement(
        forecast_daily_avg=10.0,
        horizon_days=30,
        supplier_lead_time_days=3.0,
        min_safety_stock=50,
        criticality="HIGH",
        current_usable_stock=300,
        expiring_within_horizon_units=0,
        confirmed_incoming_po_units=0,
        approved_incoming_transfer_units=0,
        feasible_intra_hospital_units=40,
        feasible_inter_hospital_units=80,
        min_inter_transfer_days=1.0,
        days_of_supply=20.0,
        today=today,
    )
    assert res_inter.decision_path == "INTER_RESOLVED"
    assert res_inter.recommended_order_qty == 0

    # Case 4: Partial intra + inter leaves unmet demand -> PROCURE_REMAINING
    res_rem = calculate_procurement_requirement(
        forecast_daily_avg=10.0,
        horizon_days=30,
        supplier_lead_time_days=3.0,
        min_safety_stock=50,
        criticality="HIGH",
        current_usable_stock=100,
        expiring_within_horizon_units=0,
        confirmed_incoming_po_units=50,
        approved_incoming_transfer_units=0,
        feasible_intra_hospital_units=40,
        feasible_inter_hospital_units=60,
        min_inter_transfer_days=1.0,
        days_of_supply=10.0,
        today=today,
    )
    # Net shortfall = 410 - 100 - 50 = 260; after intra(40) + inter(60) = 160 remaining
    assert res_rem.net_shortfall_before_redistribution == 260
    assert res_rem.remaining_unmet_demand == 160
    assert res_rem.decision_path == "PROCURE_REMAINING"
    assert res_rem.recommended_order_qty == 160

    # Case 5: Parallel urgent procurement when transfer cannot beat imminent stockout
    res_par = calculate_procurement_requirement(
        forecast_daily_avg=20.0,
        horizon_days=30,
        supplier_lead_time_days=2.0,
        min_safety_stock=60,
        criticality="CRITICAL",
        current_usable_stock=10,
        expiring_within_horizon_units=0,
        confirmed_incoming_po_units=0,
        approved_incoming_transfer_units=0,
        feasible_intra_hospital_units=0,
        feasible_inter_hospital_units=900,
        min_inter_transfer_days=1.5,
        days_of_supply=0.5,
        today=today,
    )
    assert res_par.parallel_urgent_procurement is True
    assert res_par.decision_path == "PARALLEL_URGENT"
    assert res_par.urgency_level == "CRITICAL"
    assert res_par.recommended_order_qty > 0
    assert res_par.recommended_order_date == today


def test_supplier_reliability_and_delays() -> None:
    """Verify simulated delivery delays lower supplier reliability score and lengthen effective lead time."""
    today = date.today()

    on_time_pos = [
        SimpleNamespace(
            status="RECEIVED",
            expected_delivery_date=today - timedelta(days=10),
            actual_delivery_date=today - timedelta(days=10),
        ),
        SimpleNamespace(
            status="RECEIVED",
            expected_delivery_date=today - timedelta(days=5),
            actual_delivery_date=today - timedelta(days=6),
        ),
    ]
    delayed_pos = [
        SimpleNamespace(
            status="RECEIVED",
            expected_delivery_date=today - timedelta(days=14),
            actual_delivery_date=today - timedelta(days=10),  # 4 days late
        ),
        SimpleNamespace(
            status="DELAYED",
            expected_delivery_date=today - timedelta(days=3),  # 3 days late active
            actual_delivery_date=None,
        ),
        SimpleNamespace(
            status="CANCELLED",
            expected_delivery_date=today - timedelta(days=20),
            actual_delivery_date=None,
        ),
    ]

    good = compute_supplier_reliability_score(
        base_avg_lead_days=2.5,
        base_on_time_reliability=0.95,
        historical_pos=on_time_pos,  # type: ignore[arg-type]
        today=today,
    )
    bad = compute_supplier_reliability_score(
        base_avg_lead_days=2.5,
        base_on_time_reliability=0.95,
        historical_pos=delayed_pos,  # type: ignore[arg-type]
        today=today,
    )

    assert 0 <= bad.reliability_score < good.reliability_score <= 100
    assert bad.avg_delay_days > good.avg_delay_days
    assert bad.effective_lead_time_days > good.effective_lead_time_days
    assert bad.fulfilment_rate_pct < good.fulfilment_rate_pct


def test_procurement_workflow_duplicate_prevention_receipt_and_csv() -> None:
    """
    End-to-end API test:
    - GET /api/v1/procurement/plan
    - Create DRAFT PO (must NOT change inventory or confirmed incoming stock)
    - Duplicate DRAFT PO blocked with 409 Conflict
    - Receiving DRAFT PO blocked with 409 Conflict
    - Approve PO -> enters confirmed incoming stock
    - Receive PO -> atomically creates InventoryBatch + AuditLog
    - Re-receiving PO blocked with 409 Conflict
    - CSV export works for both recommendations and orders
    - RBAC: CLINICAL_VIEWER gets 403
    """
    _reseed()
    client = TestClient(app)
    headers = _login(client, hospital_code="HOSP-01")

    # 1. Fetch procurement plan
    r_plan = client.get("/api/v1/procurement/plan?horizon_days=30", headers=headers)
    assert r_plan.status_code == 200, r_plan.text
    plan = r_plan.json()
    assert plan["hospital_code"] == "HOSP-01"
    assert len(plan["supplier_scorecards"]) == 8
    assert plan["summary"]["recommendations_count"] > 0
    assert len(plan["recommendations"]) > 0

    # Pick first actionable recommendation without an existing draft PO
    rec = next(r for r in plan["recommendations"] if r["recommended_order_qty"] > 0 and not r["has_existing_draft_po"])
    med_id = rec["medicine_id"]
    sup_id = rec["preferred_supplier_id"]
    qty = min(rec["recommended_order_qty"], 25)
    initial_confirmed = rec["confirmed_incoming_po_units"]

    # Record initial batch count for this medicine in HOSP-01
    db = SessionLocal()
    try:
        batches_before = (
            db.query(InventoryBatch)
            .filter(InventoryBatch.hospital_id == 1, InventoryBatch.medicine_id == med_id)
            .count()
        )
    finally:
        db.close()

    # 2. Create DRAFT PO
    r_draft = client.post(
        "/api/v1/procurement/orders",
        headers=headers,
        json={
            "medicine_id": med_id,
            "supplier_id": sup_id,
            "quantity_ordered": qty,
            "priority": "EXPEDITED",
            "notes": "Phase 8 test draft PO",
            "auto_approve": False,
        },
    )
    assert r_draft.status_code == 201, r_draft.text
    po = r_draft.json()
    assert po["status"] == "DRAFT"
    po_id = po["id"]

    # Verify DRAFT PO did NOT credit inventory and is NOT counted as confirmed incoming stock
    db = SessionLocal()
    try:
        batches_after_draft = (
            db.query(InventoryBatch)
            .filter(InventoryBatch.hospital_id == 1, InventoryBatch.medicine_id == med_id)
            .count()
        )
        assert batches_after_draft == batches_before
    finally:
        db.close()

    plan_after_draft = client.get(
        "/api/v1/procurement/plan?horizon_days=30&include_covered=true", headers=headers
    ).json()
    rec_after_draft = next(r for r in plan_after_draft["recommendations"] if r["medicine_id"] == med_id)
    assert rec_after_draft["draft_po_units"] >= qty
    assert rec_after_draft["confirmed_incoming_po_units"] == initial_confirmed

    # 3. Duplicate DRAFT PO for same medicine must return 409 Conflict
    r_dup = client.post(
        "/api/v1/procurement/orders",
        headers=headers,
        json={
            "medicine_id": med_id,
            "supplier_id": sup_id,
            "quantity_ordered": qty,
            "priority": "STANDARD",
            "auto_approve": False,
        },
    )
    assert r_dup.status_code == 409

    # 4. Receiving a DRAFT PO before approval must return 409 Conflict
    r_early_rcv = client.post(
        f"/api/v1/procurement/orders/{po_id}/receive",
        headers=headers,
        json={},
    )
    assert r_early_rcv.status_code == 409

    # 5. Approve PO -> status APPROVED, now counted in confirmed incoming stock
    r_app = client.post(f"/api/v1/procurement/orders/{po_id}/approve", headers=headers)
    assert r_app.status_code == 200, r_app.text
    assert r_app.json()["status"] == "APPROVED"

    plan_after_app = client.get(
        "/api/v1/procurement/plan?horizon_days=30&include_covered=true", headers=headers
    ).json()
    rec_after_app = next(r for r in plan_after_app["recommendations"] if r["medicine_id"] == med_id)
    assert rec_after_app["confirmed_incoming_po_units"] == initial_confirmed + qty

    # 6. Confirm simulated receipt -> status RECEIVED + InventoryBatch created + AuditLog
    r_rcv = client.post(
        f"/api/v1/procurement/orders/{po_id}/receive",
        headers=headers,
        json={"notes": "Verified lot sealed and intact"},
    )
    assert r_rcv.status_code == 200, r_rcv.text
    rcv = r_rcv.json()
    assert rcv["status"] == "RECEIVED"
    assert rcv["created_batch_id"] is not None
    assert rcv["created_batch_number"] is not None

    db = SessionLocal()
    try:
        created_batch = db.get(InventoryBatch, rcv["created_batch_id"])
        assert created_batch is not None
        assert created_batch.quantity_on_hand == qty
        audit = (
            db.query(AuditLog)
            .filter(AuditLog.resource_id == po["po_number"], AuditLog.action == "PO_RECEIVED")
            .first()
        )
        assert audit is not None
    finally:
        db.close()

    # 7. Double-receipt must return 409 Conflict
    r_rcv_again = client.post(
        f"/api/v1/procurement/orders/{po_id}/receive",
        headers=headers,
        json={},
    )
    assert r_rcv_again.status_code == 409

    # 8. CSV export for recommendations and orders
    r_csv_rec = client.get("/api/v1/procurement/export.csv?export_type=recommendations", headers=headers)
    assert r_csv_rec.status_code == 200
    assert "recommended_order_qty" in r_csv_rec.text

    r_csv_ord = client.get("/api/v1/procurement/export.csv?export_type=orders", headers=headers)
    assert r_csv_ord.status_code == 200
    assert po["po_number"] in r_csv_ord.text

    # 9. RBAC check: CLINICAL_VIEWER cannot access procurement plan or create POs
    viewer_headers = _login(client, role="CLINICAL_VIEWER")
    assert client.get("/api/v1/procurement/plan", headers=viewer_headers).status_code == 403
    assert (
        client.post(
            "/api/v1/procurement/orders",
            headers=viewer_headers,
            json={"medicine_id": med_id, "supplier_id": sup_id, "quantity_ordered": 5},
        ).status_code
        == 403
    )


if __name__ == "__main__":
    test_procurement_hierarchy_and_incoming_stock()
    print("[PASS] test_procurement_hierarchy_and_incoming_stock")
    test_supplier_reliability_and_delays()
    print("[PASS] test_supplier_reliability_and_delays")
    test_procurement_workflow_duplicate_prevention_receipt_and_csv()
    print("[PASS] test_procurement_workflow_duplicate_prevention_receipt_and_csv")
    print("\nALL PHASE 8 PROCUREMENT TESTS PASSED!")
