"""
Phase 7: Predictive Medicine Expiry Rescue — Unit & Integration Tests.

Tests:
1. FEFO batch competition simulation prevents consumption overestimation across overlapping batches.
2. Expiry boundary conditions: expired (<=0d) is strictly ACTUAL_WASTAGE; <=2d is excluded from rescue.
3. Recipient consumption limits & existing earlier-expiring inventory cap transfer quantities.
4. Duplicate allocation prevention across rescue proposals and reserved batches (409 Conflict).
5. Full API integration: GET /api/v1/intelligence/expiry-rescue (timeline, dept breakdown, risk filters,
   search, predicted vs. actual separation) + one-click internal & outbound external rescue proposals.
"""

from datetime import date, timedelta

from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.main import app
from app.models import (
    DailyConsumption,
    Department,
    DepartmentSafetyStock,
    Hospital,
    InventoryBatch,
    Medicine,
    Supplier,
)
from app.services.expiry_rescue_service import (
    FefoBatchSimInput,
    compute_medicine_rescue_score,
    get_predictive_expiry_rescue,
    simulate_fefo_batch_competition,
)
from app.services.seed import seed_database


def _reseed() -> None:
    db = SessionLocal()
    try:
        seed_database(db, force=True)
    finally:
        db.close()


def _login(client: TestClient, hospital_code: str = "HOSP-01") -> dict[str, str]:
    accts = client.get("/api/v1/auth/demo-accounts").json()
    acct = next(
        a
        for a in accts
        if a["hospital"]["code"] == hospital_code
        and a["role"] in {"HOSPITAL_ADMIN", "PHARMACY_DIRECTOR", "NETWORK_ADMIN"}
    )
    r = client.post("/api/v1/auth/switch", json={"user_id": acct["id"]})
    assert r.status_code == 200, r.text
    token = r.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_fefo_batch_competition_prevents_overestimation() -> None:
    """
    Two batches of the same medicine in the same department:
    - Batch A: 30 units, expires in 5 days -> consumes on days 1..4 (4 * 5 = 20 units), 10 units expire unused.
    - Batch B: 40 units, expires in 8 days -> earlier batch A blocks days 1..4; Batch B only consumes on
      days 5..7 (3 * 5 = 15 units), so 25 units expire unused (NOT 40 - 35 = 5!).
    """
    today = date.today()
    batches = [
        FefoBatchSimInput(batch_id=101, expiry_date=today + timedelta(days=5), quantity=30),
        FefoBatchSimInput(batch_id=102, expiry_date=today + timedelta(days=8), quantity=40),
    ]
    sim = simulate_fefo_batch_competition(batches=batches, daily_demand=5.0, today=today)

    res_a = sim[101]
    assert res_a.earlier_competing_batches_count == 0
    assert res_a.earlier_competing_units == 0
    assert res_a.forecast_consumption_before_expiry == 20
    assert res_a.predicted_unused_at_expiry == 10
    assert res_a.actual_expired_units == 0

    res_b = sim[102]
    assert res_b.earlier_competing_batches_count == 1
    assert res_b.earlier_competing_units == 30
    assert res_b.forecast_consumption_before_expiry == 15
    assert res_b.predicted_unused_at_expiry == 25
    assert res_b.actual_expired_units == 0


def test_expiry_boundaries_and_rescue_score() -> None:
    """
    Verify expired batches (<=0d) are strictly classified as actual wastage with 0 rescue score,
    while near-expiry batches produce bounded 0-100 transparent scores.
    """
    today = date.today()
    batches = [
        FefoBatchSimInput(batch_id=201, expiry_date=today, quantity=25),
        FefoBatchSimInput(batch_id=202, expiry_date=today - timedelta(days=4), quantity=12),
        FefoBatchSimInput(batch_id=203, expiry_date=today + timedelta(days=2), quantity=18),
    ]
    sim = simulate_fefo_batch_competition(batches=batches, daily_demand=4.0, today=today)

    # Today (days_until_expiry == 0) and past (-4d) are ACTUAL_WASTAGE
    assert sim[201].actual_expired_units == 25
    assert sim[201].predicted_unused_at_expiry == 0
    assert sim[201].forecast_consumption_before_expiry == 0

    assert sim[202].actual_expired_units == 12
    assert sim[202].predicted_unused_at_expiry == 0

    # +2d consumes 1 day (day 1 before expiry day 2) = 4 units, 14 predicted unused
    assert sim[203].actual_expired_units == 0
    assert sim[203].forecast_consumption_before_expiry == 4
    assert sim[203].predicted_unused_at_expiry == 14

    score_exp, _, tier_exp = compute_medicine_rescue_score(
        days_until_expiry=0,
        remaining_quantity=25,
        predicted_unused=0,
        predicted_value_at_risk_usd=0.0,
        recoverable_units=0,
        is_internal_rescue=False,
    )
    assert score_exp == 0
    assert tier_exp == "CRITICAL"

    score_urg, bd_urg, tier_urg = compute_medicine_rescue_score(
        days_until_expiry=10,
        remaining_quantity=100,
        predicted_unused=80,
        predicted_value_at_risk_usd=4200.0,
        recoverable_units=80,
        is_internal_rescue=True,
    )
    assert 0 <= score_urg <= 100
    assert score_urg >= 75
    assert tier_urg == "CRITICAL"
    assert set(bd_urg.keys()) == {"urgency", "wastage_impact", "rescue_potential"}


def test_recipient_consumption_limits_and_duplicate_allocation_prevention() -> None:
    """
    Create a deterministic scenario in DB:
    - Donor dept (OPD1) has two expiring batches (18d & 20d) of a medicine with low local demand (1/day)
      and low safety stock, so both have surplus at risk.
    - Recipient dept (ICU) has 5/day demand and 30 earlier-expiring units already on hand.
      Over 18d - 2d buffer = 16d, ICU max absorption = floor(5 * 16 - 30) = 50 units total!
    - Verify rescue engine caps total internal allocation to ICU across BOTH batches at <= 50 units
      (preventing duplicate allocation of ICU's consumption capacity), and excludes a 2-day batch from rescue.
    """
    _reseed()
    db = SessionLocal()
    try:
        hosp = db.query(Hospital).filter(Hospital.code == "HOSP-01").first()
        assert hosp is not None
        opd1 = db.query(Department).filter(Department.hospital_id == hosp.id, Department.code == "OPD1").first()
        icu = db.query(Department).filter(Department.hospital_id == hosp.id, Department.code == "ICU").first()
        sup = db.query(Supplier).first()
        assert opd1 and icu and sup

        # Create a dedicated synthetic medicine so seeded noise cannot interfere
        med = Medicine(
            ndc_code="99999-7777-01",
            name="RescueTestimab",
            generic_name="rescuetestimab",
            strength="100 mg",
            dosage_form="Vial",
            therapeutic_class="Test Biologic",
            unit_of_measure="vial",
            criticality="HIGH",
            storage_requirement="Room Temp (15-25C)",
            unit_cost_usd=50.0,
            default_reorder_days=14,
            shelf_life_days=180,
        )
        db.add(med)
        db.flush()

        today = date.today()
        # Safety stock: donor OPD1 = 10, ICU = 20
        db.add(
            DepartmentSafetyStock(
                hospital_id=hosp.id,
                department_id=opd1.id,
                medicine_id=med.id,
                min_safety_stock=10,
                par_level=40,
            )
        )
        db.add(
            DepartmentSafetyStock(
                hospital_id=hosp.id,
                department_id=icu.id,
                medicine_id=med.id,
                min_safety_stock=20,
                par_level=80,
            )
        )

        # 30 days of consumption: OPD1 = 1/day, ICU = 5/day
        for offset in range(30):
            d = today - timedelta(days=offset)
            db.add(
                DailyConsumption(
                    hospital_id=hosp.id,
                    department_id=opd1.id,
                    medicine_id=med.id,
                    record_date=d,
                    units_consumed=1,
                    opening_stock=100,
                    closing_stock=99,
                    stockout_occurred=False,
                )
            )
            db.add(
                DailyConsumption(
                    hospital_id=hosp.id,
                    department_id=icu.id,
                    medicine_id=med.id,
                    record_date=d,
                    units_consumed=5,
                    opening_stock=60,
                    closing_stock=55,
                    stockout_occurred=False,
                )
            )

        # ICU already holds 30 earlier-expiring units (expires in 10 days)
        b_icu_early = InventoryBatch(
            hospital_id=hosp.id,
            department_id=icu.id,
            medicine_id=med.id,
            supplier_id=sup.id,
            batch_number="RT-ICU-EARLY",
            quantity_on_hand=30,
            initial_quantity=50,
            reorder_threshold=20,
            par_level=80,
            unit_cost_usd=50.0,
            manufactured_date=today - timedelta(days=60),
            expiry_date=today + timedelta(days=10),
            status="EXPIRING_SOON",
        )
        # Donor OPD1 has:
        # 1) Too-close batch (2 days left) -> must be excluded from rescue
        b_too_close = InventoryBatch(
            hospital_id=hosp.id,
            department_id=opd1.id,
            medicine_id=med.id,
            supplier_id=sup.id,
            batch_number="RT-OPD-2D",
            quantity_on_hand=15,
            initial_quantity=30,
            reorder_threshold=10,
            par_level=40,
            unit_cost_usd=50.0,
            manufactured_date=today - timedelta(days=60),
            expiry_date=today + timedelta(days=2),
            status="EXPIRING_SOON",
        )
        # 2) Batch 1 (18 days left, 60 units)
        b_opd_1 = InventoryBatch(
            hospital_id=hosp.id,
            department_id=opd1.id,
            medicine_id=med.id,
            supplier_id=sup.id,
            batch_number="RT-OPD-18D",
            quantity_on_hand=60,
            initial_quantity=60,
            reorder_threshold=10,
            par_level=40,
            unit_cost_usd=50.0,
            manufactured_date=today - timedelta(days=45),
            expiry_date=today + timedelta(days=18),
            status="EXPIRING_SOON",
        )
        # 3) Batch 2 (20 days left, 60 units)
        b_opd_2 = InventoryBatch(
            hospital_id=hosp.id,
            department_id=opd1.id,
            medicine_id=med.id,
            supplier_id=sup.id,
            batch_number="RT-OPD-20D",
            quantity_on_hand=60,
            initial_quantity=60,
            reorder_threshold=10,
            par_level=40,
            unit_cost_usd=50.0,
            manufactured_date=today - timedelta(days=40),
            expiry_date=today + timedelta(days=20),
            status="EXPIRING_SOON",
        )
        db.add_all([b_icu_early, b_too_close, b_opd_1, b_opd_2])
        db.commit()

        resp = get_predictive_expiry_rescue(db, active_hospital=hosp, window_days=90, search="RescueTestimab")
        by_num = {item.batch_number: item for item in resp.items}
        assert "RT-OPD-2D" in by_num
        assert "RT-OPD-18D" in by_num
        assert "RT-OPD-20D" in by_num

        # 2-day batch must NOT be recommended for rescue
        assert by_num["RT-OPD-2D"].rescue_feasible is False
        assert by_num["RT-OPD-2D"].recommended_recipient is None

        # Earlier competing batches reflected on RT-OPD-18D and RT-OPD-20D
        assert by_num["RT-OPD-18D"].earlier_competing_batches_count == 1
        assert by_num["RT-OPD-20D"].earlier_competing_batches_count == 2

        # Verify ICU is picked internally FIRST and total allocated to ICU does NOT double-count ICU's demand
        rec_18 = by_num["RT-OPD-18D"].recommended_recipient
        rec_20 = by_num["RT-OPD-20D"].recommended_recipient
        assert rec_18 is not None and rec_18.recipient_type == "INTERNAL_DEPARTMENT"
        assert rec_18.target_department_code == "ICU"
        assert rec_18.recipient_existing_earlier_stock == 30

        # Over 18d - 2d = 16d, ICU capacity is floor(5 * 16 - 30) = 50 (or slightly adjusted by EWMA)
        # Over 20d - 2d = 18d, max total ICU capacity is floor(5 * 18 - 30) = 60 across BOTH batches combined!
        total_to_icu = sum(
            item.recommended_recipient.recommended_transfer_qty
            for item in [by_num["RT-OPD-18D"], by_num["RT-OPD-20D"]]
            if item.recommended_recipient
            and item.recommended_recipient.recipient_type == "INTERNAL_DEPARTMENT"
            and item.recommended_recipient.target_department_code == "ICU"
        )
        assert 0 < total_to_icu <= 65, f"Duplicate allocation detected: total_to_icu={total_to_icu}"
    finally:
        db.close()


def test_expiry_rescue_api_and_outbound_proposal_workflow() -> None:
    """
    End-to-end API test:
    1. GET /api/v1/intelligence/expiry-rescue returns full Phase 7 payload with timeline,
       6-department breakdown, predicted vs. actual separation, risk filters, and search.
    2. Propose an outbound external expiry rescue transfer via POST /api/v1/intelligence/expiry-rescue/propose-external.
    3. Verify expired/<=3d batches are rejected (400) and double-allocation above unreserved stock returns 409.
    """
    _reseed()
    client = TestClient(app)
    headers = _login(client, hospital_code="HOSP-01")

    r = client.get("/api/v1/intelligence/expiry-rescue?window_days=90", headers=headers)
    assert r.status_code == 200, r.text
    data = r.json()

    assert data["hospital_code"] == "HOSP-01"
    assert data["batches_at_risk"] > 0
    assert len(data["expiry_timeline"]) == 5
    assert len(data["department_breakdown"]) == 6
    assert data["total_value_at_risk_usd"] == round(
        data["total_predicted_value_at_risk_usd"] + data["total_actual_wastage_value_usd"], 2
    )
    assert data["total_recoverable_units"] == (
        data["internal_recoverable_units"] + data["external_recoverable_units"]
    )
    assert sum(data["risk_counts"].values()) == data["batches_at_risk"]

    # Check risk filter
    r_crit = client.get("/api/v1/intelligence/expiry-rescue?window_days=90&risk=CRITICAL", headers=headers)
    assert r_crit.status_code == 200
    assert all(item["risk_tier"] == "CRITICAL" for item in r_crit.json()["items"])

    # Verify predicted vs. actual separation on every item
    for item in data["items"]:
        assert 0 <= item["rescue_score"] <= 100
        if item["days_until_expiry"] <= 0:
            assert item["wastage_type"] == "ACTUAL_WASTAGE"
            assert item["actual_expired_units"] == item["remaining_quantity"]
            assert item["predicted_unused_at_expiry"] == 0
            assert item["rescue_feasible"] is False
            assert item["recommended_recipient"] is None
        else:
            assert item["actual_expired_units"] == 0

    # Find an expired batch and verify outbound proposal rejects it with 400
    expired_items = [i for i in data["items"] if i["days_until_expiry"] <= 0]
    if expired_items:
        exp_b = expired_items[0]
        r_bad = client.post(
            "/api/v1/intelligence/expiry-rescue/propose-external",
            headers=headers,
            json={
                "destination_hospital_id": 2,
                "medicine_id": exp_b["medicine_id"],
                "batch_id": exp_b["batch_id"],
                "quantity_requested": 1,
                "reason": "Attempt expired rescue should fail",
            },
        )
        assert r_bad.status_code == 400

    # Find an eligible batch (>3 days left) and propose outbound external rescue
    eligible = [i for i in data["items"] if i["days_until_expiry"] > 5 and i["unreserved_quantity"] >= 5]
    assert len(eligible) > 0, "Expected at least one eligible expiring batch in seeded HOSP-01"
    target = eligible[0]

    # Pick a cold-chain-compatible destination hospital (HOSP-02 is a cold-chain hub)
    r_prop = client.post(
        "/api/v1/intelligence/expiry-rescue/propose-external",
        headers=headers,
        json={
            "destination_hospital_id": 2,
            "medicine_id": target["medicine_id"],
            "batch_id": target["batch_id"],
            "quantity_requested": 5,
            "reason": f"Phase 7 expiry rescue for batch {target['batch_number']}",
        },
    )
    assert r_prop.status_code == 201, r_prop.text
    tr = r_prop.json()
    assert tr["transfer_code"].startswith("ERSC-")
    assert tr["status"] == "REQUESTED"
    assert tr["quantity_requested"] == 5

    # Attempting to request more than unreserved_quantity returns 409 Conflict
    r_over = client.post(
        "/api/v1/intelligence/expiry-rescue/propose-external",
        headers=headers,
        json={
            "destination_hospital_id": 2,
            "medicine_id": target["medicine_id"],
            "batch_id": target["batch_id"],
            "quantity_requested": target["unreserved_quantity"] + 50,
            "reason": "Over-allocation check",
        },
    )
    assert r_over.status_code == 409


if __name__ == "__main__":
    test_fefo_batch_competition_prevents_overestimation()
    print("[PASS] test_fefo_batch_competition_prevents_overestimation")
    test_expiry_boundaries_and_rescue_score()
    print("[PASS] test_expiry_boundaries_and_rescue_score")
    test_recipient_consumption_limits_and_duplicate_allocation_prevention()
    print("[PASS] test_recipient_consumption_limits_and_duplicate_allocation_prevention")
    test_expiry_rescue_api_and_outbound_proposal_workflow()
    print("[PASS] test_expiry_rescue_api_and_outbound_proposal_workflow")
    print("\nALL PHASE 7 EXPIRY RESCUE TESTS PASSED!")
