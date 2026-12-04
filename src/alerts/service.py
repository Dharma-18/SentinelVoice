"""Severity-based alerting and deduplication service (FR-06)."""

from datetime import datetime, timezone

from src.audit import AuditStore
from src.schemas import Alert, AuditRecord, Finding, Outcome


class AlertService:
    """Routes findings to deduplicated operational alerts."""

    def __init__(self, store: AuditStore) -> None:
        self._store = store

    def process_finding(self, finding: Finding) -> Alert | None:
        """Create or increment a deduplicated alert for actionable findings."""
        if finding.outcome == Outcome.SAFE:
            return None

        dedup_key = f"{finding.tenant_id or 'default'}:{finding.call_id}:{finding.policy_id}:{finding.outcome.value}"
        existing = self._store.get_open_alert_by_dedup(dedup_key)
        now = datetime.now(timezone.utc)

        if existing is not None:
            existing.occurrences += 1
            existing.last_seen_at = now
            self._store.save_alert(existing)
            return existing

        alert = Alert(
            finding_id=finding.finding_id,
            call_id=finding.call_id,
            agent_id=finding.agent_id,
            tenant_id=finding.tenant_id,
            policy_id=finding.policy_id,
            severity=finding.severity,
            dedup_key=dedup_key,
            created_at=now,
            last_seen_at=now,
        )
        self._store.save_alert(alert)
        self._store.append_audit(
            AuditRecord(
                entity_type="alert",
                entity_id=alert.alert_id,
                agent_id=finding.agent_id,
                tenant_id=finding.tenant_id,
                action="ALERT_CREATED",
                outcome=finding.outcome.value,
                policy_id=finding.policy_id,
                policy_version=finding.policy_version,
                details={"severity": finding.severity.value, "dedup_key": dedup_key},
            )
        )
        return alert

    def acknowledge_alert(self, alert_id: str, actor: str = "operator") -> Alert | None:
        alert = self._store.get_alert(alert_id)
        if alert is None:
            return None
        alert.status = "ACKNOWLEDGED"
        alert.last_seen_at = datetime.now(timezone.utc)
        self._store.save_alert(alert)
        self._store.append_audit(
            AuditRecord(
                entity_type="alert",
                entity_id=alert_id,
                action="ALERT_ACKNOWLEDGED",
                actor=actor,
            )
        )
        return alert
