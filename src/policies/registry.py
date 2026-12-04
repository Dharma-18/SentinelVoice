"""Versioned policy registry (FR-03, INV-04, RULE 05)."""

from datetime import datetime, timezone
import threading

from src.schemas import (
    PolicyCreateRequest,
    PolicyDefinition,
    PolicyUpdateRequest,
)


class PolicyRegistry:
    """In-memory versioned policy store with immutable version history."""

    def __init__(self, initial_policies: list[PolicyDefinition] | None = None) -> None:
        self._lock = threading.RLock()
        self._versions: dict[str, list[PolicyDefinition]] = {}
        if initial_policies:
            for policy in initial_policies:
                self._versions.setdefault(policy.policy_id, []).append(policy)

    def register_policy(self, req: PolicyCreateRequest) -> PolicyDefinition:
        """Register a brand-new policy at version 1."""
        with self._lock:
            if req.policy_id in self._versions:
                raise ValueError(f"Policy '{req.policy_id}' already exists. Use update_policy to create a new version.")
            now = datetime.now(timezone.utc)
            policy = PolicyDefinition.model_validate(
                {
                    **req.model_dump(),
                    "version": 1,
                    "created_at": now,
                    "updated_at": now,
                }
            )
            self._versions[policy.policy_id] = [policy]
            return policy.model_copy(deep=True)

    def update_policy(self, policy_id: str, req: PolicyUpdateRequest) -> PolicyDefinition:
        """Create a new immutable, fully validated version of an existing policy."""
        with self._lock:
            history = self._versions.get(policy_id)
            if not history:
                raise KeyError(f"Policy '{policy_id}' not found.")
            latest = history[-1]
            updates = req.model_dump(exclude_none=True)
            now = datetime.now(timezone.utc)
            merged = {
                **latest.model_dump(),
                **updates,
                "version": latest.version + 1,
                "updated_at": now,
            }
            new_version = PolicyDefinition.model_validate(merged)
            history.append(new_version)
            return new_version.model_copy(deep=True)

    def get_policy(self, policy_id: str, version: int | None = None) -> PolicyDefinition | None:
        """Fetch a specific policy version, or the latest version if version is None."""
        with self._lock:
            history = self._versions.get(policy_id)
            if not history:
                return None
            if version is None:
                return history[-1].model_copy(deep=True)
            for item in history:
                if item.version == version:
                    return item.model_copy(deep=True)
            return None

    def get_active_policies(self, agent_type: str | None = None) -> list[PolicyDefinition]:
        """Return the latest version of enabled policies applicable to agent_type.

        An empty `applicable_agent_types` list denotes a global policy that applies
        to all agents. When `agent_type` is provided, policies scoped to other
        agent types are excluded.
        """
        with self._lock:
            active: list[PolicyDefinition] = []
            for hist in self._versions.values():
                latest = hist[-1]
                if not latest.enabled:
                    continue
                if latest.applicable_agent_types and agent_type is not None:
                    if agent_type not in latest.applicable_agent_types:
                        continue
                active.append(latest.model_copy(deep=True))
            return sorted(active, key=lambda p: p.policy_id)

    def list_policies(self, include_history: bool = False) -> list[PolicyDefinition]:
        """Return latest policies, or all historical versions if include_history=True."""
        with self._lock:
            if include_history:
                all_items = [p.model_copy(deep=True) for hist in self._versions.values() for p in hist]
                return sorted(all_items, key=lambda p: (p.policy_id, p.version))
            latest = [hist[-1].model_copy(deep=True) for hist in self._versions.values()]
            return sorted(latest, key=lambda p: p.policy_id)

    def seed_policy(self, policy: PolicyDefinition) -> None:
        """Load a pre-existing policy version (e.g., from persistence)."""
        with self._lock:
            history = self._versions.setdefault(policy.policy_id, [])
            if not any(p.version == policy.version for p in history):
                history.append(policy.model_copy(deep=True))
                history.sort(key=lambda p: p.version)
