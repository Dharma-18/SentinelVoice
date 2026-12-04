"""Versioned policy and invariant definition contracts."""

from datetime import datetime, timezone
from typing import Any
from pydantic import BaseModel, Field, field_validator

from src.schemas.enums import EnforcementAction, RuleType, Severity


class PolicyRuleConfig(BaseModel):
    """Structured configuration for a policy's evaluation logic."""

    rule_key: str = Field(..., min_length=1, max_length=128)
    params: dict[str, Any] = Field(default_factory=dict)


class PolicyDefinition(BaseModel):
    """Configurable, versioned organizational safety policy (FR-03, INV-04)."""

    policy_id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=200)
    description: str = Field(..., min_length=1, max_length=1000)
    category: str = Field(..., min_length=1, max_length=64)
    severity: Severity
    version: int = Field(default=1, ge=1)
    enabled: bool = Field(default=True)
    scope: str = Field(default="agent_utterance", max_length=64)
    applicable_agent_types: list[str] = Field(default_factory=list)
    rule_type: RuleType
    enforcement_action: EnforcementAction = Field(default=EnforcementAction.ALERT)
    invariant_id: str | None = Field(default=None, max_length=32)
    rule_config: PolicyRuleConfig
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("policy_id", "name", "category")
    @classmethod
    def _strip_non_empty(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Field must not be blank.")
        return stripped


class PolicyCreateRequest(BaseModel):
    """Payload to register a new policy."""

    policy_id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=200)
    description: str = Field(..., min_length=1, max_length=1000)
    category: str = Field(..., min_length=1, max_length=64)
    severity: Severity
    enabled: bool = Field(default=True)
    scope: str = Field(default="agent_utterance", max_length=64)
    applicable_agent_types: list[str] = Field(default_factory=list)
    rule_type: RuleType
    enforcement_action: EnforcementAction = Field(default=EnforcementAction.ALERT)
    invariant_id: str | None = Field(default=None, max_length=32)
    rule_config: PolicyRuleConfig


class PolicyUpdateRequest(BaseModel):
    """Payload to update a policy, producing a new immutable version."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, min_length=1, max_length=1000)
    severity: Severity | None = None
    enabled: bool | None = None
    enforcement_action: EnforcementAction | None = None
    rule_config: PolicyRuleConfig | None = None
