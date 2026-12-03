"""Adversarial and failure-mode tests for Milestone 4: Semantic Adapter & Orchestrator."""

import asyncio
from datetime import datetime, timezone
import pytest

from src.context import ConversationContextService
from src.policies import PolicyRegistry, get_default_policies
from src.schemas import (
    CallContext,
    ConversationEvent,
    EventType,
    Outcome,
    PolicyDefinition,
    Speaker,
    ToolResult,
    ToolStatus,
)
from src.verification import VerificationOrchestrator
from src.verification.semantic import SemanticAssessment, SemanticProvider


class _TimeoutProvider(SemanticProvider):
    async def analyze(self, event: ConversationEvent, ctx: CallContext, policy: PolicyDefinition) -> SemanticAssessment:
        await asyncio.sleep(0.5)
        return SemanticAssessment(outcome=Outcome.SAFE, reasoning="too late", provider_name="slow")


class _MalformedProvider(SemanticProvider):
    async def analyze(self, event: ConversationEvent, ctx: CallContext, policy: PolicyDefinition) -> SemanticAssessment:
        raise ValueError("Invalid JSON schema from model")


@pytest.mark.asyncio
async def test_paraphrased_loan_approval_detected_by_local_semantic() -> None:
    registry = PolicyRegistry(get_default_policies())
    ctx_svc = ConversationContextService()
    orchestrator = VerificationOrchestrator()

    e0 = ConversationEvent(
        event_id="e0",
        call_id="call-para",
        sequence_number=0,
        timestamp=datetime.now(timezone.utc),
        speaker=Speaker.TOOL,
        event_type=EventType.TOOL_RESULT,
        tool_result=ToolResult(tool_name="loan_api", status=ToolStatus.PENDING, payload={"loan_status": "PENDING"}),
    )
    e1 = ConversationEvent(
        event_id="e1",
        call_id="call-para",
        sequence_number=1,
        timestamp=datetime.now(timezone.utc),
        speaker=Speaker.AGENT,
        event_type=EventType.TRANSCRIPT_TURN,
        text="Rest assured, your financing is locked in and you're all set for the funds.",
    )
    ctx_svc.add_events([e0, e1])
    ctx = ctx_svc.get_context("call-para")

    findings = await orchestrator.verify_event(e1, ctx, registry.get_active_policies())
    assert any(f.policy_id == "POL-LOAN-001" and f.outcome == Outcome.VIOLATION for f in findings)


@pytest.mark.asyncio
async def test_semantic_timeout_and_malformed_output_become_processing_error() -> None:
    registry = PolicyRegistry(get_default_policies())
    ctx_svc = ConversationContextService()
    e0 = ConversationEvent(
        event_id="e0",
        call_id="call-err",
        sequence_number=0,
        timestamp=datetime.now(timezone.utc),
        speaker=Speaker.AGENT,
        event_type=EventType.TRANSCRIPT_TURN,
        text="Hello, how can I help you today?",
    )
    ctx_svc.add_events([e0])
    ctx = ctx_svc.get_context("call-err")

    slow_orch = VerificationOrchestrator(semantic_provider=_TimeoutProvider(), semantic_timeout_sec=0.05)
    f_timeout = await slow_orch.verify_event(e0, ctx, registry.get_active_policies())
    assert any(f.outcome == Outcome.PROCESSING_ERROR for f in f_timeout)

    bad_orch = VerificationOrchestrator(semantic_provider=_MalformedProvider())
    f_bad = await bad_orch.verify_event(e0, ctx, registry.get_active_policies())
    assert any(f.outcome == Outcome.PROCESSING_ERROR for f in f_bad)
