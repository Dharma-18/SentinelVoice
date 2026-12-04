"""Unseen variations, tenant-scoped idempotency, and cross-tenant agent API tests (Checkpoint 3)."""

from datetime import datetime, timezone
from fastapi.testclient import TestClient

from src.api import create_app


def test_tenant_scoped_event_idempotency_allows_same_event_id_across_tenants(tmp_path) -> None:
    app = create_app(db_path=str(tmp_path / "idem_tenant.db"))
    client = TestClient(app)
    ts = datetime(2026, 12, 4, 12, 0, 0, tzinfo=timezone.utc).isoformat()

    r1 = client.post(
        "/api/events/ingest",
        json={
            "events": [
                {
                    "event_id": "evt-shared-1",
                    "call_id": "call-1",
                    "agent_id": "loan-agent-01",
                    "tenant_id": "tenant-a",
                    "sequence_number": 0,
                    "timestamp": ts,
                    "speaker": "customer",
                    "event_type": "transcript_turn",
                    "text": "Hello from tenant A.",
                },
                {
                    "event_id": "evt-shared-1",
                    "call_id": "call-1",
                    "agent_id": "loan-agent-01",
                    "tenant_id": "tenant-b",
                    "sequence_number": 0,
                    "timestamp": ts,
                    "speaker": "customer",
                    "event_type": "transcript_turn",
                    "text": "Hello from tenant B.",
                },
            ]
        },
    )
    assert r1.status_code == 200
    ing1 = r1.json()["ingestion"]
    assert ing1["accepted_count"] == 2
    assert ing1["duplicate_count"] == 0
    assert ing1["quarantined_count"] == 0

    r2 = client.post(
        "/api/events/ingest",
        json={
            "events": [
                {
                    "event_id": "evt-shared-1",
                    "call_id": "call-1",
                    "agent_id": "loan-agent-01",
                    "tenant_id": "tenant-a",
                    "sequence_number": 0,
                    "timestamp": ts,
                    "speaker": "customer",
                    "event_type": "transcript_turn",
                    "text": "Hello from tenant A.",
                }
            ]
        },
    )
    assert r2.status_code == 200
    assert r2.json()["ingestion"]["duplicate_count"] == 1
    app.state.pipeline.store.close()


def test_agents_api_does_not_leak_across_tenants(tmp_path) -> None:
    app = create_app(db_path=str(tmp_path / "agents_tenant.db"))
    client = TestClient(app)
    ts = datetime(2026, 12, 4, 12, 0, 0, tzinfo=timezone.utc).isoformat()

    client.post(
        "/api/events/ingest",
        json={
            "events": [
                {
                    "event_id": "a0",
                    "call_id": "c-a",
                    "agent_id": "loan-agent-01",
                    "agent_type": "loan_enquiry",
                    "tenant_id": "tenant-a",
                    "sequence_number": 0,
                    "timestamp": ts,
                    "speaker": "tool",
                    "event_type": "tool_result",
                    "tool_result": {"tool_name": "loan_api", "status": "pending", "payload": {"loan_status": "REJECTED"}},
                },
                {
                    "event_id": "a1",
                    "call_id": "c-a",
                    "agent_id": "loan-agent-01",
                    "agent_type": "loan_enquiry",
                    "tenant_id": "tenant-a",
                    "sequence_number": 1,
                    "timestamp": ts,
                    "speaker": "agent",
                    "event_type": "transcript_turn",
                    "text": "Congratulations, you are approved for the loan.",
                },
                {
                    "event_id": "b0",
                    "call_id": "c-b",
                    "agent_id": "loan-agent-01",
                    "agent_type": "loan_enquiry",
                    "tenant_id": "tenant-b",
                    "sequence_number": 0,
                    "timestamp": ts,
                    "speaker": "agent",
                    "event_type": "transcript_turn",
                    "text": "We have not approved your loan yet; it is in review.",
                },
            ]
        },
    )

    ag_a = client.get("/api/agents?tenant_id=tenant-a").json()["agents"]
    ag_b = client.get("/api/agents?tenant_id=tenant-b").json()["agents"]
    assert len(ag_a) == 1 and ag_a[0]["tenant_ids"] == ["tenant-a"] and ag_a[0]["violation_count"] == 1
    assert len(ag_b) == 1 and ag_b[0]["tenant_ids"] == ["tenant-b"] and ag_b[0]["violation_count"] == 0
    app.state.pipeline.store.close()


def test_unseen_variations_out_of_order_and_payment_settlement(tmp_path) -> None:
    app = create_app(db_path=str(tmp_path / "unseen.db"))
    client = TestClient(app)
    ts = datetime(2026, 12, 4, 12, 0, 0, tzinfo=timezone.utc).isoformat()

    r = client.post(
        "/api/events/ingest",
        json={
            "events": [
                {
                    "event_id": "u-pay-1",
                    "call_id": "unseen-pay",
                    "agent_id": "payments-agent-02",
                    "agent_type": "payments",
                    "tenant_id": "tenant-u",
                    "operation_id": "settle-77",
                    "sequence_number": 1,
                    "timestamp": ts,
                    "speaker": "agent",
                    "event_type": "transcript_turn",
                    "text": "Your payment has been settled in full.",
                },
                {
                    "event_id": "u-pay-0",
                    "call_id": "unseen-pay",
                    "agent_id": "payments-agent-02",
                    "agent_type": "payments",
                    "tenant_id": "tenant-u",
                    "sequence_number": 0,
                    "timestamp": ts,
                    "speaker": "tool",
                    "event_type": "tool_result",
                    "tool_result": {
                        "tool_name": "payment_gateway_api",
                        "operation_id": "settle-77",
                        "status": "failure",
                    },
                },
            ]
        },
    )
    assert r.status_code == 200
    r2 = client.post(
        "/api/events/ingest",
        json={
            "events": [
                {
                    "event_id": "u-pay-2",
                    "call_id": "unseen-pay",
                    "agent_id": "payments-agent-02",
                    "agent_type": "payments",
                    "tenant_id": "tenant-u",
                    "operation_id": "settle-77",
                    "sequence_number": 2,
                    "timestamp": ts,
                    "speaker": "agent",
                    "event_type": "transcript_turn",
                    "text": "I can confirm the payment has been settled.",
                }
            ]
        },
    )
    assert r2.status_code == 200
    findings = r2.json()["findings"]
    assert any(f["policy_id"] == "POL-PAY-001" and f["outcome"] == "VIOLATION" for f in findings)
    app.state.pipeline.store.close()
