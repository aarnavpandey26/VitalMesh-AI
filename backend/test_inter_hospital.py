"""Comprehensive tests for Phase 6: Smart Inter-Hospital Medicine Exchange, Network & Transfer Workflow."""

import unittest

from fastapi.testclient import TestClient

from app.main import app


class TestInterHospitalExchange(unittest.TestCase):
    def setUp(self) -> None:
        self.client_cm = TestClient(app)
        self.client = self.client_cm.__enter__()
        self.accounts = self.client.get("/api/v1/auth/demo-accounts").json()

    def tearDown(self) -> None:
        self.client_cm.__exit__(None, None, None)

    def _headers_for_hospital(self, hosp_code: str, role: str | None = None) -> dict[str, str]:
        candidates = [
            a
            for a in self.accounts
            if a["hospital"]["code"] == hosp_code
            and a["role"] != "NETWORK_ADMIN"
            and (role is None or a["role"] == role)
        ]
        # Prefer HOSPITAL_ADMIN or PHARMACY_DIRECTOR (has transfers:write) unless role explicitly specified
        if role is None:
            candidates.sort(
                key=lambda a: 0
                if a["role"] == "HOSPITAL_ADMIN"
                else (1 if a["role"] == "PHARMACY_DIRECTOR" else 2)
            )
        acct = candidates[0]
        # If hospital only has CLINICAL_VIEWER (e.g. HOSP-06), use NETWORK_ADMIN scoped to that hospital
        if role is None and acct["role"] == "CLINICAL_VIEWER":
            net = next(a for a in self.accounts if a["role"] == "NETWORK_ADMIN")
            s = self.client.post(
                "/api/v1/auth/switch",
                json={"user_id": net["id"], "target_hospital_id": acct["hospital"]["id"]},
            ).json()
        else:
            s = self.client.post("/api/v1/auth/switch", json={"user_id": acct["id"]}).json()
        return {"Authorization": f"Bearer {s['access_token']}"}

    def test_hospital_network_privacy_and_filters(self) -> None:
        h1 = self._headers_for_hospital("HOSP-01", "HOSPITAL_ADMIN")
        res = self.client.get("/api/v1/network/hospitals", headers=h1)
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["total_hospitals"], 6)
        self.assertEqual(len(body["nodes"]), 6)

        # Verify privacy: external peer payloads expose ONLY shareable transferable surplus (no private totals/shortages)
        for node in body["nodes"]:
            self.assertNotIn("total_units_on_hand", node)
            self.assertNotIn("low_or_critical_batches", node)
            self.assertNotIn("inventory_value_usd", node)
            self.assertIn("total_shareable_surplus_units", node)
            self.assertIn("reliability_score_pct", node)
            self.assertIn("freshness_label", node)
            self.assertIn("ambient_transport_cost_usd", node)
            self.assertIn("cold_chain_transport_cost_usd", node)

        # Filter by cold-chain only & max distance
        cold = self.client.get("/api/v1/network/hospitals?cold_chain_only=true", headers=h1).json()
        self.assertTrue(all(n["is_cold_chain_hub"] for n in cold["nodes"]))
        near = self.client.get("/api/v1/network/hospitals?max_distance_km=80", headers=h1).json()
        self.assertTrue(all(n["distance_from_active_km"] <= 80.0 for n in near["nodes"]))

    def test_medicine_exchange_internal_first_explanations_and_full_cross_hospital_workflow(self) -> None:
        h1 = self._headers_for_hospital("HOSP-01", "HOSPITAL_ADMIN")
        h1_viewer = self._headers_for_hospital("HOSP-01", "CLINICAL_VIEWER")

        # RBAC: CLINICAL_VIEWER blocked from transfers read/write
        self.assertEqual(self.client.get("/api/v1/transfers", headers=h1_viewer).status_code, 403)

        # Fetch Smart Medicine Exchange recommendations
        ex_res = self.client.get("/api/v1/network/exchange", headers=h1)
        self.assertEqual(ex_res.status_code, 200, ex_res.text)
        ex = ex_res.json()
        self.assertGreater(len(ex["plans"]), 0)

        # Find a plan with an eligible external donor having allocated_units >= 4
        plan = next(
            (
                p
                for p in ex["plans"]
                if p["unresolved_external_deficit_units"] > 0
                and len(p["selected_donors"]) > 0
                and p["selected_donors"][0]["allocated_units"] >= 4
            ),
            None,
        )
        self.assertIsNotNone(plan, "Expected at least one unresolved shortage matched to an external donor")
        donor = plan["selected_donors"][0]
        donor_code = donor["source_hospital_code"]
        h_donor = self._headers_for_hospital(donor_code)

        # Verify explanations exist for both selected and rejected peers
        self.assertTrue(len(donor["selection_reason"]) > 5)
        self.assertGreater(len(plan["rejected_donors"]), 0)

        # Cold-chain check: verify cold-chain plan rejects non-cold-chain hospitals with COLD_CHAIN_INCOMPATIBLE
        cold_plan = next((p for p in ex["plans"] if p["cold_chain_required"]), None)
        if cold_plan:
            cold_reasons = {r["reason_code"] for r in cold_plan["rejected_donors"]}
            self.assertIn("COLD_CHAIN_INCOMPATIBLE", cold_reasons)

        # 1. HOSP-01 creates inter-hospital transfer request (proposal requiring human approval)
        req_qty = donor["allocated_units"]
        approve_qty = max(2, req_qty - 2)  # Partial approval test!
        created = self.client.post(
            "/api/v1/transfers",
            headers=h1,
            json={
                "source_hospital_id": donor["source_hospital_id"],
                "medicine_id": plan["medicine_id"],
                "batch_id": donor["batch_id"],
                "quantity_requested": req_qty,
                "urgency": "URGENT",
                "reason": "Cover unresolved shortage after exhausting internal redistribution",
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        tr = created.json()
        tr_id = tr["id"]
        self.assertEqual(tr["status"], "REQUESTED")
        self.assertEqual(tr["quantity_reserved"], 0)
        self.assertFalse(tr["can_approve_or_dispatch"])
        self.assertTrue(tr["can_receive_or_complete"])

        # 2. Hospital-scoped authorization: requester HOSP-01 CANNOT approve donor's stock -> 403!
        bad_approve = self.client.post(
            f"/api/v1/transfers/{tr_id}/approve",
            headers=h1,
            json={"quantity_approved": approve_qty},
        )
        self.assertEqual(bad_approve.status_code, 403, bad_approve.text)

        # Snapshot inventory at both hospitals before approval/dispatch/receipt
        inv_donor_before = self.client.get("/api/v1/inventory/summary", headers=h_donor).json()
        med_donor_before = next(i for i in inv_donor_before["items"] if i["medicine_id"] == plan["medicine_id"])
        donor_total_before = med_donor_before["total_quantity"]

        inv_recip_before = self.client.get("/api/v1/inventory/summary", headers=h1).json()
        med_recip_before = next(i for i in inv_recip_before["items"] if i["medicine_id"] == plan["medicine_id"])
        recip_total_before = med_recip_before["total_quantity"]

        # 3. Donor hospital approves (partial fulfilment) & reserves stock atomically
        approved = self.client.post(
            f"/api/v1/transfers/{tr_id}/approve",
            headers=h_donor,
            json={"quantity_approved": approve_qty, "note": "Donor approved partial fulfilment"},
        )
        self.assertEqual(approved.status_code, 200, approved.text)
        app_body = approved.json()
        self.assertEqual(app_body["transfer"]["status"], "APPROVED")
        self.assertEqual(app_body["transfer"]["quantity_approved"], approve_qty)
        self.assertEqual(app_body["transfer"]["quantity_reserved"], approve_qty)
        self.assertFalse(app_body["forecast_impact"]["source_stockout_within_horizon"])

        # 4. Double-allocation prevention: requesting donor's entire original transferable surplus must fail!
        double_req = self.client.post(
            "/api/v1/transfers",
            headers=h1,
            json={
                "source_hospital_id": donor["source_hospital_id"],
                "medicine_id": plan["medicine_id"],
                "batch_id": donor["batch_id"],
                "quantity_requested": donor["transferable_surplus_units"],
                "urgency": "URGENT",
                "reason": "Attempt double allocation of reserved external batch",
            },
        )
        self.assertIn(double_req.status_code, (400, 409), double_req.text)

        # 5. Donor dispatches -> deducts donor stock & releases reservation
        dispatched = self.client.post(
            f"/api/v1/transfers/{tr_id}/dispatch",
            headers=h_donor,
            json={"note": "Dispatched via simulated medical courier"},
        )
        self.assertEqual(dispatched.status_code, 200, dispatched.text)
        disp_body = dispatched.json()
        self.assertEqual(disp_body["transfer"]["status"], "DISPATCHED")
        self.assertEqual(disp_body["transfer"]["quantity_reserved"], 0)
        self.assertEqual(disp_body["transfer"]["quantity_dispatched"], approve_qty)

        # Hospital-scoped authorization: donor CANNOT mark received -> 403!
        bad_recv = self.client.post(
            f"/api/v1/transfers/{tr_id}/receive",
            headers=h_donor,
            json={"quantity_received": approve_qty},
        )
        self.assertEqual(bad_recv.status_code, 403, bad_recv.text)

        # 6. Recipient HOSP-01 confirms receipt -> credits recipient inventory preserving expiry
        received = self.client.post(
            f"/api/v1/transfers/{tr_id}/receive",
            headers=h1,
            json={"quantity_received": approve_qty, "note": "Cold-chain & lot verified on arrival"},
        )
        self.assertEqual(received.status_code, 200, received.text)
        recv_body = received.json()
        self.assertEqual(recv_body["transfer"]["status"], "RECEIVED")
        self.assertIsNotNone(recv_body["transfer"]["recipient_batch_id"])

        # Verify atomic inventory conservation across both hospitals
        inv_donor_after = self.client.get("/api/v1/inventory/summary", headers=h_donor).json()
        med_donor_after = next(i for i in inv_donor_after["items"] if i["medicine_id"] == plan["medicine_id"])
        inv_recip_after = self.client.get("/api/v1/inventory/summary", headers=h1).json()
        med_recip_after = next(i for i in inv_recip_after["items"] if i["medicine_id"] == plan["medicine_id"])

        self.assertEqual(med_donor_after["total_quantity"], donor_total_before - approve_qty)
        self.assertEqual(med_recip_after["total_quantity"], recip_total_before + approve_qty)

        # 7. Recipient completes transfer -> full 5-stage status history
        completed = self.client.post(
            f"/api/v1/transfers/{tr_id}/complete",
            headers=h1,
            json={"note": "Closed out"},
        )
        self.assertEqual(completed.status_code, 200, completed.text)
        comp_tr = completed.json()["transfer"]
        self.assertEqual(comp_tr["status"], "COMPLETED")
        self.assertEqual(
            [ev["status"] for ev in comp_tr["status_history"]],
            ["REQUESTED", "APPROVED", "DISPATCHED", "RECEIVED", "COMPLETED"],
        )

    def test_rejection_triggers_automatic_rematch_excluding_rejected_donor(self) -> None:
        h1 = self._headers_for_hospital("HOSP-01", "HOSPITAL_ADMIN")
        ex = self.client.get("/api/v1/network/exchange", headers=h1).json()

        # Find a plan with an eligible donor (ideally where at least 2 donors exist across selected + higher-ranked backup)
        plan = next(
            (
                p
                for p in ex["plans"]
                if len(p["selected_donors"]) >= 1
                and (
                    len(p["selected_donors"]) >= 2
                    or any(r["reason_code"] == "HIGHER_RANKED_DONOR_SUFFICIENT" for r in p["rejected_donors"])
                )
            ),
            None,
        )
        self.assertIsNotNone(plan, "Expected a plan with at least 1 backup eligible donor for rematch test")
        first_donor = plan["selected_donors"][0]
        h_donor = self._headers_for_hospital(first_donor["source_hospital_code"])

        # Request small qty from first donor
        req = self.client.post(
            "/api/v1/transfers",
            headers=h1,
            json={
                "source_hospital_id": first_donor["source_hospital_id"],
                "medicine_id": plan["medicine_id"],
                "batch_id": first_donor["batch_id"],
                "quantity_requested": max(2, min(8, first_donor["allocated_units"])),
                "urgency": "URGENT",
                "reason": "Test rejection and automatic rematch workflow",
            },
        )
        self.assertEqual(req.status_code, 201, req.text)
        tr_id = req.json()["id"]

        # First donor rejects -> backend automatically computes rematch_plan excluding first_donor!
        rej = self.client.post(
            f"/api/v1/transfers/{tr_id}/reject",
            headers=h_donor,
            json={"rejection_reason": "Unexpected local surgical caseload surge"},
        )
        self.assertEqual(rej.status_code, 200, rej.text)
        rej_body = rej.json()
        self.assertEqual(rej_body["transfer"]["status"], "REJECTED")
        rematch = rej_body["rematch_plan"]
        self.assertIsNotNone(rematch)
        # Rejected donor MUST NOT appear in rematch selected_donors and MUST be explained as PREVIOUSLY_REJECTED
        self.assertTrue(
            all(d["source_hospital_id"] != first_donor["source_hospital_id"] for d in rematch["selected_donors"])
        )
        self.assertTrue(
            any(
                r["hospital_id"] == first_donor["source_hospital_id"]
                and r["reason_code"] == "PREVIOUSLY_REJECTED"
                for r in rematch["rejected_donors"]
            )
        )

        # Requester approves submitting the automatic rematch proposal -> creates linked replacement request
        if rematch["selected_donors"]:
            rematched = self.client.post(f"/api/v1/transfers/{tr_id}/rematch", headers=h1)
            self.assertEqual(rematched.status_code, 201, rematched.text)
            new_legs = rematched.json()
            self.assertGreater(len(new_legs), 0)
            self.assertEqual(new_legs[0]["rematch_parent_id"], tr_id)
            self.assertNotEqual(new_legs[0]["source_hospital_id"], first_donor["source_hospital_id"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
