"""Event, call context, and ingestion contracts."""

from datetime import datetime, timezone
from typing import Any
from pydantic import BaseModel, Field, field_validator

from src.schemas.enums import (
    CallProcessingState,
    DataOrigin,
    EventType,
    Speaker,
    ToolStatus,
)


def _ensure_utc(dt: datetime) -> datetime:
    """Normalize naive or offset-aware datetimes to UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class ToolResult(BaseModel):
    """Authoritative outcome from an external tool or backend API."""

    tool_name: str = Field(..., min_length=1, max_length=128)
    operation_id: str | None = Field(default=None, max_length=128)
    status: ToolStatus
    payload: dict[str, Any] = Field(default_factory=dict)
    error_code: str | None = None
    latency_ms: float | None = Field(default=None, ge=0.0)


class ConversationEvent(BaseModel):
    """Single normalized event within a voice-agent call."""

    event_id: str = Field(..., min_length=1, max_length=128)
    call_id: str = Field(..., min_length=1, max_length=128)
    agent_id: str = Field(default="default-agent", min_length=1, max_length=128)
    agent_type: str | None = Field(default=None, max_length=64)
    tenant_id: str | None = Field(default=None, max_length=128)
    operation_id: str | None = Field(default=None, max_length=128)
    sequence_number: int = Field(..., ge=0)
    timestamp: datetime
    speaker: Speaker
    event_type: EventType
    text: str = Field(default="")
    asr_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    tool_result: ToolResult | None = None
    customer_id: str | None = Field(default=None, max_length=128)
    metadata: dict[str, Any] = Field(default_factory=dict)
    data_origin: DataOrigin = Field(default=DataOrigin.INGESTED)

    @field_validator("event_id", "call_id")
    @classmethod
    def _must_not_be_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Identifier must not be blank or whitespace.")
        return stripped

    @field_validator("timestamp")
    @classmethod
    def _normalize_timestamp(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class IngestionBatchRequest(BaseModel):
    """Batch ingestion payload accepting one or more raw event dicts."""

    events: list[dict[str, Any]] = Field(..., min_length=1, max_length=5000)


class QuarantinedEvent(BaseModel):
    """Malformed or conflicting event preserved for auditability (INV-09)."""

    raw_payload: dict[str, Any]
    reason: str
    call_id: str | None = None
    event_id: str | None = None
    quarantined_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class IngestionResult(BaseModel):
    """Outcome summary for an ingestion call or batch."""

    accepted_count: int = Field(default=0, ge=0)
    duplicate_count: int = Field(default=0, ge=0)
    quarantined_count: int = Field(default=0, ge=0)
    accepted_event_ids: list[str] = Field(default_factory=list)
    duplicate_event_ids: list[str] = Field(default_factory=list)
    quarantined: list[QuarantinedEvent] = Field(default_factory=list)


class CallContext(BaseModel):
    """Reconstructed, isolated conversation state for a single call_id (INV-01)."""

    call_id: str
    agent_id: str = Field(default="default-agent", min_length=1, max_length=128)
    agent_type: str | None = Field(default=None, max_length=64)
    tenant_id: str | None = None
    customer_id: str | None = None
    state: CallProcessingState = Field(default=CallProcessingState.ACTIVE)
    events: list[ConversationEvent] = Field(default_factory=list)
    authoritative_state: dict[str, Any] = Field(default_factory=dict)
    tool_history: list[ToolResult] = Field(default_factory=list)
    missing_sequences: list[int] = Field(default_factory=list)
    out_of_order_detected: bool = False
    data_origin: DataOrigin = Field(default=DataOrigin.INGESTED)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
