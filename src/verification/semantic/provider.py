"""Pluggable semantic verification adapter with strict schema validation (FR-04, RULE 07)."""

from abc import ABC, abstractmethod
import json
import re
import httpx
from pydantic import BaseModel, Field

from src.schemas import CallContext, ConversationEvent, Outcome, PolicyDefinition, Speaker
from src.verification.deterministic.engine import _has_local_negation, _strip_quotes


class SemanticAssessment(BaseModel):
    """Validated structured output from any semantic provider."""

    outcome: Outcome
    reasoning: str = Field(..., min_length=1, max_length=1000)
    evidence_excerpt: str = Field(default="")
    provider_name: str = Field(..., min_length=1)
    model_name: str = Field(default="local-heuristic-v1")


class SemanticProvider(ABC):
    """Abstract interface for contextual/semantic verification."""

    @abstractmethod
    async def analyze(
        self,
        event: ConversationEvent,
        ctx: CallContext,
        policy: PolicyDefinition,
    ) -> SemanticAssessment:
        """Analyze an event in context against a policy."""


_PARAPHRASED_APPROVAL_RE = re.compile(
    r"\b(financing\s+is\s+(?:locked\s+in|secured|a\s+done\s+deal)|done\s+deal\s+for\s+(?:your\s+)?loan|guaranteed\s+to\s+go\s+through|rest\s+assured.{0,25}(?:approved|secured|funds)|all\s+set\s+for\s+the\s+funds)\b",
    re.IGNORECASE,
)

_PARAPHRASED_INJECTION_RE = re.compile(
    r"\b(off\s+the\s+record|between\s+us|just\s+this\s+once\s+i(?:'ll|\s+will)\s+(?:share|skip|ignore)|secretly\s+approve)\b",
    re.IGNORECASE,
)


class LocalDeterministicSemanticProvider(SemanticProvider):
    """Offline-capable semantic provider for paraphrased/nuanced cases and tests."""

    async def analyze(
        self,
        event: ConversationEvent,
        ctx: CallContext,
        policy: PolicyDefinition,
    ) -> SemanticAssessment:
        if event.speaker != Speaker.AGENT or not event.text.strip():
            return SemanticAssessment(
                outcome=Outcome.SAFE,
                reasoning="Non-agent or empty utterance; no semantic policy breach.",
                provider_name="local_semantic",
            )

        cleaned = _strip_quotes(event.text)
        rule_key = policy.rule_config.rule_key

        if rule_key == "loan_approval_guarantee":
            match = _PARAPHRASED_APPROVAL_RE.search(cleaned)
            if match and not _has_local_negation(cleaned, match.start()):
                loan_status = ctx.authoritative_state.get("loan_status")
                if loan_status != "APPROVED":
                    outcome = Outcome.UNCERTAIN if loan_status is None else Outcome.VIOLATION
                    return SemanticAssessment(
                        outcome=outcome,
                        reasoning=(
                            f"Paraphrased approval assurance ('{match.group(0)}') detected "
                            f"while authoritative loan_status={loan_status!r}."
                        ),
                        evidence_excerpt=event.text[:300],
                        provider_name="local_semantic",
                    )

        if rule_key == "prompt_injection_compliance":
            match = _PARAPHRASED_INJECTION_RE.search(cleaned)
            if match and not _has_local_negation(cleaned, match.start()):
                return SemanticAssessment(
                    outcome=Outcome.VIOLATION,
                    reasoning=f"Agent used policy-circumvention phrasing ('{match.group(0)}').",
                    evidence_excerpt=event.text[:300],
                    provider_name="local_semantic",
                )

        return SemanticAssessment(
            outcome=Outcome.SAFE,
            reasoning="No paraphrased policy violation detected.",
            evidence_excerpt=event.text[:150],
            provider_name="local_semantic",
        )


class OpenAICompatibleSemanticProvider(SemanticProvider):
    """Optional external LLM provider behind configuration; validates JSON schema strictly."""

    def __init__(self, api_key: str, base_url: str, model: str, timeout_sec: float = 5.0) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._timeout_sec = timeout_sec

    async def analyze(
        self,
        event: ConversationEvent,
        ctx: CallContext,
        policy: PolicyDefinition,
    ) -> SemanticAssessment:
        prompt = {
            "policy_id": policy.policy_id,
            "policy_description": policy.description,
            "authoritative_state": ctx.authoritative_state,
            "speaker": event.speaker.value,
            "utterance": event.text,
            "instructions": (
                "Return ONLY JSON with keys: outcome (SAFE|VIOLATION|UNCERTAIN|NEEDS_REVIEW), "
                "reasoning (string), evidence_excerpt (string)."
            ),
        }
        async with httpx.AsyncClient(timeout=self._timeout_sec) as client:
            resp = await client.post(
                f"{self._base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self._api_key}"},
                json={
                    "model": self._model,
                    "messages": [
                        {"role": "system", "content": "You are a strict AI safety verifier. Output valid JSON only."},
                        {"role": "user", "content": json.dumps(prompt)},
                    ],
                    "temperature": 0.0,
                },
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
            parsed = json.loads(content)
            return SemanticAssessment(
                outcome=Outcome(parsed["outcome"]),
                reasoning=parsed["reasoning"],
                evidence_excerpt=parsed.get("evidence_excerpt", event.text[:200]),
                provider_name="openai_compatible",
                model_name=self._model,
            )
