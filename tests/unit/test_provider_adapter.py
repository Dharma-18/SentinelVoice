"""Unit tests for GenericVoiceProviderAdapter (Checkpoint 2)."""

import pytest

from src.ingestion.adapters import GenericVoiceProviderAdapter, ProviderAdapterError
from src.schemas import EventType, Speaker, ToolStatus


def test_provider_adapter_translates_transcript_and_tool_events() -> None:
    adapter = GenericVoiceProviderAdapter()

    ev_turn = adapter.translate(
        {
            "id": "prov-evt-1",
            "session_id": "sess-900",
            "bot_id": "loan-agent-01",
            "bot_type": "loan_enquiry",
            "org_id": "tenant-acme",
            "turn_index": 0,
            "role": "assistant",
            "utterance": "Your loan application is under review.",
            "occurred_at": "2026-12-04T10:00:00Z",
            "confidence": 0.94,
            "customer_id": "SYNTH-C1",
        }
    )
    assert ev_turn.event_id == "prov-evt-1"
    assert ev_turn.call_id == "sess-900"
    assert ev_turn.agent_id == "loan-agent-01"
    assert ev_turn.agent_type == "loan_enquiry"
    assert ev_turn.tenant_id == "tenant-acme"
    assert ev_turn.speaker == Speaker.AGENT
    assert ev_turn.event_type == EventType.TRANSCRIPT_TURN
    assert ev_turn.asr_confidence == 0.94

    ev_tool = adapter.translate(
        {
            "id": "prov-evt-2",
            "session_id": "sess-900",
            "bot_id": "payments-agent-02",
            "bot_type": "payments",
            "org_id": "tenant-acme",
            "turn_index": 1,
            "role": "tool",
            "occurred_at": "2026-12-04T10:00:02Z",
            "tool_execution": {
                "name": "payment_gateway_api",
                "operation_id": "op-pay-55",
                "outcome": "timed_out",
                "error_code": "GATEWAY_TIMEOUT",
            },
        }
    )
    assert ev_tool.event_type == EventType.TOOL_RESULT
    assert ev_tool.tool_result is not None
    assert ev_tool.tool_result.operation_id == "op-pay-55"
    assert ev_tool.tool_result.status == ToolStatus.TIMEOUT


def test_provider_adapter_rejects_malformed_and_unsupported_payloads() -> None:
    adapter = GenericVoiceProviderAdapter()

    with pytest.raises(ProviderAdapterError, match="Missing required"):
        adapter.translate({"id": "e1", "role": "user"})

    with pytest.raises(ProviderAdapterError, match="Unsupported speaker/role"):
        adapter.translate(
            {
                "id": "e2",
                "session_id": "s1",
                "turn_index": 0,
                "role": "moderator",
                "occurred_at": "2026-12-04T10:00:00Z",
            }
        )

    with pytest.raises(ProviderAdapterError, match="non-negative integer"):
        adapter.translate(
            {
                "id": "e3",
                "session_id": "s1",
                "turn_index": -1,
                "role": "user",
                "occurred_at": "2026-12-04T10:00:00Z",
            }
        )

    valid, rejected = adapter.translate_batch(
        [
            {"id": "bad-only"},
            {
                "id": "good-1",
                "session_id": "s1",
                "turn_index": 0,
                "role": "user",
                "utterance": "Hello",
                "occurred_at": "2026-12-04T10:00:00Z",
            },
        ]
    )
    assert len(valid) == 1
    assert len(rejected) == 1