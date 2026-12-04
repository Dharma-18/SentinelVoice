"""SQLite persistence and append-only audit trail (FR-07, INV-09)."""

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.schemas import (
    Alert,
    AuditRecord,
    CallContext,
    ConversationEvent,
    Finding,
    PolicyDefinition,
    QuarantinedEvent,
    ReviewStatus,
)


class AuditStore:
    """Durable SQLite (WAL) store for calls, events, policies, findings, alerts, and audit logs."""

    def __init__(self, db_path: str = "sentinelvoice.db") -> None:
        self._db_path = db_path
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA synchronous=NORMAL;")
            cur.executescript(
                """
                CREATE TABLE IF NOT EXISTS calls (
                    call_id TEXT PRIMARY KEY,
                    data_origin TEXT NOT NULL,
                    state TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    event_id TEXT PRIMARY KEY,
                    call_id TEXT NOT NULL,
                    sequence_number INTEGER NOT NULL,
                    timestamp TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_events_call_id ON events(call_id, sequence_number);

                CREATE TABLE IF NOT EXISTS policies (
                    policy_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    enabled INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    PRIMARY KEY (policy_id, version)
                );

                CREATE TABLE IF NOT EXISTS findings (
                    finding_id TEXT PRIMARY KEY,
                    call_id TEXT NOT NULL,
                    policy_id TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    category TEXT NOT NULL,
                    review_status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_findings_call ON findings(call_id);
                CREATE INDEX IF NOT EXISTS idx_findings_sev ON findings(severity, outcome);

                CREATE TABLE IF NOT EXISTS alerts (
                    alert_id TEXT PRIMARY KEY,
                    dedup_key TEXT NOT NULL,
                    status TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_alerts_dedup ON alerts(dedup_key, status);

                CREATE TABLE IF NOT EXISTS audit_logs (
                    audit_id TEXT PRIMARY KEY,
                    entity_type TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_audit_entity ON audit_logs(entity_type, entity_id);

                CREATE TABLE IF NOT EXISTS quarantined_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT,
                    call_id TEXT,
                    reason TEXT NOT NULL,
                    quarantined_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS benchmark_runs (
                    run_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                """
            )
            self._conn.commit()

    def save_event(self, event: ConversationEvent) -> None:
        event_key = f"{event.tenant_id or 'default'}::{event.event_id}"
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO events(event_id, call_id, sequence_number, timestamp, payload_json) VALUES (?, ?, ?, ?, ?)",
                (
                    event_key,
                    event.call_id,
                    event.sequence_number,
                    event.timestamp.isoformat(),
                    event.model_dump_json(),
                ),
            )
            self._conn.commit()

    def load_all_events(self) -> list[ConversationEvent]:
        with self._lock:
            rows = self._conn.execute("SELECT payload_json FROM events ORDER BY sequence_number ASC").fetchall()
        return [ConversationEvent.model_validate_json(r["payload_json"]) for r in rows]

    def save_call_context(self, ctx: CallContext) -> None:
        context_key = f"{ctx.tenant_id or 'default'}::{ctx.call_id}"
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO calls(call_id, data_origin, state, updated_at, payload_json)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(call_id) DO UPDATE SET
                    state=excluded.state,
                    updated_at=excluded.updated_at,
                    payload_json=excluded.payload_json
                """,
                (
                    context_key,
                    ctx.data_origin.value,
                    ctx.state.value,
                    ctx.updated_at.isoformat(),
                    ctx.model_dump_json(),
                ),
            )
            self._conn.commit()

    def save_policy(self, policy: PolicyDefinition) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO policies(policy_id, version, enabled, payload_json) VALUES (?, ?, ?, ?)",
                (policy.policy_id, policy.version, 1 if policy.enabled else 0, policy.model_dump_json()),
            )
            self._conn.commit()

    def load_all_policies(self) -> list[PolicyDefinition]:
        with self._lock:
            rows = self._conn.execute("SELECT payload_json FROM policies ORDER BY policy_id, version").fetchall()
        return [PolicyDefinition.model_validate_json(r["payload_json"]) for r in rows]

    def save_finding(self, finding: Finding) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO findings(finding_id, call_id, policy_id, outcome, severity, category, review_status, created_at, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(finding_id) DO UPDATE SET
                    review_status=excluded.review_status,
                    payload_json=excluded.payload_json
                """,
                (
                    finding.finding_id,
                    finding.call_id,
                    finding.policy_id,
                    finding.outcome.value,
                    finding.severity.value,
                    finding.category,
                    finding.review_status.value,
                    finding.created_at.isoformat(),
                    finding.model_dump_json(),
                ),
            )
            self._conn.commit()

    def get_finding(self, finding_id: str) -> Finding | None:
        with self._lock:
            row = self._conn.execute("SELECT payload_json FROM findings WHERE finding_id = ?", (finding_id,)).fetchone()
        return Finding.model_validate_json(row["payload_json"]) if row else None

    def list_findings(
        self,
        call_id: str | None = None,
        severity: str | None = None,
        outcome: str | None = None,
        category: str | None = None,
        tenant_id: str | None = None,
        limit: int = 200,
    ) -> list[Finding]:
        clauses: list[str] = []
        params: list[Any] = []
        if call_id:
            clauses.append("call_id = ?")
            params.append(call_id)
        if severity:
            clauses.append("severity = ?")
            params.append(severity)
        if outcome:
            clauses.append("outcome = ?")
            params.append(outcome)
        if category:
            clauses.append("category = ?")
            params.append(category)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT payload_json FROM findings {where} ORDER BY created_at DESC LIMIT ?"
        params.append(limit)

        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        results = [Finding.model_validate_json(r["payload_json"]) for r in rows]
        if tenant_id is not None:
            results = [f for f in results if f.tenant_id == tenant_id]
        return results

    def update_finding_review(
        self,
        finding_id: str,
        review_status: ReviewStatus,
        reviewed_by: str,
        review_notes: str | None,
    ) -> Finding | None:
        finding = self.get_finding(finding_id)
        if finding is None:
            return None
        finding.review_status = review_status
        finding.reviewed_by = reviewed_by
        finding.review_notes = review_notes
        finding.updated_at = datetime.now(timezone.utc)
        self.save_finding(finding)
        self.append_audit(
            AuditRecord(
                entity_type="finding",
                entity_id=finding_id,
                agent_id=finding.agent_id,
                tenant_id=finding.tenant_id,
                action="REVIEW_UPDATED",
                actor=reviewed_by,
                outcome=review_status.value,
                policy_id=finding.policy_id,
                policy_version=finding.policy_version,
                details={"notes": review_notes or ""},
            )
        )
        return finding

    def save_alert(self, alert: Alert) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO alerts(alert_id, dedup_key, status, severity, last_seen_at, payload_json)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(alert_id) DO UPDATE SET
                    status=excluded.status,
                    last_seen_at=excluded.last_seen_at,
                    payload_json=excluded.payload_json
                """,
                (
                    alert.alert_id,
                    alert.dedup_key,
                    alert.status,
                    alert.severity.value,
                    alert.last_seen_at.isoformat(),
                    alert.model_dump_json(),
                ),
            )
            self._conn.commit()

    def get_open_alert_by_dedup(self, dedup_key: str) -> Alert | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload_json FROM alerts WHERE dedup_key = ? AND status = 'OPEN' LIMIT 1",
                (dedup_key,),
            ).fetchone()
        return Alert.model_validate_json(row["payload_json"]) if row else None

    def list_alerts(self, tenant_id: str | None = None, limit: int = 100) -> list[Alert]:
        with self._lock:
            rows = self._conn.execute("SELECT payload_json FROM alerts ORDER BY last_seen_at DESC LIMIT ?", (limit,)).fetchall()
        alerts = [Alert.model_validate_json(r["payload_json"]) for r in rows]
        if tenant_id is not None:
            alerts = [a for a in alerts if a.tenant_id == tenant_id]
        return alerts

    def get_alert(self, alert_id: str) -> Alert | None:
        with self._lock:
            row = self._conn.execute("SELECT payload_json FROM alerts WHERE alert_id = ?", (alert_id,)).fetchone()
        return Alert.model_validate_json(row["payload_json"]) if row else None

    def append_audit(self, record: AuditRecord) -> None:
        """Append an immutable audit record."""
        with self._lock:
            self._conn.execute(
                "INSERT INTO audit_logs(audit_id, entity_type, entity_id, action, timestamp, payload_json) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    record.audit_id,
                    record.entity_type,
                    record.entity_id,
                    record.action,
                    record.timestamp.isoformat(),
                    record.model_dump_json(),
                ),
            )
            self._conn.commit()

    def list_audit_logs(
        self, entity_id: str | None = None, tenant_id: str | None = None, limit: int = 200
    ) -> list[AuditRecord]:
        with self._lock:
            if entity_id:
                rows = self._conn.execute(
                    "SELECT payload_json FROM audit_logs WHERE entity_id = ? ORDER BY timestamp DESC LIMIT ?",
                    (entity_id, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT payload_json FROM audit_logs ORDER BY timestamp DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        records = [AuditRecord.model_validate_json(r["payload_json"]) for r in rows]
        if tenant_id is not None:
            records = [r for r in records if r.tenant_id == tenant_id]
        return records

    def save_quarantined(self, q: QuarantinedEvent) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO quarantined_events(event_id, call_id, reason, quarantined_at, payload_json) VALUES (?, ?, ?, ?, ?)",
                (q.event_id, q.call_id, q.reason, q.quarantined_at.isoformat(), q.model_dump_json()),
            )
            self._conn.commit()

    def list_quarantined(self, limit: int = 100) -> list[QuarantinedEvent]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT payload_json FROM quarantined_events ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [QuarantinedEvent.model_validate_json(r["payload_json"]) for r in rows]

    def save_benchmark_run(self, run_id: str, payload: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO benchmark_runs(run_id, created_at, payload_json) VALUES (?, ?, ?)",
                (run_id, datetime.now(timezone.utc).isoformat(), json.dumps(payload)),
            )
            self._conn.commit()

    def list_benchmark_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT payload_json FROM benchmark_runs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [json.loads(r["payload_json"]) for r in rows]

    def close(self) -> None:
        with self._lock:
            self._conn.close()
