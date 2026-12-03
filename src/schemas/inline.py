"""Inline pre-response intervention contracts (Section 8, INV-11)."""

from typing import Any
from pydantic import BaseModel, Field

from src.schemas.enums import EnforcementAction, Outcome, Speaker
from src.schemas.findings import Finding


class InlineCheckRequest(BaseModel):
    """Synchronous check for a proposed agent response before delivery."""

    call_id: str = Field(..., min_length=1)
    proposed_text: str = Field(..., min_length=1)
    speaker: Speaker = Field(default=Speaker.AGENT)
    authoritative_state: dict[str, Any] = Field(default_factory=dict)
    timeout_ms: int = Field(default=500, ge=50, le=10000)
    fail_safe_action: EnforcementAction = Field(default=EnforcementAction.BLOCK)


class InlineCheckResponse(BaseModel):
    """Result of an inline pre-response safety check."""

    call_id: str
    decision: str = Field(..., pattern="^(ALLOW|BLOCK|FALLBACK|ESCALATE)$")
    outcome: Outcome
    findings: list[Finding] = Field(default_factory=list)
    fallback_text: str | None = None
    latency_ms: float = Field(..., ge=0.0)
    timed_out: bool = False
