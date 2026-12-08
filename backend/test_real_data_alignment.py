"""
Real-Data Alignment & Decision Explanation Verification:
1. Newly created medicine with zero consumption history:
   - Never fabricates demand or backtest accuracy.
   - Reports observed_days=0, insufficient_history=True, wape_pct=None.
2. Recording & importing historical daily consumption:
   - Invalidates forecast cache and updates forecast deterministically.
3. Newly created hospital + department + user assignment:
   - Forecasts, inventory, and expiry rescue work without hardcoded IDs.
4. 5-part deterministic decision explanations across all 5 recommendation types.
"""

from __future__ import annotations

from datetime import date, timedelta

from fastapi.testclient import TestClient

from app.api.deps import ActiveSession
from app.core.database import SessionLocal
from app.core.security import UserRole, get_permissions_for_role
from app.main import app
from app.models import Department, Hospital, Supplier, UserAccount, UserHospitalAssignment
from app.services.copilot_tools import tool_explain_recommendation
from app.services.seed import seed_database


def run_real_data_alignment_suite() -> None:
    with TestClient(app) as client:
        db = SessionLocal()
        try:
            seed_database(db, force=True)
        finally:
            db.close()

        accounts = client.get("/api/v1/auth/demo-accounts").json()
        h1_admin = next(a for a in accounts if a["role"] == "HOSPITAL_ADMIN" and a["hospital"]["code"] == "HOSP-01")
        sess = client.post("/api/v1/auth/switch", json={"user_id": h1_admin["id"]}).json()
        headers = {"Authorization": f"Bearer {sess['access_token']}"}

        # 1. Create a brand-new medicine
        med_resp = client.post(
            "/api/v1/medicines",
            json={
                "ndc_code": "9999-1234-01",
                "name": "Meropenem",
                "generic_name": "Meropenem Trihydrate",
                "strength": "1 g",
                "therapeutic_class": "Carbapenem Antibiotic",
                "dosage_form": "IV Vial",
                "unit_of_measure": "vial",
                "criticality": "CRITICAL",
                "storage_requirement": "AMBIENT",
                "unit_cost_usd": 24.50,
                "default_reorder_days": 14,
                "shelf_life_days": 365,
            },
            headers=headers,
        )
        assert med_resp.status_code == 201, med_resp.text
        new_med = med_resp.json()

        # Add a batch for the new medicine in HOSP-01 ICU
        hosp_detail = client.get("/api/v1/hospitals/current", headers=headers).json()
        icu_dept = next(d for d in hosp_detail["departments"] if d["code"] == "ICU")
        suppliers = client.get("/api/v1/suppliers", headers=headers).json()
        sup_id = suppliers[0]["id"]

        today = date.today()
        batch_resp = client.post(
            "/api/v1/inventory/batches",
            json={
                "department_id": icu_dept["id"],
                "medicine_id": new_med["id"],
                "supplier_id": sup_id,
                "batch_number": "MERO-NEW-001",
                "quantity_on_hand": 30,
                "unit_cost_usd": 24.50,
                "manufactured_date": (today - timedelta(days=30)).isoformat(),
                "expiry_date": (today + timedelta(days=180)).isoformat(),
                "min_safety_stock": 20,
            },
            headers=headers,
        )
        assert batch_resp.status_code == 201, batch_resp.text

        # Forecast BEFORE any consumption history -> must NOT fabricate demand or accuracy
        fc_before = client.get(
            f"/api/v1/intelligence/forecasts/{new_med['id']}?horizon_days=30",
            headers=headers,
        )
        assert fc_before.status_code == 200, fc_before.text
        item_before = fc_before.json()["item"]
        assert item_before["observed_days"] == 0
        assert item_before["insufficient_history"] is True
        assert item_before["forecast_daily_avg"] == 0.0
        assert item_before["backtest"]["test_days"] == 0
        assert item_before["backtest"]["wape_pct"] is None
        assert "no consumption history" in item_before["risk_explanation"].lower()

        # 2. Record 1 day + CSV import 14 historical days of consumption -> triggers cache invalidation
        rec_resp = client.post(
            "/api/v1/inventory/consumption",
            json={
                "department_id": icu_dept["id"],
                "medicine_id": new_med["id"],
                "record_date": today.isoformat(),
                "units_consumed": 5,
                "stockout_occurred": False,
            },
            headers=headers,
        )
        assert rec_resp.status_code == 201, rec_resp.text

        csv_lines = ["department_code,medicine_ndc,record_date,units_consumed,stockout_occurred"]
        for offset in range(1, 15):
            d_str = (today - timedelta(days=offset)).isoformat()
            csv_lines.append(f"ICU,{new_med['ndc_code']},{d_str},6,false")
        csv_resp = client.post(
            "/api/v1/inventory/consumption/import-csv",
            json={"csv_content": "\n".join(csv_lines)},
            headers=headers,
        )
        assert csv_resp.status_code == 200, csv_resp.text
        assert csv_resp.json()["upserted_count"] == 14

        # Forecast AFTER consumption import -> real demand, stockout risk, and backtest populated
        fc_after = client.get(
            f"/api/v1/intelligence/forecasts/{new_med['id']}?horizon_days=30",
            headers=headers,
        )
        assert fc_after.status_code == 200, fc_after.text
        item_after = fc_after.json()["item"]
        assert item_after["observed_days"] == 15
        assert item_after["insufficient_history"] is False
        assert item_after["forecast_daily_avg"] > 4.0
        assert item_after["predicted_stockout_date"] is not None
        assert item_after["backtest"]["test_days"] > 0

        # 3. Newly created Hospital + Department + UserAccount + UserHospitalAssignment
        db = SessionLocal()
        try:
            new_hosp = Hospital(
                code="HOSP-99",
                name="Northgate Community Hospital",
                tier="Regional",
                city="Spokane",
                state="WA",
                region="Eastern WA",
                latitude=47.6588,
                longitude=-117.4260,
                bed_capacity=180,
                is_cold_chain_hub=False,
            )
            db.add(new_hosp)
            db.flush()
            new_dept = Department(
                hospital_id=new_hosp.id,
                code="ICU",
                name="Intensive Care Unit",
                specialty="Critical Care",
                bed_count=20,
                demand_multiplier=1.0,
                is_critical_care=True,
            )
            db.add(new_dept)
            db.flush()
            new_user = UserAccount(
                email="admin@northgate.vitalmesh.org",
                full_name="Dr. Priya Nair",
                title="Pharmacy Lead",
                role=UserRole.HOSPITAL_ADMIN.value,
                hospital_id=new_hosp.id,
                is_active=True,
            )
            db.add(new_user)
            db.flush()
            db.add(UserHospitalAssignment(user_id=new_user.id, hospital_id=new_hosp.id))
            db.commit()
            new_user_id, new_hosp_id, new_dept_id = new_user.id, new_hosp.id, new_dept.id
        finally:
            db.close()

        s_new = client.post("/api/v1/auth/switch", json={"user_id": new_user_id}).json()
        new_headers = {"Authorization": f"Bearer {s_new['access_token']}"}
        assert s_new["active_hospital"]["id"] == new_hosp_id
        assert client.get(f"/api/v1/intelligence/forecasts?department_id={new_dept_id}", headers=new_headers).status_code == 200
        assert client.get("/api/v1/intelligence/expiry-rescue", headers=new_headers).status_code == 200
        assert client.get("/api/v1/procurement/plan", headers=new_headers).status_code == 200

        # 4. 5-part deterministic decision_summary across all 5 recommendation types
        db = SessionLocal()
        try:
            h1_user = db.get(UserAccount, h1_admin["id"])
            h1_hosp = db.get(Hospital, h1_admin["hospital"]["id"])
            active_sess = ActiveSession(
                user=h1_user,
                active_hospital=h1_hosp,
                assigned_hospitals=[h1_hosp],
                assigned_department=None,
                permissions=get_permissions_for_role(h1_user.role),
                is_demo_session=True,
            )
            required_keys = {
                "what_is_the_problem",
                "why_is_it_happening",
                "what_action_is_recommended",
                "how_much_medicine_is_required",
                "why_is_the_recommendation_safe",
            }
            for rtype in ("stockout", "expiry", "internal_transfer", "external_transfer", "procurement"):
                expl = tool_explain_recommendation(db, active_sess, recommendation_type=rtype)
                if expl.get("found"):
                    assert required_keys.issubset(expl["decision_summary"].keys()), (rtype, expl)
        finally:
            seed_database(db, force=True)
            db.close()

    print("ALL REAL-DATA ALIGNMENT & DECISION EXPLANATION TESTS PASSED!")


if __name__ == "__main__":
    run_real_data_alignment_suite()
