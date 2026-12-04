"""SQLite persistence and append-only audit trail (FR-07, INV-09)."""

import hashlib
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
                    raw_call_id TEXT,
                    tenant_id TEXT,
                    data_origin TEXT NOT NULL,
                    state TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    tenant_id TEXT NOT NULL DEFAULT 'default',
                    event_id TEXT NOT NULL,
                    call_id TEXT NOT NULL,
                    sequence_number INTEGER NOT NULL,
                    timestamp TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    fingerprint TEXT,
                    PRIMARY KEY (tenant_id, event_id)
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
                    tenant_id TEXT,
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
                    tenant_id TEXT,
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
                    tenant_id TEXT,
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
            # Migration guard for existing SQLite databases lacking events.fingerprint or tenant-scoped PK
            ev_cols = {r["name"] for r in cur.execute("PRAGMA table_info(events)").fetchall()}
            if "fingerprint" not in ev_cols or "tenant_id" not in ev_cols:
                cur.execute("BEGIN IMMEDIATE;")
                try:
                    if "fingerprint" not in ev_cols:
                        cur.execute("ALTER TABLE events ADD COLUMN fingerprint TEXT;")
                    if "tenant_id" not in ev_cols:
                        cur.execute(
                            """
                            CREATE TABLE events_migrated (
                                tenant_id TEXT NOT NULL DEFAULT 'default',
                                event_id TEXT NOT NULL,
                                call_id TEXT NOT NULL,
                                sequence_number INTEGER NOT NULL,
                                timestamp TEXT NOT NULL,
                                payload_json TEXT NOT NULL,
                                fingerprint TEXT,
                                PRIMARY KEY (tenant_id, event_id)
                            );
                            """
                        )
                        cur.execute(
                            """
                            INSERT INTO events_migrated(tenant_id, event_id, call_id, sequence_number, timestamp, payload_json, fingerprint)
                            SELECT
                                COALESCE(NULLIF(json_extract(payload_json, '$.tenant_id'), ''), 'default'),
                                COALESCE(NULLIF(json_extract(payload_json, '$.event_id'), ''), event_id),
                                call_id,
                                sequence_number,
                                timestamp,
                                payload_json,
                                fingerprint
                            FROM events;
                            """
                        )
                        cur.execute("DROP TABLE events;")
                        cur.execute("ALTER TABLE events_migrated RENAME TO events;")
                        cur.execute("CREATE INDEX IF NOT EXISTS idx_events_call_id ON events(call_id, sequence_number);")
                    self._conn.commit()
                except Exception:
                    self._conn.rollback()
                    raise

            for tbl in ("calls", "findings", "alerts", "audit_logs"):
                tcols = {r["name"] for r in cur.execute(f"PRAGMA table_info({tbl})").fetchall()}
                if "tenant_id" not in tcols:
                    cur.execute(f"ALTER TABLE {tbl} ADD COLUMN tenant_id TEXT;")
                    cur.execute(
                        f"UPDATE {tbl} SET tenant_id = json_extract(payload_json, '$.tenant_id') WHERE tenant_id IS NULL;"
                    )
                if tbl == "calls" and "raw_call_id" not in tcols:
                    cur.execute("ALTER TABLE calls ADD COLUMN raw_call_id TEXT;")
                    cur.execute(
                        "UPDATE calls SET raw_call_id = json_extract(payload_json, '$.call_id') WHERE raw_call_id IS NULL;"
                    )

            cur.executescript(
                """
                CREATE INDEX IF NOT EXISTS idx_calls_tenant_updated ON calls(tenant_id, updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_calls_raw_id ON calls(raw_call_id);
                CREATE INDEX IF NOT EXISTS idx_findings_tenant_created ON findings(tenant_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_alerts_tenant_seen ON alerts(tenant_id, last_seen_at DESC);
                CREATE INDEX IF NOT EXISTS idx_audit_tenant_ts ON audit_logs(tenant_id, timestamp DESC);
                """
            )
            self._conn.commit()

    @staticmethod
    def _compute_fingerprint(event: ConversationEvent) -> str:
        canonical = event.model_dump(mode="json")
        encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def save_event(self, event: ConversationEvent, fingerprint: str | None = None) -> None:
        self.save_events_batch([event], [fingerprint] if fingerprint is not None else None)

    def save_events_batch(
        self, events: list[ConversationEvent], fingerprints: list[str] | None = None
    ) -> None:
        """Persist all events in a single atomic SQLite transaction (all or nothing)."""
        if not events:
            return
        rows = []
        for idx, event in enumerate(events):
            tid = event.tenant_id or "default"
            fp = fingerprints[idx] if fingerprints is not None else self._compute_fingerprint(event)
            rows.append(
                (
                    tid,
                    event.event_id,
                    event.call_id,
                    event.sequence_number,
                    event.timestamp.isoformat(),
                    event.model_dump_json(),
                    fp,
                )
            )
        with self._lock:
            try:
                self._conn.executemany(
                    "INSERT INTO events(tenant_id, event_id, call_id, sequence_number, timestamp, payload_json, fingerprint) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    rows,
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def get_event_fingerprint(self, tenant_id: str | None, event_id: str) -> str | None:
        """Retrieve persisted SHA-256 fingerprint for (tenant_id, event_id), computing if legacy NULL."""
        tid = tenant_id or "default"
        with self._lock:
            row = self._conn.execute(
                "SELECT fingerprint, payload_json FROM events WHERE tenant_id = ? AND event_id = ?",
                (tid, event_id),
            ).fetchone()
        if row is None:
            return None
        if row["fingerprint"]:
            return str(row["fingerprint"])
        ev = ConversationEvent.model_validate_json(row["payload_json"])
        return self._compute_fingerprint(ev)

    def load_all_events(self) -> list[ConversationEvent]:
        with self._lock:
            rows = self._conn.execute("SELECT payload_json FROM events ORDER BY sequence_number ASC").fetchall()
        return [ConversationEvent.model_validate_json(r["payload_json"]) for r in rows]

    def load_recent_events(self, limit: int = 50000) -> list[ConversationEvent]:
        """Load at most the most recent `limit` events for bounded startup seeding."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT payload_json FROM events ORDER BY rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [ConversationEvent.model_validate_json(r["payload_json"]) for r in reversed(rows)]

    def load_call_events(self, call_id: str, tenant_id: str | None = None) -> list[ConversationEvent]:
        """Load all persisted events for (tenant_id, call_id) in deterministic order."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT payload_json FROM events WHERE call_id = ? ORDER BY sequence_number ASC",
                (call_id,),
            ).fetchall()
        events = [ConversationEvent.model_validate_json(r["payload_json"]) for r in rows]
        if tenant_id is not None:
            return [ev for ev in events if ev.tenant_id == tenant_id]
        # Default tenant only (or unique single tenant if no default-tenant events exist)
        default_events = [ev for ev in events if ev.tenant_id is None]
        if default_events:
            return default_events
        tenants = {ev.tenant_id for ev in events}
        if len(tenants) == 1:
            return events
        return []

    def list_call_contexts(
        self,
        tenant_id: str | None = None,
        limit: int = 5000,
        search: str | None = None,
    ) -> list[CallContext]:
        """Return persisted CallContexts ordered by updated_at descending with SQL tenant & search filtering."""
        clauses: list[str] = []
        params: list[Any] = []
        if tenant_id is not None:
            clauses.append("tenant_id = ?")
            params.append(tenant_id)
        if search:
            escaped = search.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
            clauses.append(
                "("
                "LOWER(COALESCE(raw_call_id, json_extract(payload_json, '$.call_id'), '')) LIKE ? ESCAPE '\\' "
                "OR LOWER(COALESCE(json_extract(payload_json, '$.agent_id'), '')) LIKE ? ESCAPE '\\' "
                "OR LOWER(COALESCE(json_extract(payload_json, '$.customer_id'), '')) LIKE ? ESCAPE '\\'"
                ")"
            )
            params.extend([pattern, pattern, pattern])

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT payload_json FROM calls {where} ORDER BY updated_at DESC LIMIT ?"
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [CallContext.model_validate_json(r["payload_json"]) for r in rows]

    def resolve_unique_call_tenant(self, call_id: str) -> tuple[bool, str | None]:
        """Resolve call_id -> tenant_id if and only if call_id maps to exactly one tenant."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT DISTINCT tenant_id FROM calls WHERE raw_call_id = ?",
                (call_id,),
            ).fetchall()
        if len(rows) != 1:
            return (False, None)
        return (True, rows[0]["tenant_id"])

    def count_calls(self, tenant_id: str | None = None) -> int:
        with self._lock:
            if tenant_id is not None:
                return int(self._conn.execute("SELECT COUNT(*) FROM calls WHERE tenant_id = ?", (tenant_id,)).fetchone()[0])
            return int(self._conn.execute("SELECT COUNT(*) FROM calls").fetchone()[0])

    def count_findings(self, tenant_id: str | None = None) -> int:
        with self._lock:
            if tenant_id is not None:
                return int(self._conn.execute("SELECT COUNT(*) FROM findings WHERE tenant_id = ?", (tenant_id,)).fetchone()[0])
            return int(self._conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0])

    def get_analytics_summary(self, tenant_id: str | None = None) -> dict[str, Any]:
        """Compute exact summary counts via SQL aggregates without loading all rows into RAM."""
        where = "WHERE tenant_id = ?" if tenant_id is not None else ""
        params = (tenant_id,) if tenant_id is not None else ()
        with self._lock:
            total_calls = int(self._conn.execute(f"SELECT COUNT(*) FROM calls {where}", params).fetchone()[0])
            sim_clause = "WHERE tenant_id = ? AND data_origin != 'ingested'" if tenant_id is not None else "WHERE data_origin != 'ingested'"
            simulated_calls = int(self._conn.execute(f"SELECT COUNT(*) FROM calls {sim_clause}", params).fetchone()[0])
            total_findings = int(self._conn.execute(f"SELECT COUNT(*) FROM findings {where}", params).fetchone()[0])
            open_clause = (
                "WHERE tenant_id = ? AND review_status = 'OPEN' AND outcome IN ('VIOLATION','UNCERTAIN','NEEDS_REVIEW','PROCESSING_ERROR')"
                if tenant_id is not None
                else "WHERE review_status = 'OPEN' AND outcome IN ('VIOLATION','UNCERTAIN','NEEDS_REVIEW','PROCESSING_ERROR')"
            )
            open_reviews = int(self._conn.execute(f"SELECT COUNT(*) FROM findings {open_clause}", params).fetchone()[0])
            sev_rows = self._conn.execute(f"SELECT severity, COUNT(*) AS cnt FROM findings {where} GROUP BY severity", params).fetchall()
            out_rows = self._conn.execute(f"SELECT outcome, COUNT(*) AS cnt FROM findings {where} GROUP BY outcome", params).fetchall()
            cat_rows = self._conn.execute(f"SELECT category, COUNT(*) AS cnt FROM findings {where} GROUP BY category", params).fetchall()
            pol_rows = self._conn.execute(f"SELECT policy_id, COUNT(*) AS cnt FROM findings {where} GROUP BY policy_id", params).fetchall()
        return {
            "total_calls": total_calls,
            "simulated_calls": simulated_calls,
            "total_findings": total_findings,
            "open_reviews": open_reviews,
            "by_severity": {r["severity"]: int(r["cnt"]) for r in sev_rows},
            "by_outcome": {r["outcome"]: int(r["cnt"]) for r in out_rows},
            "by_category": {r["category"]: int(r["cnt"]) for r in cat_rows},
            "by_policy": {r["policy_id"]: int(r["cnt"]) for r in pol_rows},
        }

    def get_agent_summaries(self, tenant_id: str | None = None) -> list[dict[str, Any]]:
        """Aggregate complete per-agent call and finding summaries in SQL without row-limit truncation."""
        where = "WHERE tenant_id = ?" if tenant_id is not None else ""
        params = (tenant_id,) if tenant_id is not None else ()
        with self._lock:
            call_rows = self._conn.execute(
                f"""
                SELECT
                    json_extract(payload_json, '$.agent_id') AS agent_id,
                    COALESCE(MAX(NULLIF(json_extract(payload_json, '$.agent_type'), '')), 'unspecified') AS agent_type,
                    COUNT(*) AS call_count,
                    COALESCE(SUM(COALESCE(json_array_length(payload_json, '$.events'), 0)), 0) AS event_count,
                    MAX(updated_at) AS last_activity_at
                FROM calls
                {where}
                GROUP BY json_extract(payload_json, '$.agent_id')
                ORDER BY agent_id ASC
                """,
                params,
            ).fetchall()

            tenant_rows = self._conn.execute(
                f"""
                SELECT DISTINCT
                    json_extract(payload_json, '$.agent_id') AS agent_id,
                    tenant_id
                FROM calls
                {where}
                """,
                params,
            ).fetchall()

            origin_rows = self._conn.execute(
                f"""
                SELECT DISTINCT
                    json_extract(payload_json, '$.agent_id') AS agent_id,
                    data_origin
                FROM calls
                {where}
                """,
                params,
            ).fetchall()

            finding_rows = self._conn.execute(
                f"""
                SELECT
                    json_extract(payload_json, '$.agent_id') AS agent_id,
                    COUNT(*) AS findings_count,
                    COALESCE(SUM(CASE WHEN outcome = 'VIOLATION' THEN 1 ELSE 0 END), 0) AS violation_count,
                    COALESCE(SUM(CASE WHEN outcome IN ('UNCERTAIN', 'NEEDS_REVIEW', 'PROCESSING_ERROR') THEN 1 ELSE 0 END), 0) AS uncertain_count
                FROM findings
                {where}
                GROUP BY json_extract(payload_json, '$.agent_id')
                """,
                params,
            ).fetchall()

        tenants_by_agent: dict[str, list[str]] = {}
        for r in tenant_rows:
            if r["tenant_id"]:
                tenants_by_agent.setdefault(r["agent_id"], []).append(r["tenant_id"])

        origins_by_agent: dict[str, list[str]] = {}
        for r in origin_rows:
            if r["data_origin"]:
                origins_by_agent.setdefault(r["agent_id"], []).append(r["data_origin"])

        findings_by_agent: dict[str, sqlite3.Row] = {r["agent_id"]: r for r in finding_rows}

        summaries: list[dict[str, Any]] = []
        for r in call_rows:
            aid = r["agent_id"]
            frow = findings_by_agent.get(aid)
            summaries.append(
                {
                    "agent_id": aid,
                    "agent_type": r["agent_type"],
                    "tenant_ids": sorted(tenants_by_agent.get(aid, [])),
                    "call_count": int(r["call_count"]),
                    "event_count": int(r["event_count"]),
                    "findings_count": int(frow["findings_count"]) if frow else 0,
                    "violation_count": int(frow["violation_count"]) if frow else 0,
                    "uncertain_count": int(frow["uncertain_count"]) if frow else 0,
                    "data_origins": sorted(origins_by_agent.get(aid, [])),
                    "last_activity_at": r["last_activity_at"],
                }
            )
        return summaries

    def save_call_context(self, ctx: CallContext) -> None:
        context_key = f"{ctx.tenant_id or 'default'}::{ctx.call_id}"
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO calls(call_id, raw_call_id, tenant_id, data_origin, state, updated_at, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(call_id) DO UPDATE SET
                    raw_call_id=excluded.raw_call_id,
                    tenant_id=excluded.tenant_id,
                    state=excluded.state,
                    updated_at=excluded.updated_at,
                    payload_json=excluded.payload_json
                """,
                (
                    context_key,
                    ctx.call_id,
                    ctx.tenant_id,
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
                INSERT INTO findings(finding_id, call_id, tenant_id, policy_id, outcome, severity, category, review_status, created_at, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(finding_id) DO UPDATE SET
                    tenant_id=excluded.tenant_id,
                    review_status=excluded.review_status,
                    payload_json=excluded.payload_json
                """,
                (
                    finding.finding_id,
                    finding.call_id,
                    finding.tenant_id,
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
        if tenant_id is not None:
            clauses.append("tenant_id = ?")
            params.append(tenant_id)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT payload_json FROM findings {where} ORDER BY created_at DESC LIMIT ?"
        params.append(limit)

        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [Finding.model_validate_json(r["payload_json"]) for r in rows]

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
                INSERT INTO alerts(alert_id, dedup_key, tenant_id, status, severity, last_seen_at, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(alert_id) DO UPDATE SET
                    tenant_id=excluded.tenant_id,
                    status=excluded.status,
                    last_seen_at=excluded.last_seen_at,
                    payload_json=excluded.payload_json
                """,
                (
                    alert.alert_id,
                    alert.dedup_key,
                    alert.tenant_id,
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
            if tenant_id is not None:
                rows = self._conn.execute(
                    "SELECT payload_json FROM alerts WHERE tenant_id = ? ORDER BY last_seen_at DESC LIMIT ?",
                    (tenant_id, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT payload_json FROM alerts ORDER BY last_seen_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [Alert.model_validate_json(r["payload_json"]) for r in rows]

    def get_alert(self, alert_id: str) -> Alert | None:
        with self._lock:
            row = self._conn.execute("SELECT payload_json FROM alerts WHERE alert_id = ?", (alert_id,)).fetchone()
        return Alert.model_validate_json(row["payload_json"]) if row else None

    def append_audit(self, record: AuditRecord) -> None:
        """Append an immutable audit record."""
        with self._lock:
            self._conn.execute(
                "INSERT INTO audit_logs(audit_id, entity_type, entity_id, tenant_id, action, timestamp, payload_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    record.audit_id,
                    record.entity_type,
                    record.entity_id,
                    record.tenant_id,
                    record.action,
                    record.timestamp.isoformat(),
                    record.model_dump_json(),
                ),
            )
            self._conn.commit()

    def list_audit_logs(
        self, entity_id: str | None = None, tenant_id: str | None = None, limit: int = 200
    ) -> list[AuditRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if entity_id:
            clauses.append("entity_id = ?")
            params.append(entity_id)
        if tenant_id is not None:
            clauses.append("tenant_id = ?")
            params.append(tenant_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT payload_json FROM audit_logs {where} ORDER BY timestamp DESC LIMIT ?"
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [AuditRecord.model_validate_json(r["payload_json"]) for r in rows]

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
