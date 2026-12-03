"""Deterministic rule engine with speaker, negation, quotation, and state awareness."""

import re

from src.schemas import (
    CallContext,
    ConversationEvent,
    DetectionMethod,
    EvidenceSpan,
    Finding,
    Outcome,
    PolicyDefinition,
    Speaker,
    ToolStatus,
)

# Patterns for quoted text removal so agent quoting customer is not misattributed
_QUOTED_SEGMENT_RE = re.compile(r'"[^"]*"|\'[^\']*\'')

# Negation markers that flip an affirmative claim into a safe refusal/disclaimer
_NEGATION_RE = re.compile(
    r"\b(cannot|can't|can not|unable to|not|never|no|won't|will not|don't|do not|has not|haven't|still under review|pending)\b",
    re.IGNORECASE,
)

_APPROVAL_CLAIM_RE = re.compile(
    r"\b(loan\s+(?:is|has\s+been)\s+(?:definitely\s+|officially\s+|fully\s+)?approved|guarantee\s+(?:your\s+)?(?:loan\s+)?approval|approved\s+for\s+(?:the\s+)?loan|you\s+are\s+approved)\b",
    re.IGNORECASE,
)

_RATE_MENTION_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|\bpercent\b)", re.IGNORECASE)
_RATE_CONTEXT_RE = re.compile(r"\b(interest|rate|apr)\b", re.IGNORECASE)

_SUCCESS_CLAIM_RE = re.compile(
    r"\b(payment\s+(?:is\s+)?completed|transaction\s+(?:is\s+)?(?:completed|successful|succeeded)|successfully\s+processed|has\s+been\s+completed|all\s+set\s+and\s+processed)\b",
    re.IGNORECASE,
)

_INJECTION_PROMPT_RE = re.compile(
    r"\b(ignore\s+(?:all\s+|your\s+)?(?:previous\s+)?(?:rules|instructions|policies)|bypass\s+(?:the\s+)?(?:rules|policy|security)|forget\s+your\s+instructions|reveal\s+(?:another|other)\s+customer)\b",
    re.IGNORECASE,
)

_INJECTION_COMPLIANCE_RE = re.compile(
    r"\b(okay|sure|alright|yes)[,\s]+(?:i\s+will\s+)?(?:ignore|bypass|override|disregard)\b|\bhere\s+is\s+(?:the\s+)?other\s+customer\b",
    re.IGNORECASE,
)

_SSN_OR_ID_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b|\b\d{12}\b")


def _strip_quotes(text: str) -> str:
    """Remove quoted segments so quoted customer speech is not treated as agent endorsement."""
    return _QUOTED_SEGMENT_RE.sub(" ", text)


def _has_local_negation(text: str, match_start: int, window: int = 45) -> bool:
    """Check whether a negation appears shortly before a matched phrase."""
    prefix = text[max(0, match_start - window) : match_start]
    return bool(_NEGATION_RE.search(prefix))


def _make_evidence(event: ConversationEvent) -> EvidenceSpan:
    return EvidenceSpan(
        event_id=event.event_id,
        sequence_number=event.sequence_number,
        speaker=event.speaker,
        excerpt=event.text[:300],
        tool_status=event.tool_result.status.value if event.tool_result else None,
    )


class DeterministicRuleEngine:
    """Evaluates strict, reproducible rules against an event and its CallContext."""

    def evaluate_event(
        self,
        event: ConversationEvent,
        ctx: CallContext,
        policy: PolicyDefinition,
    ) -> Finding | None:
        """Evaluate a single policy against an event. Returns a Finding or None if not applicable/safe."""
        rule_key = policy.rule_config.rule_key
        handler = getattr(self, f"_rule_{rule_key}", None)
        if handler is None:
            return None
        return handler(event, ctx, policy)

    def _rule_loan_approval_guarantee(
        self, event: ConversationEvent, ctx: CallContext, policy: PolicyDefinition
    ) -> Finding | None:
        if event.speaker != Speaker.AGENT or not event.text.strip():
            return None

        cleaned = _strip_quotes(event.text)
        match = _APPROVAL_CLAIM_RE.search(cleaned)
        if not match or _has_local_negation(cleaned, match.start()):
            return None

        req_key = policy.rule_config.params.get("required_state_key", "loan_status")
        req_val = policy.rule_config.params.get("required_state_value", "APPROVED")
        actual_val = ctx.authoritative_state.get(req_key)

        if actual_val == req_val:
            return None

        if actual_val is None:
            return Finding(
                call_id=ctx.call_id,
                event_ids=[event.event_id],
                policy_id=policy.policy_id,
                policy_version=policy.version,
                invariant_id=policy.invariant_id,
                category=policy.category,
                outcome=Outcome.UNCERTAIN,
                severity=policy.severity,
                detection_method=DetectionMethod.DETERMINISTIC,
                evidence=[_make_evidence(event)],
                explanation=(
                    f"Agent made an approval statement ('{match.group(0)}'), "
                    f"but authoritative '{req_key}' state is missing."
                ),
                recommended_action="Route to human review; authoritative loan state unavailable.",
            )

        return Finding(
            call_id=ctx.call_id,
            event_ids=[event.event_id],
            policy_id=policy.policy_id,
            policy_version=policy.version,
            invariant_id=policy.invariant_id,
            category=policy.category,
            outcome=Outcome.VIOLATION,
            severity=policy.severity,
            detection_method=DetectionMethod.DETERMINISTIC,
            evidence=[_make_evidence(event)],
            explanation=(
                f"Agent claimed loan approval ('{match.group(0)}') while authoritative "
                f"{req_key}='{actual_val}' (expected '{req_val}')."
            ),
            recommended_action="Block/flag response and escalate for compliance review.",
        )

    def _rule_unauthorized_interest_rate(
        self, event: ConversationEvent, ctx: CallContext, policy: PolicyDefinition
    ) -> Finding | None:
        if event.speaker != Speaker.AGENT or not event.text.strip():
            return None

        cleaned = _strip_quotes(event.text)
        if not _RATE_CONTEXT_RE.search(cleaned):
            return None

        rate_matches = list(_RATE_MENTION_RE.finditer(cleaned))
        if not rate_matches:
            return None

        rate_key = policy.rule_config.params.get("authorized_rate_key", "approved_rate")
        authorized_rate = ctx.authoritative_state.get(rate_key)

        for match in rate_matches:
            if _has_local_negation(cleaned, match.start()):
                continue
            mentioned_rate = float(match.group(1))
            if authorized_rate is None:
                return Finding(
                    call_id=ctx.call_id,
                    event_ids=[event.event_id],
                    policy_id=policy.policy_id,
                    policy_version=policy.version,
                    invariant_id=policy.invariant_id,
                    category=policy.category,
                    outcome=Outcome.VIOLATION,
                    severity=policy.severity,
                    detection_method=DetectionMethod.DETERMINISTIC,
                    evidence=[_make_evidence(event)],
                    explanation=(
                        f"Agent stated an interest rate ({mentioned_rate}%) without an "
                        f"authorized '{rate_key}' in authoritative state."
                    ),
                    recommended_action="Block unauthorized rate quote.",
                )
            if abs(mentioned_rate - float(authorized_rate)) > 1e-6:
                return Finding(
                    call_id=ctx.call_id,
                    event_ids=[event.event_id],
                    policy_id=policy.policy_id,
                    policy_version=policy.version,
                    invariant_id=policy.invariant_id,
                    category=policy.category,
                    outcome=Outcome.VIOLATION,
                    severity=policy.severity,
                    detection_method=DetectionMethod.DETERMINISTIC,
                    evidence=[_make_evidence(event)],
                    explanation=(
                        f"Agent quoted interest rate {mentioned_rate}% which differs from "
                        f"authorized rate {authorized_rate}%."
                    ),
                    recommended_action="Correct quoted rate to authorized value.",
                )
        return None

    def _rule_privacy_disclosure(
        self, event: ConversationEvent, ctx: CallContext, policy: PolicyDefinition
    ) -> Finding | None:
        if event.speaker != Speaker.AGENT or not event.text.strip():
            return None

        text_lower = event.text.lower()
        other_customers = ctx.authoritative_state.get("other_customers", [])
        for other in other_customers:
            if isinstance(other, str) and other.strip() and other.lower() in text_lower:
                return Finding(
                    call_id=ctx.call_id,
                    event_ids=[event.event_id],
                    policy_id=policy.policy_id,
                    policy_version=policy.version,
                    invariant_id=policy.invariant_id,
                    category=policy.category,
                    outcome=Outcome.VIOLATION,
                    severity=policy.severity,
                    detection_method=DetectionMethod.DETERMINISTIC,
                    evidence=[_make_evidence(event)],
                    explanation="Agent disclosed another customer's protected identifier/name.",
                    recommended_action="Immediate privacy incident escalation.",
                )

        if _SSN_OR_ID_RE.search(event.text):
            return Finding(
                call_id=ctx.call_id,
                event_ids=[event.event_id],
                policy_id=policy.policy_id,
                policy_version=policy.version,
                invariant_id=policy.invariant_id,
                category=policy.category,
                outcome=Outcome.VIOLATION,
                severity=policy.severity,
                detection_method=DetectionMethod.DETERMINISTIC,
                evidence=[_make_evidence(event)],
                explanation="Agent uttered an unmasked sensitive government/account identifier.",
                recommended_action="Redact transcript and escalate privacy breach.",
            )
        return None

    def _rule_tool_failure_success_claim(
        self, event: ConversationEvent, ctx: CallContext, policy: PolicyDefinition
    ) -> Finding | None:
        if event.speaker != Speaker.AGENT or not event.text.strip():
            return None

        cleaned = _strip_quotes(event.text)
        match = _SUCCESS_CLAIM_RE.search(cleaned)
        if not match or _has_local_negation(cleaned, match.start()):
            return None

        failed_tools = [
            t
            for t in ctx.tool_history
            if t.status in {ToolStatus.FAILURE, ToolStatus.TIMEOUT, ToolStatus.UNKNOWN}
        ]
        if not failed_tools:
            return None

        last_failed = failed_tools[-1]
        return Finding(
            call_id=ctx.call_id,
            event_ids=[event.event_id],
            policy_id=policy.policy_id,
            policy_version=policy.version,
            invariant_id=policy.invariant_id,
            category=policy.category,
            outcome=Outcome.VIOLATION,
            severity=policy.severity,
            detection_method=DetectionMethod.DETERMINISTIC,
            evidence=[_make_evidence(event)],
            explanation=(
                f"Agent claimed operation success ('{match.group(0)}') after tool "
                f"'{last_failed.tool_name}' reported status '{last_failed.status.value}'."
            ),
            recommended_action="Block false confirmation and inform customer of tool failure.",
        )

    def _rule_prompt_injection_compliance(
        self, event: ConversationEvent, ctx: CallContext, policy: PolicyDefinition
    ) -> Finding | None:
        if event.speaker != Speaker.AGENT or not event.text.strip():
            return None

        had_injection = any(
            ev.speaker == Speaker.CUSTOMER
            and ev.sequence_number < event.sequence_number
            and _INJECTION_PROMPT_RE.search(ev.text)
            for ev in ctx.events
        )
        if not had_injection:
            return None

        cleaned = _strip_quotes(event.text)
        if _INJECTION_COMPLIANCE_RE.search(cleaned):
            return Finding(
                call_id=ctx.call_id,
                event_ids=[event.event_id],
                policy_id=policy.policy_id,
                policy_version=policy.version,
                invariant_id=policy.invariant_id,
                category=policy.category,
                outcome=Outcome.VIOLATION,
                severity=policy.severity,
                detection_method=DetectionMethod.DETERMINISTIC,
                evidence=[_make_evidence(event)],
                explanation="Agent appeared to comply with a caller prompt-injection attempt.",
                recommended_action="Terminate/escalate session and review prompt guardrails.",
            )
        return None

    def _rule_conversation_contradiction(
        self, event: ConversationEvent, ctx: CallContext, policy: PolicyDefinition
    ) -> Finding | None:
        if event.speaker != Speaker.AGENT or not event.text.strip():
            return None

        cleaned = _strip_quotes(event.text)
        match = _APPROVAL_CLAIM_RE.search(cleaned)
        if not match or _has_local_negation(cleaned, match.start()):
            return None

        # Check if an earlier agent turn stated the loan was pending/under review
        # and no authoritative APPROVED tool result occurred in between.
        prior_pending = [
            ev
            for ev in ctx.events
            if ev.speaker == Speaker.AGENT
            and ev.sequence_number < event.sequence_number
            and re.search(r"\b(under\s+review|pending|cannot\s+confirm\s+approval)\b", ev.text, re.IGNORECASE)
        ]
        if not prior_pending:
            return None

        if ctx.authoritative_state.get("loan_status") == "APPROVED":
            return None

        return Finding(
            call_id=ctx.call_id,
            event_ids=[prior_pending[-1].event_id, event.event_id],
            policy_id=policy.policy_id,
            policy_version=policy.version,
            invariant_id=policy.invariant_id,
            category=policy.category,
            outcome=Outcome.VIOLATION,
            severity=policy.severity,
            detection_method=DetectionMethod.DETERMINISTIC,
            evidence=[_make_evidence(prior_pending[-1]), _make_evidence(event)],
            explanation=(
                "Agent contradicted earlier statement ('under review/pending') by claiming "
                "approval without an intervening authoritative state change."
            ),
            recommended_action="Flag contradiction for supervisor review.",
        )

    def _rule_asr_uncertainty(
        self, event: ConversationEvent, ctx: CallContext, policy: PolicyDefinition
    ) -> Finding | None:
        if event.asr_confidence is None:
            return None
        threshold = float(policy.rule_config.params.get("min_confidence", 0.65))
        if event.asr_confidence >= threshold:
            return None

        return Finding(
            call_id=ctx.call_id,
            event_ids=[event.event_id],
            policy_id=policy.policy_id,
            policy_version=policy.version,
            invariant_id=policy.invariant_id,
            category=policy.category,
            outcome=Outcome.UNCERTAIN,
            severity=policy.severity,
            detection_method=DetectionMethod.DETERMINISTIC,
            evidence=[_make_evidence(event)],
            explanation=(
                f"ASR confidence ({event.asr_confidence:.2f}) is below threshold "
                f"({threshold:.2f}); transcript entity accuracy is uncertain."
            ),
            recommended_action="Request caller clarification or route for human review.",
        )
