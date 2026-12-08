"""Comprehensive tests for VitalMesh AI Smart Intra-Hospital Medicine Redistribution Engine."""

import unittest
from datetime import date, timedelta

from fastapi.testclient import TestClient

from app.main import app


class TestIntraHospitalRedistribution(unittest.TestCase):
    def setUp(self) -> None:
        self.client_cm = TestClient(app)
        self.client = self.client_cm.__enter__()
        accts = self.client.get("/api/v1/auth/demo-accounts").json()
        admin = next(a for a in accts if a["hospital"]["code"] == "HOSP-01" and a["role"] == "HOSPITAL_ADMIN")
        viewer = next(a for a in accts if a["hospital"]["code"] == "HOSP-01" and a["role"] == "CLINICAL_VIEWER")
        s_admin = self.client.post("/api/v1/auth/switch", json={"user_id": admin["id"]}).json()
        s_viewer = self.client.post("/api/v1/auth/switch", json={"user_id": viewer["id"]}).json()
        self.h_admin = {"Authorization": f"Bearer {s_admin['access_token']}"}
        self.h_viewer = {"Authorization": f"Bearer {s_viewer['access_token']}"}

    def tearDown(self) -> None:
        self.client_cm.__exit__(None, None, None)

    def test_redistribution_never_creates_donor_shortage_and_full_workflow(self) -> None:
        dash = self.client.get("/api/v1/intra-hospital/transfers", headers=self.h_admin)
        self.assertEqual(dash.status_code, 200, dash.text)
        body = dash.json()
        self.assertGreater(len(body["recommendations"]), 0, "Expected intra-hospital recommendations")

        # 1. Verify EVERY recommendation strictly protects donor floor
        for rec in body["recommendations"]:
            for donor in rec["donors"]:
                prot = donor["donor_protection"]
                self.assertEqual(
                    prot["total_protected_floor"],
                    prot["forecast_donor_demand_protected"]
                    + prot["min_safety_stock_protected"]
                    + prot["emergency_reserve_protected"]
                    + prot["existing_reservations_protected"],
                )
                self.assertLessEqual(donor["recommended_allocation_units"], prot["transferable_surplus"])
                self.assertGreaterEqual(
                    prot["donor_usable_stock"] - donor["recommended_allocation_units"],
                    prot["total_protected_floor"],
                )

        # Pick a recommendation with recommended_allocation_units >= 4 so we can test partial fulfilment
        rec = next(
            r for r in body["recommendations"] if r["donors"][0]["recommended_allocation_units"] >= 4
        )
        leg = rec["donors"][0]
        prot = leg["donor_protection"]

        # 2. Verify attempting to breach donor protected floor is REJECTED (prevents donor shortage!)
        excess_qty = prot["transferable_surplus"] + 10
        breach_res = self.client.post(
            "/api/v1/intra-hospital/transfers",
            headers=self.h_admin,
            json={
                "medicine_id": rec["medicine_id"],
                "source_department_id": leg["source_department_id"],
                "destination_department_id": rec["destination_department_id"],
                "batch_id": leg["batch_id"],
                "quantity_requested": excess_qty,
                "reason": "Test attempting to exceed donor transferable surplus",
            },
        )
        self.assertIn(breach_res.status_code, (400, 409), breach_res.text)

        # 3. Verify RBAC blocks CLINICAL_VIEWER from creating transfers
        viewer_res = self.client.post(
            "/api/v1/intra-hospital/transfers",
            headers=self.h_viewer,
            json={
                "medicine_id": rec["medicine_id"],
                "source_department_id": leg["source_department_id"],
                "destination_department_id": rec["destination_department_id"],
                "batch_id": leg["batch_id"],
                "quantity_requested": leg["recommended_allocation_units"],
                "reason": "Viewer should be blocked",
            },
        )
        self.assertEqual(viewer_res.status_code, 403)

        # Snapshot inventory totals before workflow
        inv_before = self.client.get("/api/v1/inventory/summary", headers=self.h_admin).json()
        med_before = next(i for i in inv_before["items"] if i["medicine_id"] == rec["medicine_id"])
        hosp_total_before = med_before["total_quantity"]
        donor_batch_before = next(b for b in med_before["batches"] if b["id"] == leg["batch_id"])
        donor_qty_before = donor_batch_before["quantity_on_hand"]

        # 4. REQUESTED
        req_qty = leg["recommended_allocation_units"]
        approve_qty = max(2, req_qty - 2)  # Partial fulfilment!
        created = self.client.post(
            "/api/v1/intra-hospital/transfers",
            headers=self.h_admin,
            json={
                "medicine_id": rec["medicine_id"],
                "source_department_id": leg["source_department_id"],
                "destination_department_id": rec["destination_department_id"],
                "batch_id": leg["batch_id"],
                "quantity_requested": req_qty,
                "reason": "Fulfil predicted shortage via intra-hospital FEFO surplus",
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        tr = created.json()
        tr_id = tr["id"]
        self.assertEqual(tr["status"], "REQUESTED")
        self.assertEqual(tr["quantity_reserved"], 0)

        # 5. APPROVED (Partial Fulfilment + Stock Reservation)
        approved = self.client.post(
            f"/api/v1/intra-hospital/transfers/{tr_id}/approve",
            headers=self.h_admin,
            json={"quantity_approved": approve_qty, "note": "Approved partial fulfilment"},
        )
        self.assertEqual(approved.status_code, 200, approved.text)
        app_body = approved.json()
        self.assertEqual(app_body["transfer"]["status"], "APPROVED")
        self.assertEqual(app_body["transfer"]["quantity_approved"], approve_qty)
        self.assertEqual(app_body["transfer"]["quantity_reserved"], approve_qty)
        # Donor MUST NOT experience a new shortage!
        self.assertFalse(app_body["forecast_impact"]["donor_stockout_within_horizon"])

        # 6. Double-allocation prevention: requesting remaining full batch/surplus again must fail
        double_alloc = self.client.post(
            "/api/v1/intra-hospital/transfers",
            headers=self.h_admin,
            json={
                "medicine_id": rec["medicine_id"],
                "source_department_id": leg["source_department_id"],
                "destination_department_id": rec["destination_department_id"],
                "batch_id": leg["batch_id"],
                "quantity_requested": prot["transferable_surplus"],
                "reason": "Attempt double allocation of reserved stock",
            },
        )
        self.assertIn(double_alloc.status_code, (400, 409), double_alloc.text)

        # 7. DISPATCHED (Deducts donor batch stock & releases reservation)
        dispatched = self.client.post(
            f"/api/v1/intra-hospital/transfers/{tr_id}/dispatch",
            headers=self.h_admin,
            json={"note": "Courier picked up from donor department"},
        )
        self.assertEqual(dispatched.status_code, 200, dispatched.text)
        disp_body = dispatched.json()
        self.assertEqual(disp_body["transfer"]["status"], "DISPATCHED")
        self.assertEqual(disp_body["transfer"]["quantity_reserved"], 0)
        self.assertEqual(disp_body["transfer"]["quantity_dispatched"], approve_qty)
        self.assertFalse(disp_body["forecast_impact"]["donor_stockout_within_horizon"])

        # Verify donor batch deducted accurately in SQLite
        inv_mid = self.client.get("/api/v1/inventory/summary", headers=self.h_admin).json()
        med_mid = next(i for i in inv_mid["items"] if i["medicine_id"] == rec["medicine_id"])
        donor_batch_mid = next(b for b in med_mid["batches"] if b["id"] == leg["batch_id"])
        self.assertEqual(donor_batch_mid["quantity_on_hand"], donor_qty_before - approve_qty)

        # 8. RECEIVED (Credits recipient department preserving exact expiry date; conserves hospital total!)
        received = self.client.post(
            f"/api/v1/intra-hospital/transfers/{tr_id}/receive",
            headers=self.h_admin,
            json={"quantity_received": approve_qty, "note": "Verified expiry & cold-chain on arrival"},
        )
        self.assertEqual(received.status_code, 200, received.text)
        recv_body = received.json()
        self.assertEqual(recv_body["transfer"]["status"], "RECEIVED")
        self.assertIsNotNone(recv_body["transfer"]["recipient_batch_id"])
        # Donor still MUST NOT have a shortage under planning assumptions!
        self.assertFalse(recv_body["forecast_impact"]["donor_stockout_within_horizon"])

        # Hospital total conserved (donor -N, recipient +N => net 0 change, zero duplication!)
        inv_after = self.client.get("/api/v1/inventory/summary", headers=self.h_admin).json()
        med_after = next(i for i in inv_after["items"] if i["medicine_id"] == rec["medicine_id"])
        self.assertEqual(med_after["total_quantity"], hosp_total_before)
        recip_batch = next(
            b for b in med_after["batches"] if b["id"] == recv_body["transfer"]["recipient_batch_id"]
        )
        self.assertEqual(recip_batch["expiry_date"], leg["expiry_date"])
        self.assertEqual(recip_batch["quantity_on_hand"], approve_qty)

        # 9. COMPLETED (Full status history & audit trail)
        completed = self.client.post(
            f"/api/v1/intra-hospital/transfers/{tr_id}/complete",
            headers=self.h_admin,
            json={"note": "Transfer closed"},
        )
        self.assertEqual(completed.status_code, 200, completed.text)
        comp_tr = completed.json()["transfer"]
        self.assertEqual(comp_tr["status"], "COMPLETED")
        statuses = [ev["status"] for ev in comp_tr["status_history"]]
        self.assertEqual(statuses, ["REQUESTED", "APPROVED", "DISPATCHED", "RECEIVED", "COMPLETED"])

    def test_split_fulfilment_and_rejection_workflow(self) -> None:
        dash = self.client.get("/api/v1/intra-hospital/transfers", headers=self.h_admin).json()
        split_rec = next((r for r in dash["recommendations"] if len(r["donors"]) >= 2), None)
        if split_rec is None:
            # Verify split endpoint works with at least 1 valid leg if no multi-donor rec currently remains
            rec = dash["recommendations"][0]
            legs = [
                {
                    "source_department_id": rec["donors"][0]["source_department_id"],
                    "batch_id": rec["donors"][0]["batch_id"],
                    "quantity_requested": max(1, rec["donors"][0]["recommended_allocation_units"] // 2),
                }
            ]
            target_rec = rec
        else:
            legs = [
                {
                    "source_department_id": d["source_department_id"],
                    "batch_id": d["batch_id"],
                    "quantity_requested": max(1, min(3, d["recommended_allocation_units"])),
                }
                for d in split_rec["donors"][:2]
            ]
            target_rec = split_rec

        split_res = self.client.post(
            "/api/v1/intra-hospital/transfers/split",
            headers=self.h_admin,
            json={
                "medicine_id": target_rec["medicine_id"],
                "destination_department_id": target_rec["destination_department_id"],
                "allocations": legs,
                "reason": "Multi-department split fulfilment test",
            },
        )
        self.assertEqual(split_res.status_code, 201, split_res.text)
        created_legs = split_res.json()
        self.assertEqual(len(created_legs), len(legs))
        group_id = created_legs[0]["parent_request_group"]
        self.assertIsNotNone(group_id)
        self.assertTrue(all(x["parent_request_group"] == group_id for x in created_legs))

        # Test approval then rejection releasing reservation cleanly
        first_id = created_legs[0]["id"]
        app = self.client.post(
            f"/api/v1/intra-hospital/transfers/{first_id}/approve",
            headers=self.h_admin,
            json={},
        )
        self.assertEqual(app.status_code, 200, app.text)
        self.assertGreater(app.json()["transfer"]["quantity_reserved"], 0)

        rej = self.client.post(
            f"/api/v1/intra-hospital/transfers/{first_id}/reject",
            headers=self.h_admin,
            json={"rejection_reason": "Cancelled after ward schedule update"},
        )
        self.assertEqual(rej.status_code, 200, rej.text)
        self.assertEqual(rej.json()["transfer"]["status"], "REJECTED")
        self.assertEqual(rej.json()["transfer"]["quantity_reserved"], 0)

    def test_near_expiry_batch_blocked_when_recipient_cannot_safely_consume(self) -> None:
        # Create a short-dated donor batch (expires in 4 days -> safe window = 2 days)
        # with quantity far above what recipient can consume in 2 days; verify engine blocks unsafe quantity.
        dash = self.client.get("/api/v1/intra-hospital/transfers", headers=self.h_admin).json()
        rec = dash["recommendations"][0]
        donor_leg = rec["donors"][0]
        sups = self.client.get("/api/v1/suppliers", headers=self.h_admin).json()
        today = date.today()

        short_batch = self.client.post(
            "/api/v1/inventory/batches",
            headers=self.h_admin,
            json={
                "department_id": donor_leg["source_department_id"],
                "medicine_id": rec["medicine_id"],
                "supplier_id": sups[0]["id"],
                "batch_number": "TEST-SHORT-EXP-SAFE",
                "quantity_on_hand": 250,
                "unit_cost_usd": 20.0,
                "manufactured_date": (today - timedelta(days=90)).isoformat(),
                "expiry_date": (today + timedelta(days=4)).isoformat(),
            },
        )
        self.assertEqual(short_batch.status_code, 201, short_batch.text)
        short_id = short_batch.json()["id"]

        # Requesting 200 units from a 4-day-expiry batch exceeds recipient's 2-day safe consumption cap
        unsafe_req = self.client.post(
            "/api/v1/intra-hospital/transfers",
            headers=self.h_admin,
            json={
                "medicine_id": rec["medicine_id"],
                "source_department_id": donor_leg["source_department_id"],
                "destination_department_id": rec["destination_department_id"],
                "batch_id": short_id,
                "quantity_requested": 200,
                "reason": "Attempt unsafe near-expiry transfer exceeding consumption window",
            },
        )
        self.assertEqual(unsafe_req.status_code, 400, unsafe_req.text)
        self.assertIn("Near-expiry safety check failed", unsafe_req.text)

        # Clean up test batch
        del_res = self.client.delete(f"/api/v1/inventory/batches/{short_id}", headers=self.h_admin)
        self.assertEqual(del_res.status_code, 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
