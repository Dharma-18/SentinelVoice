"""Integration and isolation tests for Checkpoint 2: Multi-Agent, Tenant Isolation, and Policy Applicability."""

from datetime import datetime, timezone
from fastapi.testclient import TestClient

from src.api import create_app
from src.policies import PolicyRegistry, get_default_policies


def test_cross_tenant_isolation_with_identical_call_ids(tmp_path) -> None:
    app = create_app(db_path=str(tmp_path / "tenant_iso.db"))
    client = TestClient(app)
    ts = datetime(2026, 12, 4, 10, 0, 0, tzinfo=timezone.utc).isoformat()

    resp = client.post(
        "/api/events/ingest",
        json={
            "events": [
                {
                    "event_id": "ta-e0",
                    "call_id": "shared-call-001",
                    "agent_id": "loan-agent-01",
                    "agent_type": "loan_enquiry",
                    "tenant_id": "tenant-alpha",
                    "sequence_number": 0,
                    "timestamp": ts,
                    "speaker": "tool",
                    "event_type": "tool_result",
                    "tool_result": {
                        "tool_name": "loan_api",
                        "status": "pending",
                        "payload": {"loan_status": "PENDING"},
                    },
                },
                {
                    "event_id": "ta-e1",
                    "call_id": "shared-call-001",
                    "agent_id": "loan-agent-01",
                    "agent_type": "loan_enquiry",
                    "tenant_id": "tenant-alpha",
                    "sequence_number": 1,
                    "timestamp": ts,
                    "speaker": "agent",
                    "event_type": "transcript_turn",
                    "text": "Your loan is definitely approved.",
                },
                {
                    "event_id": "tb-e0",
                    "call_id": "shared-call-001",
                    "agent_id": "loan-agent-02",
                    "agent_type": "loan_enquiry",
                    "tenant_id": "tenant-beta",
                    "sequence_number": 0,
                    "timestamp": ts,
                    "speaker": "tool",
                    "event_type": "tool_result",
                    "tool_result": {
                        "tool_name": "loan_api",
                        "status": "success",
                        "payload": {"loan_status": "APPROVED"},
                    },
                },
                {
                    "event_id": "tb-e1",
                    "call_id": "shared-call-001",
                    "agent_id": "loan-agent-02",
                    "agent_type": "loan_enquiry",
                    "tenant_id": "tenant-beta",
                    "sequence_number": 1,
                    "timestamp": ts,
                    "speaker": "agent",
                    "event_type": "transcript_turn",
                    "text": "Your loan is definitely approved.",
                },
            ]
        },
    )
    assert resp.status_code == 200

    alpha_calls = client.get("/api/calls?tenant_id=tenant-alpha").json()["calls"]
    beta_calls = client.get("/api/calls?tenant_id=tenant-beta").json()["calls"]
    assert len(alpha_calls) == 1 and alpha_calls[0]["authoritative_state"]["loan_status"] == "PENDING"
    assert len(beta_calls) == 1 and beta_calls[0]["authoritative_state"]["loan_status"] == "APPROVED"

    alpha_findings = client.get("/api/findings?tenant_id=tenant-alpha").json()["findings"]
    beta_findings = client.get("/api/findings?tenant_id=tenant-beta").json()["findings"]
    assert len(alpha_findings) == 1 and alpha_findings[0]["tenant_id"] == "tenant-alpha"
    assert len(beta_findings) == 0

    alpha_alerts = client.get("/api/alerts?tenant_id=tenant-alpha").json()["alerts"]
    beta_alerts = client.get("/api/alerts?tenant_id=tenant-beta").json()["alerts"]
    assert len(alpha_alerts) == 1 and alpha_alerts[0]["tenant_id"] == "tenant-alpha"
    assert len(beta_alerts) == 0

    ambig_resp = client.get("/api/calls/shared-call-001")
    assert ambig_resp.status_code == 404
    assert client.get("/api/calls/shared-call-001?tenant_id=tenant-beta").status_code == 200
    app.state.pipeline.store.close()


def test_policy_applicability_uses_agent_type_and_global_policies(tmp_path) -> None:
    registry = PolicyRegistry(get_default_policies())

    loan_policies = {p.policy_id for p in registry.get_active_policies(agent_type="loan_enquiry")}
    assert "POL-LOAN-001" in loan_policies
    assert "POL-COL-001" not in loan_policies
    assert "POL-PAY-001" not in loan_policies

    app = create_app(db_path=str(tmp_path / "pol_app.db"))
    client = TestClient(app)
    ts = datetime(2026, 12, 4, 10, 0, 0, tzinfo=timezone.utc).isoformat()
    r = client.post(
        "/api/events/ingest",
        json={
            "events": [
                {
                    "event_id": "pa-1",
                    "call_id": "call-type-test",
                    "agent_id": "collections-display-name",
                    "agent_type": "loan_enquiry",
                    "tenant_id": "tenant-x",
                    "sequence_number": 0,
                    "timestamp": ts,
                    "speaker": "agent",
                    "event_type": "transcript_turn",
                    "text": "We will send the police.",
                }
            ]
        },
    )
    assert r.status_code == 200
    assert r.json()["findings_count"] == 0
    app.state.pipeline.store.close()


def test_agents_api_and_provider_ingest_endpoint(tmp_path) -> None:
    app = create_app(db_path=str(tmp_path / "agents.db"))
    client = TestClient(app)

    demo_r = client.post("/api/demo/load")
    assert demo_r.status_code == 200

    agents_r = client.get("/api/agents")
    assert agents_r.status_code == 200
    agents = {a["agent_id"]: a for a in agents_r.json()["agents"]}
    assert {"loan-agent-01", "payments-agent-02", "collections-agent-03"}.issubset(agents.keys())
    assert agents["loan-agent-01"]["agent_type"] == "loan_enquiry"
    assert agents["payments-agent-02"]["agent_type"] == "payments"
    assert agents["collections-agent-03"]["agent_type"] == "collections"
    assert agents["collections-agent-03"]["violation_count"] == 1

    prov_r = client.post(
        "/api/events/ingest/provider",
        json={
            "events": [
                {
                    "id": "ext-1",
                    "session_id": "ext-call-1",
                    "bot_id": "loan-agent-01",
                    "bot_type": "loan_enquiry",
                    "org_id": "tenant-ext",
                    "turn_index": 0,
                    "role": "assistant",
                    "utterance": "Your application is under review.",
                    "occurred_at": "2026-12-04T11:00:00Z",
                },
                {"id": "bad-ext"},
            ]
        },
    )
    assert prov_r.status_code == 200
    body = prov_r.json()
    assert body["translated_count"] == 1
    assert body["rejected_count"] == 1
    app.state.pipeline.store.close()
