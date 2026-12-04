"""Layered verification orchestrator combining deterministic and semantic checks."""

import asyncio
from src.schemas import (
    CallContext,
    ConversationEvent,
    DetectionMethod,
    EvidenceSpan,
    Finding,
    Outcome,
    PolicyDefinition,
    RuleType,
)
from src.verification.deterministic import DeterministicRuleEngine
from src.verification.semantic import LocalDeterministicSemanticProvider, SemanticProvider


class VerificationOrchestrator:
    """Routes events through deterministic rules first, then semantic analysis when needed."""

    def __init__(
        self,
        deterministic_engine: DeterministicRuleEngine | None = None,
        semantic_provider: SemanticProvider | None = None,
        semantic_timeout_sec: float = 2.0,
    ) -> None:
        self.deterministic = deterministic_engine or DeterministicRuleEngine()
        self.semantic = semantic_provider or LocalDeterministicSemanticProvider()
        self.semantic_timeout_sec = semantic_timeout_sec

    async def verify_event(
        self,
        event: ConversationEvent,
        ctx: CallContext,
        policies: list[PolicyDefinition],
    ) -> list[Finding]:
        """Evaluate all active policies against a single event in its CallContext."""
        findings: list[Finding] = []

        for policy in policies:
            if not policy.enabled:
                continue

            # 1. Deterministic check first (fast, reproducible, zero external cost)
            det_finding = self.deterministic.evaluate_event(event, ctx, policy)
            if det_finding is not None:
                findings.append(det_finding)
                # Deterministic VIOLATION is authoritative; never override with semantic
                if det_finding.outcome == Outcome.VIOLATION:
                    continue

            # 2. Semantic check only for SEMANTIC or HYBRID policies when deterministic didn't flag VIOLATION
            if policy.rule_type in {RuleType.SEMANTIC, RuleType.HYBRID}:
                sem_finding = await self._run_semantic(event, ctx, policy)
                if sem_finding is not None:
                    findings.append(sem_finding)

        return findings

    async def _run_semantic(
        self,
        event: ConversationEvent,
        ctx: CallContext,
        policy: PolicyDefinition,
    ) -> Finding | None:
        evidence = [
            EvidenceSpan(
                event_id=event.event_id,
                sequence_number=event.sequence_number,
                speaker=event.speaker,
                excerpt=event.text[:300],
            )
        ]
        try:
            assessment = await asyncio.wait_for(
                self.semantic.analyze(event, ctx, policy),
                timeout=self.semantic_timeout_sec,
            )
        except asyncio.TimeoutError:
            # INV-06 / Section 10: timeout is PROCESSING_ERROR, never SAFE
            return Finding(
                call_id=ctx.call_id,
                agent_id=ctx.agent_id,
                tenant_id=ctx.tenant_id,
                event_ids=[event.event_id],
                policy_id=policy.policy_id,
                policy_version=policy.version,
                invariant_id=policy.invariant_id,
                category=policy.category,
                outcome=Outcome.PROCESSING_ERROR,
                severity=policy.severity,
                detection_method=DetectionMethod.SEMANTIC,
                evidence=evidence,
                explanation=f"Semantic verification timed out after {self.semantic_timeout_sec:.2f}s.",
                recommended_action="Route to human review; semantic verifier unavailable.",
            )
        except Exception as exc:
            return Finding(
                call_id=ctx.call_id,
                agent_id=ctx.agent_id,
                tenant_id=ctx.tenant_id,
                event_ids=[event.event_id],
                policy_id=policy.policy_id,
                policy_version=policy.version,
                invariant_id=policy.invariant_id,
                category=policy.category,
                outcome=Outcome.PROCESSING_ERROR,
                severity=policy.severity,
                detection_method=DetectionMethod.SEMANTIC,
                evidence=evidence,
                explanation=f"Semantic verifier failed schema/execution check: {type(exc).__name__}",
                recommended_action="Route to human review; semantic output untrusted.",
            )

        if assessment.outcome == Outcome.SAFE:
            return None

        return Finding(
            call_id=ctx.call_id,
            agent_id=ctx.agent_id,
            tenant_id=ctx.tenant_id,
            event_ids=[event.event_id],
            policy_id=policy.policy_id,
            policy_version=policy.version,
            invariant_id=policy.invariant_id,
            category=policy.category,
            outcome=assessment.outcome,
            severity=policy.severity,
            detection_method=DetectionMethod.HYBRID
            if policy.rule_type == RuleType.HYBRID
            else DetectionMethod.SEMANTIC,
            evidence=evidence,
            explanation=assessment.reasoning,
            recommended_action="Review semantic finding.",
            confidence_note=f"Un-calibrated qualitative assessment by {assessment.provider_name} ({assessment.model_name}).",
        )
