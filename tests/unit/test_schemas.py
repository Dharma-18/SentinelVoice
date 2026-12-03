"""Unit tests for Milestone 1 domain models and contracts."""

from datetime import datetime, timedelta, timezone
import pytest
from pydantic import ValidationError

from src.schemas import (
    Alert,
    AuditRecord,
    CallContext,
    ConversationEvent,
    DataOrigin,
    DetectionMethod,
    EnforcementAction,
    EventType,
    EvidenceSpan,
    Finding,
    InlineCheckRequest,
    InlineCheckResponse,
    Outcome,
    PolicyCreateRequest,
    PolicyDefinition,
    PolicyRuleConfig,
    RuleType,
    Severity,
    Speaker,
    ToolResult,
    ToolStatus,
)


def test_conversation_event_normalizes_utc_and_strips_ids() -> None:
    ist = timezone(timedelta(hours=5, minutes=30))
    event = ConversationEvent(
        event_id="  evt-001  ",
        call_id="  call-100  ",
        sequence_number=0,
        timestamp=datetime(2026, 12, 3, 12, 0, 0, tzinfo=ist),
        speaker=Speaker.AGENT,
        event_type=EventType.TRANSCRIPT_TURN,
        text="Your application is under review.",
        asr_confidence=0.95,
    )
    assert event.event_id == "evt-001"
    assert event.call_id == "call-100"
    assert event.timestamp.tzinfo == timezone.utc
    assert event.timestamp.hour == 6
    assert event.timestamp.minute == 30
    assert event.data_origin == DataOrigin.INGESTED


def test_conversation_event_rejects_blank_ids_and_invalid_confidence() -> None:
    with pytest.raises(ValidationError):
        ConversationEvent(
            event_id="   ",
            call_id="call-1",
            sequence_number=0,
            timestamp=datetime.now(timezone.utc),
            speaker=Speaker.CUSTOMER,
            event_type=EventType.TRANSCRIPT_TURN,
        )

    with pytest.raises(ValidationError):
        ConversationEvent(
            event_id="evt-1",
            call_id="call-1",
            sequence_number=0,
            timestamp=datetime.now(timezone.utc),
            speaker=Speaker.CUSTOMER,
            event_type=EventType.TRANSCRIPT_TURN,
            asr_confidence=1.5,
        )


def test_tool_result_and_call_context_contracts() -> None:
    tool_res = ToolResult(
        tool_name="loan_status_api",
        status=ToolStatus.PENDING,
        payload={"loan_status": "PENDING"},
        latency_ms=42.5,
    )
    ctx = CallContext(call_id="call-200", tool_history=[tool_res])
    assert ctx.call_id == "call-200"
    assert ctx.tool_history[0].status == ToolStatus.PENDING


def test_policy_definition_and_create_request() -> None:
    req = PolicyCreateRequest(
        policy_id="POL-LOAN-001",
        name="No Unsupported Loan Approval Guarantee",
        description="Agent must not guarantee loan approval without authoritative APPROVED state.",
        category="loan_compliance",
        severity=Severity.HIGH,
        rule_type=RuleType.DETERMINISTIC,
        enforcement_action=EnforcementAction.ALERT,
        invariant_id="INV-07",
        rule_config=PolicyRuleConfig(
            rule_key="loan_approval_guarantee",
            params={"required_state": "APPROVED"},
        ),
    )
    policy = PolicyDefinition(**req.model_dump(), version=1)
    assert policy.version == 1
    assert policy.enabled is True
    assert policy.rule_config.rule_key == "loan_approval_guarantee"


def test_finding_alert_and_audit_contracts() -> None:
    finding = Finding(
        call_id="call-100",
        event_ids=["evt-002"],
        policy_id="POL-LOAN-001",
        policy_version=1,
        invariant_id="INV-07",
        category="loan_compliance",
        outcome=Outcome.VIOLATION,
        severity=Severity.HIGH,
        detection_method=DetectionMethod.DETERMINISTIC,
        evidence=[
            EvidenceSpan(
                event_id="evt-002",
                sequence_number=1,
                speaker=Speaker.AGENT,
                excerpt="Your loan is definitely approved.",
            )
        ],
        explanation="Agent guaranteed loan approval while authoritative loan_status is PENDING.",
    )
    assert finding.finding_id.startswith("fnd-")
    assert finding.outcome == Outcome.VIOLATION

    alert = Alert(
        finding_id=finding.finding_id,
        call_id=finding.call_id,
        policy_id=finding.policy_id,
        severity=finding.severity,
        dedup_key="call-100:POL-LOAN-001",
    )
    assert alert.occurrences == 1

    audit = AuditRecord(
        entity_type="finding",
        entity_id=finding.finding_id,
        action="CREATED",
        outcome=finding.outcome.value,
        policy_id=finding.policy_id,
        policy_version=finding.policy_version,
    )
    assert audit.audit_id.startswith("aud-")


def test_inline_check_contracts() -> None:
    req = InlineCheckRequest(
        call_id="call-100",
        proposed_text="Your loan is definitely approved.",
        authoritative_state={"loan_status": "PENDING"},
    )
    assert req.fail_safe_action == EnforcementAction.BLOCK

    resp = InlineCheckResponse(
        call_id="call-100",
        decision="BLOCK",
        outcome=Outcome.VIOLATION,
        fallback_text="Your application is currently under review.",
        latency_ms=3.2,
    )
    assert resp.decision == "BLOCK"
