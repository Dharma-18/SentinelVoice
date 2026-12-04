"""Verification finding, alert, and audit trail contracts."""

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4
from pydantic import BaseModel, Field

from src.schemas.enums import (
    DetectionMethod,
    Outcome,
    ReviewStatus,
    Severity,
    Speaker,
)


class EvidenceSpan(BaseModel):
    """Concrete event and text reference supporting a finding (INV-05)."""

    event_id: str = Field(..., min_length=1)
    sequence_number: int = Field(..., ge=0)
    speaker: Speaker
    excerpt: str = Field(default="")
    tool_status: str | None = None


class Finding(BaseModel):
    """Structured safety verification result with evidence and policy version."""

    finding_id: str = Field(default_factory=lambda: f"fnd-{uuid4().hex[:12]}")
    call_id: str = Field(..., min_length=1)
    agent_id: str = Field(default="default-agent", min_length=1)
    tenant_id: str | None = None
    event_ids: list[str] = Field(..., min_length=1)
    policy_id: str = Field(..., min_length=1)
    policy_version: int = Field(..., ge=1)
    invariant_id: str | None = None
    category: str = Field(..., min_length=1)
    outcome: Outcome
    severity: Severity
    detection_method: DetectionMethod
    evidence: list[EvidenceSpan] = Field(default_factory=list)
    explanation: str = Field(..., min_length=1)
    recommended_action: str = Field(default="Review finding")
    confidence_note: str | None = None
    review_status: ReviewStatus = Field(default=ReviewStatus.OPEN)
    reviewed_by: str | None = None
    review_notes: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class FindingReviewRequest(BaseModel):
    """Human review update for a finding."""

    review_status: ReviewStatus
    reviewed_by: str = Field(..., min_length=1, max_length=128)
    review_notes: str | None = Field(default=None, max_length=2000)


class Alert(BaseModel):
    """Deduplicated operational alert derived from findings (FR-06)."""

    alert_id: str = Field(default_factory=lambda: f"alt-{uuid4().hex[:12]}")
    finding_id: str = Field(..., min_length=1)
    call_id: str = Field(..., min_length=1)
    agent_id: str = Field(default="default-agent", min_length=1)
    tenant_id: str | None = None
    policy_id: str = Field(..., min_length=1)
    severity: Severity
    dedup_key: str = Field(..., min_length=1)
    status: str = Field(default="OPEN")
    occurrences: int = Field(default=1, ge=1)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    last_seen_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AuditRecord(BaseModel):
    """Append-only audit trail entry (FR-07, INV-09)."""

    audit_id: str = Field(default_factory=lambda: f"aud-{uuid4().hex[:12]}")
    entity_type: str = Field(..., min_length=1)
    entity_id: str = Field(..., min_length=1)
    agent_id: str | None = None
    tenant_id: str | None = None
    action: str = Field(..., min_length=1)
    actor: str = Field(default="system")
    outcome: str | None = None
    policy_id: str | None = None
    policy_version: int | None = Field(default=None, ge=1)
    details: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
