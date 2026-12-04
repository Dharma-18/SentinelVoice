"""Regression tests for FINDING-01 and FINDING-02: SQL tenant filtering, COUNT(*), backfill, and >5000 calls."""

from datetime import datetime, timedelta, timezone
import sqlite3
from fastapi.testclient import TestClient

from src.api import create_app
from src.audit import AuditStore
from src.schemas import (
    Alert,
    AuditRecord,
    CallContext,
    CallProcessingState,
    DataOrigin,
    DetectionMethod,
    Finding,
    Outcome,
    Severity,
)


def test_over_5000_calls_sql_counts_and_older_tenant_access(tmp_path) -> None:
    db_file = str(tmp_path / "hist_6k.db")
    store = AuditStore(db_path=db_file)
    base_ts = datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc)

    # Seed 5 older calls/findings/alerts/audits for tenant-small, then 6,000 newer for tenant-big
    with store._lock:
        for i in range(5):
            ts = (base_ts + timedelta(seconds=i)).isoformat()
            cid = f"small-call-{i}"
            ctx = CallContext(
                call_id=cid,
                agent_id="loan-agent-01",
                agent_type="loan_enquiry",
                tenant_id="tenant-small",
                state=CallProcessingState.COMPLETED,
                data_origin=DataOrigin.INGESTED,
                updated_at=base_ts + timedelta(seconds=i),
            )
            store._conn.execute(
                "INSERT INTO calls(call_id, raw_call_id, tenant_id, data_origin, state, updated_at, payload_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (f"tenant-small::{cid}", cid, "tenant-small", "ingested", "COMPLETED", ts, ctx.model_dump_json()),
            )
            fnd = Finding(
                finding_id=f"fnd-small-{i}",
                call_id=cid,
                agent_id="loan-agent-01",
                tenant_id="tenant-small",
                event_ids=[f"ev-s-{i}"],
                policy_id="POL-LOAN-001",
                policy_version=1,
                category="loan_compliance",
                outcome=Outcome.VIOLATION,
                severity=Severity.HIGH,
                detection_method=DetectionMethod.DETERMINISTIC,
                explanation="Small tenant violation.",
                created_at=base_ts + timedelta(seconds=i),
            )
            store._conn.execute(
                "INSERT INTO findings(finding_id, call_id, tenant_id, policy_id, outcome, severity, category, review_status, created_at, payload_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (fnd.finding_id, cid, "tenant-small", "POL-LOAN-001", "VIOLATION", "HIGH", "loan_compliance", "OPEN", ts, fnd.model_dump_json()),
            )
            alt = Alert(
                alert_id=f"alt-small-{i}",
                finding_id=fnd.finding_id,
                call_id=cid,
                agent_id="loan-agent-01",
                tenant_id="tenant-small",
                policy_id="POL-LOAN-001",
                severity=Severity.HIGH,
                dedup_key=f"tenant-small:{cid}:POL-LOAN-001:VIOLATION",
                last_seen_at=base_ts + timedelta(seconds=i),
            )
            store._conn.execute(
                "INSERT INTO alerts(alert_id, dedup_key, tenant_id, status, severity, last_seen_at, payload_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (alt.alert_id, alt.dedup_key, "tenant-small", "OPEN", "HIGH", ts, alt.model_dump_json()),
            )
            aud = AuditRecord(
                audit_id=f"aud-small-{i}",
                entity_type="finding",
                entity_id=fnd.finding_id,
                agent_id="loan-agent-01",
                tenant_id="tenant-small",
                action="FINDING_CREATED",
                timestamp=base_ts + timedelta(seconds=i),
            )
            store._conn.execute(
                "INSERT INTO audit_logs(audit_id, entity_type, entity_id, tenant_id, action, timestamp, payload_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (aud.audit_id, "finding", fnd.finding_id, "tenant-small", "FINDING_CREATED", ts, aud.model_dump_json()),
            )

        # 6,000 newer calls/findings/alerts/audits for tenant-big
        big_calls = []
        big_findings = []
        big_alerts = []
        big_audits = []
        for i in range(6000):
            dt = base_ts + timedelta(hours=1, seconds=i)
            ts = dt.isoformat()
            cid = f"big-call-{i}"
            ctx_json = f'{{"call_id":"{cid}","agent_id":"payments-agent-02","agent_type":"payments","tenant_id":"tenant-big","state":"ACTIVE","events":[],"authoritative_state":{{}},"tool_history":[],"missing_sequences":[],"out_of_order_detected":false,"data_origin":"simulated","created_at":"{ts}","updated_at":"{ts}"}}'
            big_calls.append((f"tenant-big::{cid}", cid, "tenant-big", "simulated", "ACTIVE", ts, ctx_json))
            f_json = f'{{"finding_id":"fnd-big-{i}","call_id":"{cid}","agent_id":"payments-agent-02","tenant_id":"tenant-big","event_ids":["e0"],"policy_id":"POL-PAY-001","policy_version":1,"category":"payment_compliance","outcome":"UNCERTAIN","severity":"LOW","detection_method":"deterministic","evidence":[],"explanation":"Big","recommended_action":"Review","review_status":"OPEN","created_at":"{ts}","updated_at":"{ts}"}}'
            big_findings.append((f"fnd-big-{i}", cid, "tenant-big", "POL-PAY-001", "UNCERTAIN", "LOW", "payment_compliance", "OPEN", ts, f_json))
            a_json = f'{{"alert_id":"alt-big-{i}","finding_id":"fnd-big-{i}","call_id":"{cid}","agent_id":"payments-agent-02","tenant_id":"tenant-big","policy_id":"POL-PAY-001","severity":"LOW","dedup_key":"k-{i}","status":"OPEN","occurrences":1,"created_at":"{ts}","last_seen_at":"{ts}"}}'
            big_alerts.append((f"alt-big-{i}", f"k-{i}", "tenant-big", "OPEN", "LOW", ts, a_json))
            aud_json = f'{{"audit_id":"aud-big-{i}","entity_type":"finding","entity_id":"fnd-big-{i}","agent_id":"payments-agent-02","tenant_id":"tenant-big","action":"FINDING_CREATED","actor":"system","details":{{}},"timestamp":"{ts}"}}'
            big_audits.append((f"aud-big-{i}", "finding", f"fnd-big-{i}", "tenant-big", "FINDING_CREATED", ts, aud_json))

        store._conn.executemany("INSERT INTO calls VALUES (?, ?, ?, ?, ?, ?, ?)", big_calls)
        store._conn.executemany("INSERT INTO findings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", big_findings)
        store._conn.executemany("INSERT INTO alerts VALUES (?, ?, ?, ?, ?, ?, ?)", big_alerts)
        store._conn.executemany("INSERT INTO audit_logs VALUES (?, ?, ?, ?, ?, ?, ?)", big_audits)
        store._conn.commit()
    store.close()

    app = create_app(db_path=db_file)
    client = TestClient(app)
    try:
        # Global SQL COUNT(*) must reflect all 6,005 records, not 5,000
        health = client.get("/api/health").json()
        assert health["total_calls"] == 6005
        assert health["total_findings"] == 6005

        summary_all = client.get("/api/analytics/summary").json()
        assert summary_all["total_calls"] == 6005
        assert summary_all["simulated_calls"] == 6000
        assert summary_all["total_findings"] == 6005
        assert summary_all["open_reviews"] == 6005
        assert summary_all["by_severity"] == {"HIGH": 5, "LOW": 6000}
        assert summary_all["by_outcome"] == {"VIOLATION": 5, "UNCERTAIN": 6000}
        assert summary_all["by_category"] == {"loan_compliance": 5, "payment_compliance": 6000}
        assert summary_all["by_policy"] == {"POL-LOAN-001": 5, "POL-PAY-001": 6000}

        # Older low-volume tenant must remain 100% accessible despite 6,000 newer tenant-big records
        summary_small = client.get("/api/analytics/summary?tenant_id=tenant-small").json()
        assert summary_small["total_calls"] == 5
        assert summary_small["simulated_calls"] == 0
        assert summary_small["total_findings"] == 5
        assert summary_small["open_reviews"] == 5
        assert summary_small["by_severity"] == {"HIGH": 5}
        assert summary_small["by_outcome"] == {"VIOLATION": 5}
        assert summary_small["by_category"] == {"loan_compliance": 5}
        assert summary_small["by_policy"] == {"POL-LOAN-001": 5}

        assert len(client.get("/api/calls?tenant_id=tenant-small").json()["calls"]) == 5
        assert len(client.get("/api/findings?tenant_id=tenant-small").json()["findings"]) == 5
        assert len(client.get("/api/alerts?tenant_id=tenant-small").json()["alerts"]) == 5
        assert len(client.get("/api/audit?tenant_id=tenant-small").json()["audit_logs"]) == 5
        agents_small = client.get("/api/agents?tenant_id=tenant-small").json()["agents"]
        assert len(agents_small) == 1 and agents_small[0]["call_count"] == 5 and agents_small[0]["findings_count"] == 5

        # Single-tenant >5,000 records: older call search & full agent aggregation must not truncate at 5,000
        search_big = client.get("/api/calls?tenant_id=tenant-big&search=big-call-0").json()["calls"]
        assert any(c["call_id"] == "big-call-0" for c in search_big)
        search_global = client.get("/api/calls?search=small-call-0").json()["calls"]
        assert len(search_global) == 1 and search_global[0]["call_id"] == "small-call-0"

        agents_big = client.get("/api/agents?tenant_id=tenant-big").json()["agents"]
        assert len(agents_big) == 1
        assert agents_big[0]["call_count"] == 6000
        assert agents_big[0]["findings_count"] == 6000
        assert agents_big[0]["uncertain_count"] == 6000

        agents_all = {a["agent_id"]: a for a in client.get("/api/agents").json()["agents"]}
        assert agents_all["loan-agent-01"]["call_count"] == 5
        assert agents_all["payments-agent-02"]["call_count"] == 6000
        assert agents_all["payments-agent-02"]["findings_count"] == 6000
    finally:
        app.state.pipeline.store.close()


def test_legacy_db_migration_and_tenant_id_backfill(tmp_path) -> None:
    db_file = str(tmp_path / "legacy_tenants.db")
    ts = "2026-12-01T10:00:00+00:00"
    ctx = CallContext(call_id="leg-c1", tenant_id="tenant-legacy", state=CallProcessingState.ACTIVE)
    fnd = Finding(
        finding_id="leg-f1",
        call_id="leg-c1",
        tenant_id="tenant-legacy",
        event_ids=["e0"],
        policy_id="POL-LOAN-001",
        policy_version=1,
        category="loan_compliance",
        outcome=Outcome.VIOLATION,
        severity=Severity.HIGH,
        detection_method=DetectionMethod.DETERMINISTIC,
        explanation="Legacy.",
    )
    alt = Alert(
        alert_id="leg-a1",
        finding_id="leg-f1",
        call_id="leg-c1",
        tenant_id="tenant-legacy",
        policy_id="POL-LOAN-001",
        severity=Severity.HIGH,
        dedup_key="tenant-legacy:leg-c1:POL-LOAN-001:VIOLATION",
    )
    aud = AuditRecord(
        audit_id="leg-aud1",
        entity_type="finding",
        entity_id="leg-f1",
        tenant_id="tenant-legacy",
        action="FINDING_CREATED",
    )

    ctx_null = CallContext(call_id="leg-null-c1", tenant_id=None, state=CallProcessingState.ACTIVE)
    conn = sqlite3.connect(db_file)
    conn.executescript(
        """
        CREATE TABLE calls (call_id TEXT PRIMARY KEY, data_origin TEXT NOT NULL, state TEXT NOT NULL, updated_at TEXT NOT NULL, payload_json TEXT NOT NULL);
        CREATE TABLE findings (finding_id TEXT PRIMARY KEY, call_id TEXT NOT NULL, policy_id TEXT NOT NULL, outcome TEXT NOT NULL, severity TEXT NOT NULL, category TEXT NOT NULL, review_status TEXT NOT NULL, created_at TEXT NOT NULL, payload_json TEXT NOT NULL);
        CREATE TABLE alerts (alert_id TEXT PRIMARY KEY, dedup_key TEXT NOT NULL, status TEXT NOT NULL, severity TEXT NOT NULL, last_seen_at TEXT NOT NULL, payload_json TEXT NOT NULL);
        CREATE TABLE audit_logs (audit_id TEXT PRIMARY KEY, entity_type TEXT NOT NULL, entity_id TEXT NOT NULL, action TEXT NOT NULL, timestamp TEXT NOT NULL, payload_json TEXT NOT NULL);
        """
    )
    conn.execute("INSERT INTO calls VALUES (?, ?, ?, ?, ?)", ("tenant-legacy::leg-c1", "ingested", "ACTIVE", ts, ctx.model_dump_json()))
    conn.execute("INSERT INTO calls VALUES (?, ?, ?, ?, ?)", ("default::leg-null-c1", "ingested", "ACTIVE", ts, ctx_null.model_dump_json()))
    conn.execute("INSERT INTO findings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", ("leg-f1", "leg-c1", "POL-LOAN-001", "VIOLATION", "HIGH", "loan_compliance", "OPEN", ts, fnd.model_dump_json()))
    conn.execute("INSERT INTO alerts VALUES (?, ?, ?, ?, ?, ?)", ("leg-a1", alt.dedup_key, "OPEN", "HIGH", ts, alt.model_dump_json()))
    conn.execute("INSERT INTO audit_logs VALUES (?, ?, ?, ?, ?, ?)", ("leg-aud1", "finding", "leg-f1", "FINDING_CREATED", ts, aud.model_dump_json()))
    conn.commit()
    conn.close()

    store = AuditStore(db_path=db_file)
    try:
        assert len(store.list_call_contexts(tenant_id="tenant-legacy")) == 1
        assert len(store.list_call_contexts()) == 2
        assert len(store.list_findings(tenant_id="tenant-legacy")) == 1
        assert len(store.list_alerts(tenant_id="tenant-legacy")) == 1
        assert len(store.list_audit_logs(tenant_id="tenant-legacy")) == 1
        assert store.resolve_unique_call_tenant("leg-c1") == (True, "tenant-legacy")
        assert store.resolve_unique_call_tenant("leg-null-c1") == (True, None)
    finally:
        store.close()

    # Re-open migrated DB a second time to verify repeated initialization is idempotent
    store2 = AuditStore(db_path=db_file)
    try:
        assert store2.count_calls() == 2
        assert store2.count_calls(tenant_id="tenant-legacy") == 1
        assert store2.resolve_unique_call_tenant("leg-null-c1") == (True, None)
    finally:
        store2.close()


def test_get_context_unique_and_ambiguous_beyond_5000_calls(tmp_path) -> None:
    db_file = str(tmp_path / "ambig_6k.db")
    app = create_app(db_path=db_file)
    base_ts = datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc)
    store = app.state.pipeline.store

    with store._lock:
        # Older unique call
        ts_old = base_ts.isoformat()
        ctx_old = CallContext(call_id="old-unique", tenant_id="tenant-old", state=CallProcessingState.ACTIVE, updated_at=base_ts)
        store._conn.execute(
            "INSERT INTO calls(call_id, raw_call_id, tenant_id, data_origin, state, updated_at, payload_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("tenant-old::old-unique", "old-unique", "tenant-old", "ingested", "ACTIVE", ts_old, ctx_old.model_dump_json()),
        )
        store._conn.execute(
            "INSERT INTO events(event_id, call_id, sequence_number, timestamp, payload_json, fingerprint) VALUES (?, ?, ?, ?, ?, ?)",
            ("tenant-old::e0", "old-unique", 0, ts_old, f'{{"event_id":"e0","call_id":"old-unique","agent_id":"a1","tenant_id":"tenant-old","sequence_number":0,"timestamp":"{ts_old}","speaker":"agent","event_type":"transcript_turn","text":"Old unique."}}', "fp0"),
        )
        # Duplicate call_id across two tenants
        for t in ("tenant-a", "tenant-b"):
            c_dup = CallContext(call_id="shared-cid", tenant_id=t, state=CallProcessingState.ACTIVE, updated_at=base_ts)
            store._conn.execute(
                "INSERT INTO calls(call_id, raw_call_id, tenant_id, data_origin, state, updated_at, payload_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (f"{t}::shared-cid", "shared-cid", t, "ingested", "ACTIVE", ts_old, c_dup.model_dump_json()),
            )
            store._conn.execute(
                "INSERT INTO events(event_id, call_id, sequence_number, timestamp, payload_json, fingerprint) VALUES (?, ?, ?, ?, ?, ?)",
                (f"{t}::se0", "shared-cid", 0, ts_old, f'{{"event_id":"se0","call_id":"shared-cid","agent_id":"a1","tenant_id":"{t}","sequence_number":0,"timestamp":"{ts_old}","speaker":"agent","event_type":"transcript_turn","text":"{t}"}}', f"fp-{t}"),
            )
        # 5,500 newer calls
        newer = [
            (f"tenant-other::c-{i}", f"c-{i}", "tenant-other", "simulated", "ACTIVE", (base_ts + timedelta(hours=1, seconds=i)).isoformat(), f'{{"call_id":"c-{i}","agent_id":"a1","tenant_id":"tenant-other","state":"ACTIVE","events":[],"authoritative_state":{{}},"tool_history":[],"missing_sequences":[],"out_of_order_detected":false,"data_origin":"simulated","created_at":"{ts_old}","updated_at":"{ts_old}"}}')
            for i in range(5500)
        ]
        store._conn.executemany("INSERT INTO calls VALUES (?, ?, ?, ?, ?, ?, ?)", newer)
        store._conn.commit()

    try:
        # Unique call older than 5,000 rows MUST still resolve without tenant_id
        resolved = app.state.pipeline.context.get_context("old-unique")
        assert resolved is not None and resolved.tenant_id == "tenant-old"

        # Ambiguous call_id across tenants MUST return None without tenant_id
        assert app.state.pipeline.context.get_context("shared-cid") is None
        # Explicit tenant_id MUST return the exact tenant's context
        ctx_a = app.state.pipeline.context.get_context("shared-cid", tenant_id="tenant-a")
        ctx_b = app.state.pipeline.context.get_context("shared-cid", tenant_id="tenant-b")
        assert ctx_a is not None and ctx_a.events[0].text == "tenant-a"
        assert ctx_b is not None and ctx_b.events[0].text == "tenant-b"

        # /api/calls/{call_id} detail endpoint must hydrate historical call beyond 5,000 rows
        client = TestClient(app)
        detail = client.get("/api/calls/old-unique")
        assert detail.status_code == 200
        assert detail.json()["call"]["tenant_id"] == "tenant-old"
        assert client.get("/api/calls/shared-cid").status_code == 404
    finally:
        store.close()


def test_null_tenant_call_without_events_does_not_recurse(tmp_path) -> None:
    db_file = str(tmp_path / "null_no_events.db")
    app = create_app(db_path=db_file)
    store = app.state.pipeline.store
    try:
        ctx_null = CallContext(call_id="null-orphan", tenant_id=None, state=CallProcessingState.ACTIVE)
        store.save_call_context(ctx_null)
        # Must return None safely without infinite RecursionError
        assert app.state.pipeline.context.get_context("null-orphan") is None
    finally:
        store.close()
