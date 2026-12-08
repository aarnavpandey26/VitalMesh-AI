"""Live end-to-end verification of ALL VitalMesh AI pages against running frontend (5173) and backend (8000)."""

import httpx

FRONTEND_URL = "http://127.0.0.1:5173"
BACKEND_URL = "http://127.0.0.1:8000"


def main() -> None:
    with httpx.Client(timeout=30.0) as client:
        # 1. Frontend HTML & SPA routes reachable
        fe = client.get(FRONTEND_URL)
        assert fe.status_code == 200 and "VitalMesh AI" in fe.text

        # 2. Backend health & CORS
        health = client.get(f"{BACKEND_URL}/health", headers={"Origin": FRONTEND_URL})
        assert health.status_code == 200
        assert health.headers.get("access-control-allow-origin") == FRONTEND_URL

        # 3. Authenticate HOSP-01 Admin
        accts = client.get(f"{BACKEND_URL}/api/v1/auth/demo-accounts").json()
        h1_admin = next(a for a in accts if a["hospital"]["code"] == "HOSP-01" and a["role"] == "HOSPITAL_ADMIN")
        s1 = client.post(f"{BACKEND_URL}/api/v1/auth/switch", json={"user_id": h1_admin["id"]}).json()
        h1 = {"Authorization": f"Bearer {s1['access_token']}", "Origin": FRONTEND_URL}

        # 4. Verify every single page's live API endpoint
        ov = client.get(f"{BACKEND_URL}/api/v1/dashboard/overview", headers=h1)
        inv = client.get(f"{BACKEND_URL}/api/v1/inventory/summary", headers=h1)
        depts = client.get(f"{BACKEND_URL}/api/v1/hospitals/current", headers=h1)
        matrix = client.get(f"{BACKEND_URL}/api/v1/hospitals/current/availability-matrix", headers=h1)
        intra = client.get(f"{BACKEND_URL}/api/v1/intra-hospital/transfers", headers=h1)
        fc = client.get(f"{BACKEND_URL}/api/v1/intelligence/forecasts?horizon_days=30", headers=h1)
        er = client.get(f"{BACKEND_URL}/api/v1/intelligence/expiry-rescue", headers=h1)
        pos = client.get(f"{BACKEND_URL}/api/v1/purchase-orders", headers=h1)
        proc_plan = client.get(f"{BACKEND_URL}/api/v1/procurement/plan?horizon_days=30", headers=h1)
        proc_csv = client.get(f"{BACKEND_URL}/api/v1/procurement/export.csv?export_type=recommendations", headers=h1)
        sups = client.get(f"{BACKEND_URL}/api/v1/suppliers", headers=h1)
        net = client.get(f"{BACKEND_URL}/api/v1/network/hospitals", headers=h1)
        ex = client.get(f"{BACKEND_URL}/api/v1/network/exchange", headers=h1)
        tr_in = client.get(f"{BACKEND_URL}/api/v1/transfers?direction=INCOMING", headers=h1)
        tr_out = client.get(f"{BACKEND_URL}/api/v1/transfers?direction=OUTGOING", headers=h1)
        an = client.get(f"{BACKEND_URL}/api/v1/analytics/impact", headers=h1)
        cop_sug = client.get(f"{BACKEND_URL}/api/v1/copilot/suggestions?current_page=/forecasts", headers=h1)
        cop_chat = client.post(
            f"{BACKEND_URL}/api/v1/copilot/chat",
            headers=h1,
            json={"message": "Which medicines are running out this week?", "current_page": "/forecasts"},
        )
        sim = client.post(
            f"{BACKEND_URL}/api/v1/intelligence/simulate",
            headers=h1,
            json={
                "demand_increase_pct": 80,
                "supplier_delay_days": 5,
                "unavailable_donor_hospital_ids": [2],
                "simulate_transfer_rejection": False,
                "horizon_days": 30,
            },
        )

        for name, resp in [
            ("overview", ov),
            ("inventory", inv),
            ("departments", depts),
            ("matrix", matrix),
            ("internal-transfers", intra),
            ("forecasts", fc),
            ("expiry-rescue", er),
            ("purchase-orders", pos),
            ("procurement-plan", proc_plan),
            ("procurement-csv", proc_csv),
            ("suppliers", sups),
            ("hospital-network", net),
            ("medicine-exchange", ex),
            ("transfers-incoming", tr_in),
            ("transfers-outgoing", tr_out),
            ("analytics", an),
            ("copilot-suggestions", cop_sug),
            ("copilot-chat", cop_chat),
            ("what-if-simulator", sim),
        ]:
            assert resp.status_code == 200, f"{name} returned {resp.status_code}: {resp.text}"

        net_json = net.json()
        ex_json = ex.json()
        er_json = er.json()
        proc_json = proc_plan.json()
        in_json = tr_in.json()
        out_json = tr_out.json()

        # Verify privacy on Hospital Network
        for node in net_json["nodes"]:
            assert "total_shareable_surplus_units" in node
            assert "total_units_on_hand" not in node

        # Verify Phase 7 Expiry Rescue structure
        assert er_json["batches_at_risk"] > 0
        assert len(er_json["department_breakdown"]) == 6
        assert len(er_json["expiry_timeline"]) >= 5
        assert er_json["total_recoverable_units"] == (
            er_json["internal_recoverable_units"] + er_json["external_recoverable_units"]
        )

        # Verify Phase 8 Procurement Planning structure
        assert len(proc_json["supplier_scorecards"]) == 8
        assert "recommended_order_qty" in proc_csv.text
        ps = proc_json["summary"]

        # Verify Phase 9 Copilot grounded response
        cop_json = cop_chat.json()
        assert cop_json["hospital_code"] == "HOSP-01"
        assert len(cop_json["data_sources"]) >= 1
        assert cop_json["data_sources"][0]["tool_name"] == "get_stockout_predictions"

        # Verify Phase 10 Simulator, Data Freshness & Impact Analytics
        sim_json = sim.json()
        ov_json = ov.json()
        an_json = an.json()
        assert sim_json["outcome_classification"] == "SIMULATED"
        assert sim_json["live_inventory_modified"] is False
        assert "data_freshness" in ov_json
        assert len(an_json["department_performance"]) == 6

        print(
            "ALL 11 PAGES + COPILOT + PHASE 10 VERIFIED LIVE AGAINST BACKEND:\n"
            f"  Phase 10 Simulator (+80% demand, +5d delay): baseline={sim_json['baseline']['stockouts_predicted']} -> "
            f"no_action={sim_json['simulated_no_intervention']['stockouts_predicted']} -> "
            f"with_vitalmesh={sim_json['simulated_with_intervention']['stockouts_predicted']} stockouts "
            f"(covered {sim_json['units_covered_by_intervention']} u, live_modified={sim_json['live_inventory_modified']})\n"
            f"  Phase 10 Overview Freshness: {ov_json['data_freshness']['freshness_status']} "
            f"(conf {ov_json['data_freshness']['avg_forecast_confidence_pct']}%) | "
            f"Impact Measured Redistributed: {an_json['total_units_redistributed']} u | "
            f"Est. Expiry Rescuable: {an_json['units_rescued_from_expiry']} u\n"
            f"  AI Copilot (Phase 9): engine={cop_json['engine']} | tool={cop_json['data_sources'][0]['tool_name']} | "
            f"tables={len(cop_json['tables'])} | suggestions={len(cop_sug.json()['suggestions'])}\n"
            f"  Procurement Plan (Phase 8): {ps['recommendations_count']} recs ({ps['urgent_recommendations_count']} urgent, "
            f"{ps['parallel_urgent_count']} parallel urgent) | Total Units: {ps['total_recommended_units']} u | "
            f"Est. Budget: ${ps['estimated_total_budget_usd']:.2f} | "
            f"Covered before buying: {ps['covered_by_redistribution_count']} transfers + {ps['covered_by_incoming_count']} incoming | "
            f"POs: {ps['draft_pos_count']} draft, {ps['confirmed_incoming_pos_count']} active, {ps['received_pos_count']} received | "
            f"Avg Supplier Score: {ps['avg_supplier_reliability_score']}/100\n"
            f"  Expiry Rescue (Phase 7): {er_json['batches_at_risk']} lots flagged | "
            f"Predicted Risk: {er_json['total_predicted_units_at_risk']} u (${er_json['total_predicted_value_at_risk_usd']:.2f}) | "
            f"Actual Expired: {er_json['total_actual_expired_units']} u (${er_json['total_actual_wastage_value_usd']:.2f}) | "
            f"Recoverable: {er_json['total_recoverable_units']} u "
            f"({er_json['internal_recoverable_units']} internal, {er_json['external_recoverable_units']} external) | "
            f"Risks: {er_json['risk_counts']}\n"
            f"  Hospital Network: {net_json['total_hospitals']} hospitals, "
            f"{net_json['total_network_shareable_units']} shareable surplus units, "
            f"{net_json['cold_chain_hubs']} cold-chain hubs\n"
            f"  Medicine Exchange: {ex_json['unresolved_shortages_count']} unresolved shortages, "
            f"{ex_json['internally_resolvable_first_count']} resolvable internally first, "
            f"{ex_json['external_matched_plans_count']} external matched plans "
            f"({ex_json['split_fulfilment_plans_count']} split plans, {ex_json['total_external_coverable_units']} u coverable)\n"
            f"  Transfer Requests: {len(in_json)} incoming (donor action), {len(out_json)} outgoing (recipient action)"
        )


if __name__ == "__main__":
    main()
