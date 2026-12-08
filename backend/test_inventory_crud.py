"""Comprehensive automated tests for VitalMesh inventory CRUD, FEFO, CSV import/export, and department totals."""

from datetime import date, timedelta

from fastapi.testclient import TestClient

from app.main import app

EXPECTED_DEPT_NAMES = {
    "Central Pharmacy",
    "Cardiology",
    "Emergency",
    "ICU",
    "OPD 1",
    "OPD 2",
}


def run_tests() -> None:
    with TestClient(app) as client:
        accts = client.get("/api/v1/auth/demo-accounts").json()
        admin = next(a for a in accts if a["hospital"]["code"] == "HOSP-01" and a["role"] == "HOSPITAL_ADMIN")
        viewer = next(a for a in accts if a["hospital"]["code"] == "HOSP-01" and a["role"] == "CLINICAL_VIEWER")

        s_admin = client.post("/api/v1/auth/switch", json={"user_id": admin["id"]}).json()
        h_admin = {"Authorization": f"Bearer {s_admin['access_token']}"}

        s_viewer = client.post("/api/v1/auth/switch", json={"user_id": viewer["id"]}).json()
        h_viewer = {"Authorization": f"Bearer {s_viewer['access_token']}"}

        # 1. Exact 6 departments per hospital
        hosp = client.get("/api/v1/hospitals/current", headers=h_admin).json()
        dept_names = {d["name"] for d in hosp["departments"]}
        assert dept_names == EXPECTED_DEPT_NAMES, f"Unexpected departments: {dept_names}"
        card_dept = next(d for d in hosp["departments"] if d["code"] == "CARD")
        pharm_dept = next(d for d in hosp["departments"] if d["code"] == "PHARM")

        # 2. Verify Hospital Totals == EXACT SUM of Department Inventories (no duplication)
        summary = client.get("/api/v1/inventory/summary", headers=h_admin).json()
        matrix = client.get("/api/v1/hospitals/current/availability-matrix", headers=h_admin).json()
        assert len(summary["items"]) == 30
        assert len(matrix["rows"]) == 30

        for item in summary["items"]:
            dept_sum = sum(d["total_quantity"] for d in item["departments"])
            batch_sum = sum(b["quantity_on_hand"] for b in item["batches"])
            safety_sum = sum(d["min_safety_stock"] for d in item["departments"])
            assert item["total_quantity"] == dept_sum == batch_sum, (
                f"Duplicate/mismatch on {item['medicine_name']}: "
                f"hosp={item['total_quantity']} dept_sum={dept_sum} batch_sum={batch_sum}"
            )
            assert item["min_safety_stock"] == safety_sum
            assert item["status"] in {"SURPLUS", "HEALTHY", "AT_RISK", "SHORTAGE"}
            # Confirm FEFO ordering on batches
            expiries = [b["expiry_date"] for b in item["batches"]]
            assert expiries == sorted(expiries), f"Batches not FEFO ordered: {expiries}"

        for row in matrix["rows"]:
            assert row["hospital_total_quantity"] == sum(row["department_quantities"].values())
            assert row["hospital_min_safety_stock"] == sum(row["department_safety_stocks"].values())

        # Pick a medicine & supplier for CRUD + FEFO tests
        meds = client.get("/api/v1/medicines", headers=h_admin).json()
        sups = client.get("/api/v1/suppliers", headers=h_admin).json()
        test_med = meds[0]
        test_sup = sups[0]

        before_item = next(i for i in summary["items"] if i["medicine_id"] == test_med["id"])
        before_total = before_item["total_quantity"]

        # 3. Prevent negative inventory on CREATE
        today = date.today()
        neg_res = client.post(
            "/api/v1/inventory/batches",
            headers=h_admin,
            json={
                "department_id": card_dept["id"],
                "medicine_id": test_med["id"],
                "supplier_id": test_sup["id"],
                "batch_number": "TEST-NEG-001",
                "quantity_on_hand": -5,
                "unit_cost_usd": 19.50,
                "manufactured_date": (today - timedelta(days=30)).isoformat(),
                "expiry_date": (today + timedelta(days=120)).isoformat(),
            },
        )
        assert neg_res.status_code == 422, f"Expected 422 for negative qty, got {neg_res.status_code}"

        # 4. CREATE two batches for FEFO test in Cardiology (Early expires in 5d, Late expires in 200d)
        early_exp = (today + timedelta(days=5)).isoformat()
        late_exp = (today + timedelta(days=200)).isoformat()
        mfg = (today - timedelta(days=30)).isoformat()

        b_early = client.post(
            "/api/v1/inventory/batches",
            headers=h_admin,
            json={
                "department_id": card_dept["id"],
                "medicine_id": test_med["id"],
                "supplier_id": test_sup["id"],
                "batch_number": "TEST-FEFO-EARLY",
                "quantity_on_hand": 10,
                "unit_cost_usd": 18.50,
                "manufactured_date": mfg,
                "expiry_date": early_exp,
                "min_safety_stock": 20,
            },
        )
        assert b_early.status_code == 201, b_early.text
        b_early_id = b_early.json()["id"]

        b_late = client.post(
            "/api/v1/inventory/batches",
            headers=h_admin,
            json={
                "department_id": card_dept["id"],
                "medicine_id": test_med["id"],
                "supplier_id": test_sup["id"],
                "batch_number": "TEST-FEFO-LATE",
                "quantity_on_hand": 25,
                "unit_cost_usd": 18.50,
                "manufactured_date": mfg,
                "expiry_date": late_exp,
            },
        )
        assert b_late.status_code == 201, b_late.text
        b_late_id = b_late.json()["id"]

        # Verify hospital total increased by exactly 35 (10 + 25)
        after_add = client.get("/api/v1/inventory/summary", headers=h_admin).json()
        after_add_item = next(i for i in after_add["items"] if i["medicine_id"] == test_med["id"])
        assert after_add_item["total_quantity"] == before_total + 35

        # 5. Prevent DUPLICATE batch_number (409 Conflict)
        dup_res = client.post(
            "/api/v1/inventory/batches",
            headers=h_admin,
            json={
                "department_id": card_dept["id"],
                "medicine_id": test_med["id"],
                "supplier_id": test_sup["id"],
                "batch_number": "TEST-FEFO-EARLY",
                "quantity_on_hand": 15,
                "unit_cost_usd": 18.50,
                "manufactured_date": mfg,
                "expiry_date": late_exp,
            },
        )
        assert dup_res.status_code == 409, f"Expected 409 for duplicate batch, got {dup_res.status_code}"

        # 6. EDIT batch (update qty on late batch from 25 -> 30) & block negative update
        edit_neg = client.put(
            f"/api/v1/inventory/batches/{b_late_id}",
            headers=h_admin,
            json={"quantity_on_hand": -1},
        )
        assert edit_neg.status_code == 422

        edit_ok = client.put(
            f"/api/v1/inventory/batches/{b_late_id}",
            headers=h_admin,
            json={"quantity_on_hand": 30},
        )
        assert edit_ok.status_code == 200 and edit_ok.json()["quantity_on_hand"] == 30

        # 7. Test FEFO Dispense: dispense 14 units in Cardiology -> MUST consume TEST-FEFO-EARLY (10) first, then 4 from next earliest!
        dispense = client.post(
            "/api/v1/inventory/dispense-fefo",
            headers=h_admin,
            json={
                "department_id": card_dept["id"],
                "medicine_id": test_med["id"],
                "units": 14,
                "notes": "Automated FEFO verification test",
            },
        )
        assert dispense.status_code == 200, dispense.text
        djson = dispense.json()
        assert djson["units_dispensed"] == 14
        assert djson["deductions"][0]["batch_number"] == "TEST-FEFO-EARLY"
        assert djson["deductions"][0]["units_deducted"] == 10
        assert djson["deductions"][0]["remaining_quantity"] == 0
        assert djson["deductions"][1]["units_deducted"] == 4

        # Attempt to over-dispense -> MUST be rejected (400) preventing negative stock
        over_dispense = client.post(
            "/api/v1/inventory/dispense-fefo",
            headers=h_admin,
            json={
                "department_id": card_dept["id"],
                "medicine_id": test_med["id"],
                "units": 999999,
            },
        )
        assert over_dispense.status_code == 400, over_dispense.text

        # 8. Test Department Detail & Safety Stock update
        dept_detail = client.get(
            f"/api/v1/hospitals/current/departments/{card_dept['id']}",
            headers=h_admin,
        )
        assert dept_detail.status_code == 200
        dd = dept_detail.json()
        assert len(dd["consumption_trend_90d"]) == 90

        ss_update = client.put(
            f"/api/v1/hospitals/current/departments/{card_dept['id']}/safety-stock/{test_med['id']}",
            headers=h_admin,
            json={"min_safety_stock": 28, "par_level": 60},
        )
        assert ss_update.status_code == 200 and ss_update.json()["min_safety_stock"] == 28

        # 9. Test CSV Export & CSV Import (valid + duplicate + negative)
        csv_export = client.get("/api/v1/inventory/export-csv", headers=h_admin)
        assert csv_export.status_code == 200
        assert "batch_number,department_code,ndc_code" in csv_export.text

        csv_payload = "\n".join(
            [
                "batch_number,department_code,ndc_code,quantity_on_hand,min_safety_stock,unit_cost_usd,manufactured_date,expiry_date,supplier_code",
                f"TEST-CSV-OK-01,{pharm_dept['code']},{test_med['ndc_code']},18,25,18.50,{mfg},{late_exp},{test_sup['code']}",
                f"TEST-CSV-OK-01,{pharm_dept['code']},{test_med['ndc_code']},12,25,18.50,{mfg},{late_exp},{test_sup['code']}",
                f"TEST-CSV-NEG-02,{pharm_dept['code']},{test_med['ndc_code']},-4,25,18.50,{mfg},{late_exp},{test_sup['code']}",
            ]
        )
        csv_imp = client.post(
            "/api/v1/inventory/import-csv",
            headers=h_admin,
            json={"csv_content": csv_payload},
        )
        assert csv_imp.status_code == 200, csv_imp.text
        imp_res = csv_imp.json()
        assert imp_res["created_count"] == 1, imp_res
        assert imp_res["skipped_count"] == 2, imp_res
        assert len(imp_res["errors"]) == 2

        # 10. RBAC check: CLINICAL_VIEWER cannot write inventory
        assert (
            client.post(
                "/api/v1/inventory/batches",
                headers=h_viewer,
                json={
                    "department_id": card_dept["id"],
                    "medicine_id": test_med["id"],
                    "supplier_id": test_sup["id"],
                    "batch_number": "TEST-VIEWER-BLOCKED",
                    "quantity_on_hand": 5,
                    "unit_cost_usd": 10.0,
                    "manufactured_date": mfg,
                    "expiry_date": late_exp,
                },
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/inventory/dispense-fefo",
                headers=h_viewer,
                json={"department_id": card_dept["id"], "medicine_id": test_med["id"], "units": 1},
            ).status_code
            == 403
        )

        # 11. Clean up created test batches via DELETE endpoint
        all_batches = client.get("/api/v1/inventory/batches", headers=h_admin).json()
        csv_batch = next(b for b in all_batches if b["batch_number"] == "TEST-CSV-OK-01")
        for bid in (b_early_id, b_late_id, csv_batch["id"]):
            del_res = client.delete(f"/api/v1/inventory/batches/{bid}", headers=h_admin)
            assert del_res.status_code == 200, del_res.text

        print("ALL INVENTORY CRUD, FEFO, ANTI-NEGATIVE, ANTI-DUPLICATE, CSV & DEPARTMENT CALCULATION TESTS PASSED!")


if __name__ == "__main__":
    run_tests()
