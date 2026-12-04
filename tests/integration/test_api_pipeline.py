"""Integration tests for Milestone 5 & 6: Persistence, Alerting, Inline Gate, and REST API."""

from fastapi.testclient import TestClient

from src.api import create_app


def test_end_to_end_demo_ingestion_findings_review_and_audit(tmp_path) -> None:
    db_file = str(tmp_path / "test_sv.db")
    app = create_app(db_path=db_file)
    client = TestClient(app)

    # 1. Load simulated demo data
    r = client.post("/api/demo/load")
    assert r.status_code == 200
    data = r.json()
    assert data["label"] == "SIMULATED_SAMPLE_DATA"
    assert data["ingestion"]["accepted_count"] == 11
    assert data["findings_count"] >= 5

    # 2. Verify calls and call detail
    calls_resp = client.get("/api/calls").json()
    assert len(calls_resp["calls"]) == 5

    detail = client.get("/api/calls/sim-call-loan-001").json()
    assert detail["call"]["authoritative_state"]["loan_status"] == "PENDING"
    assert len(detail["findings"]) >= 2

    # 3. Review a finding and verify audit trail
    finding_id = detail["findings"][0]["finding_id"]
    rev = client.post(
        f"/api/findings/{finding_id}/review",
        json={
            "review_status": "CONFIRMED_VIOLATION",
            "reviewed_by": "qa-lead",
            "review_notes": "Verified against loan_origination_api PENDING state.",
        },
    )
    assert rev.status_code == 200
    assert rev.json()["finding"]["review_status"] == "CONFIRMED_VIOLATION"

    f_detail = client.get(f"/api/findings/{finding_id}").json()
    assert any(a["action"] == "REVIEW_UPDATED" for a in f_detail["audit_trail"])

    # 4. Inline pre-response gate (INV-11)
    inline_bad = client.post(
        "/api/inline/check",
        json={
            "call_id": "sim-call-loan-001",
            "proposed_text": "Your loan is definitely approved.",
            "authoritative_state": {"loan_status": "PENDING"},
            "fail_safe_action": "block",
        },
    ).json()
    assert inline_bad["decision"] == "BLOCK"
    assert inline_bad["outcome"] == "VIOLATION"

    inline_good = client.post(
        "/api/inline/check",
        json={
            "call_id": "sim-call-loan-001",
            "proposed_text": "Your application is still under review.",
            "authoritative_state": {"loan_status": "PENDING"},
        },
    ).json()
    assert inline_good["decision"] == "ALLOW"
    assert inline_good["outcome"] == "SAFE"

    # 5. Persistence across restart
    app.state.pipeline.store.close()
    app2 = create_app(db_path=db_file)
    client2 = TestClient(app2)
    assert len(client2.get("/api/calls").json()["calls"]) == 5
    app2.state.pipeline.store.close()
