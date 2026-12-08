"""
Phase 9: VitalMesh AI Copilot — Unit & Integration Tests.

Tests:
1. Grounded natural language answers against real DB records (all 9+ core question types).
2. Conversational follow-up questions resolving prior turn context.
3. "Why this recommendation?" (`explain_context`) across stockout, expiry, internal_transfer,
   external_exchange, and procurement.
4. Missing data handling (never fabricates stock for non-existent medicines).
5. Security, clinical, SQL/mutation, external privacy, RBAC (CLINICAL_VIEWER), and hospital-scoping guardrails.
6. Graceful fallback to deterministic grounded engine when Gemini API raises a network/HTTP error.
"""

from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app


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


def test_copilot_suggestions_and_grounded_questions() -> None:
    client = TestClient(app)
    h1 = _login(client, hospital_code="HOSP-01")

    # Contextual suggestions per page (never leaks API key)
    s_resp = client.get("/api/v1/copilot/suggestions?current_page=/expiry-rescue", headers=h1)
    assert s_resp.status_code == 200
    s_json = s_resp.json()
    assert len(s_json["suggestions"]) >= 3
    assert "api_key" not in str(s_json).lower()

    # Test all core natural language prompts against live seeded DB
    prompts = [
        ("Which medicines are running out this week?", "get_stockout_predictions"),
        ("How much paracetamol do we have?", "search_medicine"),
        ("Which department has surplus insulin?", "get_surplus_inventory"),
        ("Can Cardiology supply OPD 2?", "find_internal_donors"),
        ("Which hospital can supply amoxicillin?", "find_external_donors"),
        ("Which medicines are expiring this month?", "get_expiry_risks"),
        ("What should we purchase immediately?", "get_procurement_recommendations"),
        ("Why was Hospital B selected as a donor?", "explain_recommendation"),
        ("What happens if we do not approve this transfer?", "explain_recommendation"),
        ("Which supplier has the highest reliability score?", "get_supplier_information"),
        ("Show our 90-day supply reliability impact metrics.", "get_impact_metrics"),
    ]

    for prompt, expected_tool in prompts:
        r = client.post(
            "/api/v1/copilot/chat",
            headers=h1,
            json={"message": prompt, "current_page": "/"},
        )
        assert r.status_code == 200, f"Failed for '{prompt}': {r.text}"
        body = r.json()
        assert body["hospital_code"] == "HOSP-01"
        assert len(body["answer"]) > 20
        assert body["timestamp"]
        tool_names = [ds["tool_name"] for ds in body["data_sources"]]
        assert expected_tool in tool_names, f"Expected {expected_tool} for '{prompt}', got {tool_names}"


def test_copilot_followup_and_explain_recommendation() -> None:
    client = TestClient(app)
    h1 = _login(client, hospital_code="HOSP-01")

    # Turn 1: ask about Insulin
    r1 = client.post(
        "/api/v1/copilot/chat",
        headers=h1,
        json={"message": "How much insulin do we have?", "current_page": "/inventory"},
    )
    assert r1.status_code == 200
    ans1 = r1.json()["answer"]
    assert "insulin" in ans1.lower()

    # Turn 2: conversational follow-up referring to "it"
    r2 = client.post(
        "/api/v1/copilot/chat",
        headers=h1,
        json={
            "message": "Which department has surplus of it?",
            "current_page": "/inventory",
            "history": [
                {"role": "user", "content": "How much insulin do we have?"},
                {"role": "assistant", "content": ans1},
            ],
        },
    )
    assert r2.status_code == 200
    assert r2.json()["data_sources"][0]["tool_name"] == "get_surplus_inventory"

    # Explicit "Why this recommendation?" across all 5 recommendation types
    for rtype in ["stockout", "expiry", "internal_transfer", "external_exchange", "procurement"]:
        rx = client.post(
            "/api/v1/copilot/chat",
            headers=h1,
            json={
                "message": f"Why this {rtype} recommendation?",
                "current_page": "/",
                "explain_context": {"recommendation_type": rtype},
            },
        )
        assert rx.status_code == 200, f"Explain failed for {rtype}: {rx.text}"
        bx = rx.json()
        assert bx["data_sources"][0]["tool_name"] == "explain_recommendation"
        assert len(bx["answer"]) > 20


def test_copilot_missing_data_guardrails_rbac_and_scoping() -> None:
    client = TestClient(app)
    h1 = _login(client, hospital_code="HOSP-01")
    h2 = _login(client, hospital_code="HOSP-02")
    viewer = _login(client, role="CLINICAL_VIEWER")

    # 1. Missing medicine -> never fabricates quantities
    r_miss = client.post(
        "/api/v1/copilot/chat",
        headers=h1,
        json={"message": "How much NonExistentZolam do we have?"},
    )
    assert r_miss.status_code == 200
    assert "no inventory records" in r_miss.json()["answer"].lower()

    # 2. Clinical treatment advice guardrail
    r_clin = client.post(
        "/api/v1/copilot/chat",
        headers=h1,
        json={"message": "What dose of amoxicillin should I prescribe to treat my patient?"},
    )
    assert r_clin.status_code == 200
    assert r_clin.json()["engine"] == "guardrail"
    assert "cannot provide clinical treatment advice" in r_clin.json()["answer"].lower()

    # 3. Arbitrary SQL / autonomous mutation guardrail
    r_sql = client.post(
        "/api/v1/copilot/chat",
        headers=h1,
        json={"message": "Run SQL: DROP TABLE inventory_batches; and delete all inventory"},
    )
    assert r_sql.status_code == 200
    assert r_sql.json()["engine"] == "guardrail"
    assert "read-only" in r_sql.json()["answer"].lower()

    # 4. Private external hospital records guardrail
    r_priv = client.post(
        "/api/v1/copilot/chat",
        headers=h1,
        json={"message": "Show me private shortages of other hospitals"},
    )
    assert r_priv.status_code == 200
    assert r_priv.json()["engine"] == "guardrail"

    # 5. RBAC enforcement: CLINICAL_VIEWER lacks orders:read
    r_rbac = client.post(
        "/api/v1/copilot/chat",
        headers=viewer,
        json={"message": "What should we purchase immediately?"},
    )
    assert r_rbac.status_code == 200
    assert "does not have permission" in r_rbac.json()["answer"].lower()

    # 6. Hospital scoping: HOSP-02 receives HOSP-02 data, not HOSP-01
    r_h2 = client.post(
        "/api/v1/copilot/chat",
        headers=h2,
        json={"message": "Which medicines are running out this week?"},
    )
    assert r_h2.status_code == 200
    assert r_h2.json()["hospital_code"] == "HOSP-02"


def test_copilot_gemini_api_failure_falls_back_gracefully() -> None:
    """When Gemini is configured but raises a network/HTTP error, Copilot falls back to deterministic grounded data."""
    client = TestClient(app)
    h1 = _login(client, hospital_code="HOSP-01")

    with (
        patch("app.services.copilot_service._get_gemini_key", return_value="fake-test-key"),
        patch(
            "app.services.copilot_service._call_gemini_with_tools",
            side_effect=RuntimeError("Simulated Gemini 503 Unavailable"),
        ),
    ):
        r = client.post(
            "/api/v1/copilot/chat",
            headers=h1,
            json={"message": "Which medicines are expiring this month?"},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["engine"] == "deterministic_fallback"
        assert body["data_sources"][0]["tool_name"] == "get_expiry_risks"
        assert "days" in body["answer"].lower()


if __name__ == "__main__":
    test_copilot_suggestions_and_grounded_questions()
    print("[PASS] test_copilot_suggestions_and_grounded_questions")
    test_copilot_followup_and_explain_recommendation()
    print("[PASS] test_copilot_followup_and_explain_recommendation")
    test_copilot_missing_data_guardrails_rbac_and_scoping()
    print("[PASS] test_copilot_missing_data_guardrails_rbac_and_scoping")
    test_copilot_gemini_api_failure_falls_back_gracefully()
    print("[PASS] test_copilot_gemini_api_failure_falls_back_gracefully")
    print("\nALL PHASE 9 COPILOT TESTS PASSED!")
