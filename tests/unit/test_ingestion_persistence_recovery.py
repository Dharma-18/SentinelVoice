"""Regression tests for atomic event persistence and idempotency reservation rollback."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import sqlite3
import threading
import pytest

from src.common import SentinelPipeline
from src.config import MemoryConfig


def _ev(eid: str, cid: str = "call-1", seq: int = 0, text: str = "hello", tenant_id: str | None = "t1") -> dict:
    return {
        "event_id": eid,
        "call_id": cid,
        "agent_id": "loan-agent-01",
        "agent_type": "loan_enquiry",
        "tenant_id": tenant_id,
        "sequence_number": seq,
        "timestamp": datetime(2026, 12, 5, 0, 0, seq % 60, tzinfo=timezone.utc).isoformat(),
        "speaker": "agent",
        "event_type": "transcript_turn",
        "text": text,
    }


@pytest.mark.asyncio
async def test_1_same_instance_retry_after_persistence_failure(tmp_path, monkeypatch) -> None:
    db_file = str(tmp_path / "same_inst.db")
    pipeline = SentinelPipeline(db_path=db_file)
    try:
        ev = _ev("evt-fail-1", "call-1", 0)
        original_save = pipeline.store.save_events_batch

        def failing_save(*args, **kwargs):
            raise sqlite3.OperationalError("simulated disk full")

        monkeypatch.setattr(pipeline.store, "save_events_batch", failing_save)
        with pytest.raises(sqlite3.OperationalError):
            await pipeline.ingest_and_verify([ev])

        assert pipeline.metrics["events_ingested"] == 0
        assert pipeline.ingestion.cached_fingerprint_count == 0
        assert pipeline.store.load_all_events() == []

        # Restore persistence and retry on the SAME pipeline instance
        monkeypatch.setattr(pipeline.store, "save_events_batch", original_save)
        res, _ = await pipeline.ingest_and_verify([ev])
        assert res.accepted_count == 1
        assert res.duplicate_count == 0
        assert pipeline.metrics["events_ingested"] == 1
        assert len(pipeline.store.load_all_events()) == 1
    finally:
        pipeline.store.close()


@pytest.mark.asyncio
async def test_2_new_instance_retry_after_persistence_failure(tmp_path, monkeypatch) -> None:
    db_file = str(tmp_path / "new_inst.db")
    ev = _ev("evt-fail-2", "call-2", 0)

    p1 = SentinelPipeline(db_path=db_file)
    try:
        def failing_save(*args, **kwargs):
            raise sqlite3.OperationalError("simulated I/O error")

        monkeypatch.setattr(p1.store, "save_events_batch", failing_save)
        with pytest.raises(sqlite3.OperationalError):
            await p1.ingest_and_verify([ev])
        assert p1.store.load_all_events() == []
    finally:
        p1.store.close()

    # New pipeline instance must accept and persist the retry normally
    p2 = SentinelPipeline(db_path=db_file)
    try:
        res, _ = await p2.ingest_and_verify([ev])
        assert res.accepted_count == 1
        assert res.duplicate_count == 0
        assert len(p2.store.load_all_events()) == 1
    finally:
        p2.store.close()


@pytest.mark.asyncio
async def test_3_and_4_multi_event_batch_atomic_rollback_and_retry(tmp_path) -> None:
    db_file = str(tmp_path / "atomic_batch.db")
    pipeline = SentinelPipeline(db_path=db_file)
    try:
        e1 = _ev("batch-e1", "call-batch", 0, text="turn 1")
        e2 = _ev("batch-e2", "call-batch", 1, text="turn 2")

        # SQLite trigger forces the SECOND insert in executemany to fail mid-transaction
        with pipeline.store._lock:
            pipeline.store._conn.execute(
                """
                CREATE TRIGGER fail_second_event
                BEFORE INSERT ON events
                WHEN NEW.tenant_id = 't1' AND NEW.event_id = 'batch-e2'
                BEGIN
                    SELECT RAISE(ABORT, 'simulated second-row failure');
                END;
                """
            )
            pipeline.store._conn.commit()

        with pytest.raises(sqlite3.DatabaseError, match="simulated second-row failure"):
            await pipeline.ingest_and_verify([e1, e2])

        # Neither event may be partially committed, and metrics/LRU must remain clean
        assert pipeline.store.load_all_events() == []
        assert pipeline.metrics["events_ingested"] == 0
        assert pipeline.ingestion.cached_fingerprint_count == 0

        # Remove trigger and retry the failed batch -> both events accepted and stored
        with pipeline.store._lock:
            pipeline.store._conn.execute("DROP TRIGGER fail_second_event;")
            pipeline.store._conn.commit()

        res, _ = await pipeline.ingest_and_verify([e1, e2])
        assert res.accepted_count == 2
        assert res.duplicate_count == 0
        assert pipeline.metrics["events_ingested"] == 2
        assert [e.event_id for e in pipeline.store.load_all_events()] == ["batch-e1", "batch-e2"]
    finally:
        pipeline.store.close()


def test_5_concurrent_duplicate_requests_during_inflight_persistence(tmp_path, monkeypatch) -> None:
    db_file = str(tmp_path / "conc_inflight.db")
    pipeline = SentinelPipeline(db_path=db_file)
    try:
        ev = _ev("conc-e1", "call-conc", 0, text="concurrent payload")
        entered_save = threading.Event()
        entered_wait = threading.Event()
        release_save = threading.Event()
        orig_save = pipeline.store.save_events_batch
        orig_wait = pipeline.ingestion._cond.wait

        def slow_save(events, fingerprints=None):
            entered_save.set()
            assert release_save.wait(timeout=5.0)
            return orig_save(events, fingerprints=fingerprints)

        def tracked_wait(*args, **kwargs):
            entered_wait.set()
            return orig_wait(*args, **kwargs)

        monkeypatch.setattr(pipeline.store, "save_events_batch", slow_save)
        monkeypatch.setattr(pipeline.ingestion._cond, "wait", tracked_wait)

        def run_first():
            return asyncio.run(pipeline.ingest_and_verify([ev]))

        def run_second():
            assert entered_save.wait(timeout=5.0)
            return asyncio.run(pipeline.ingest_and_verify([ev]))

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(run_first)
            f2 = pool.submit(run_second)
            # Deterministically prove thread 2 reached the reservation wait BEFORE releasing thread 1
            assert entered_save.wait(timeout=5.0)
            assert entered_wait.wait(timeout=5.0)
            release_save.set()
            r1, _ = f1.result(timeout=5.0)
            r2, _ = f2.result(timeout=5.0)

        assert r1.accepted_count == 1
        assert r2.duplicate_count == 1
        assert len(pipeline.store.load_all_events()) == 1
    finally:
        pipeline.store.close()


@pytest.mark.asyncio
async def test_6_and_7_duplicate_conflict_tenant_isolation_and_lru_capacity(tmp_path) -> None:
    cfg = MemoryConfig(max_contexts=10, max_fingerprints=2, lock_stripes=16, max_quarantined_mem=20)
    pipeline = SentinelPipeline(db_path=str(tmp_path / "idem_lru.db"), memory_config=cfg)
    try:
        e_ta = _ev("shared-id", "c1", 0, text="tenant-a-text", tenant_id="ta")
        e_tb = _ev("shared-id", "c1", 0, text="tenant-b-text", tenant_id="tb")
        e_3 = _ev("other-3", "c2", 0, text="third", tenant_id="ta")

        r1, _ = await pipeline.ingest_and_verify([e_ta, e_tb, e_3])
        assert r1.accepted_count == 3
        assert pipeline.ingestion.cached_fingerprint_count == 2

        # Same payload for evicted ta::shared-id -> duplicate via SQLite fallback
        r_dup, _ = await pipeline.ingest_and_verify([e_ta])
        assert r_dup.duplicate_count == 1
        assert r_dup.accepted_count == 0

        # Conflicting payload for tb::shared-id -> quarantined
        r_conf, _ = await pipeline.ingest_and_verify([_ev("shared-id", "c1", 0, text="TAMPERED", tenant_id="tb")])
        assert r_conf.quarantined_count == 1
        assert r_conf.accepted_count == 0
    finally:
        pipeline.store.close()


@pytest.mark.asyncio
async def test_8_cross_tenant_same_event_id_both_persisted_and_no_silent_ignore(tmp_path) -> None:
    db_file = str(tmp_path / "cross_tenant_pk.db")
    pipeline = SentinelPipeline(db_path=db_file)
    try:
        ev_a = _ev("same-eid", "call-1", 0, text="alpha", tenant_id="tenant-a")
        ev_b = _ev("same-eid", "call-1", 0, text="beta", tenant_id="tenant-b")

        ra, _ = await pipeline.ingest_and_verify([ev_a])
        rb, _ = await pipeline.ingest_and_verify([ev_b])
        assert ra.accepted_count == 1
        assert rb.accepted_count == 1

        with pipeline.store._lock:
            rows = pipeline.store._conn.execute(
                "SELECT tenant_id, event_id FROM events ORDER BY tenant_id ASC"
            ).fetchall()
        assert [(r["tenant_id"], r["event_id"]) for r in rows] == [
            ("tenant-a", "same-eid"),
            ("tenant-b", "same-eid"),
        ]

        # Direct duplicate save_events_batch must raise IntegrityError instead of silently ignoring
        from src.schemas import ConversationEvent

        with pytest.raises(sqlite3.IntegrityError):
            pipeline.store.save_events_batch([ConversationEvent.model_validate(ev_a)])
    finally:
        pipeline.store.close()


@pytest.mark.asyncio
async def test_9_legacy_global_pk_events_migration_preserves_data_and_allows_cross_tenant(tmp_path) -> None:
    from src.schemas import ConversationEvent

    db_file = str(tmp_path / "legacy_events_pk.db")
    ev_a = ConversationEvent.model_validate(_ev("leg-shared", "call-leg", 0, text="legacy-a", tenant_id="tenant-a"))

    # Create legacy schema with global event_id TEXT PRIMARY KEY (and fingerprint)
    conn = sqlite3.connect(db_file)
    conn.executescript(
        """
        CREATE TABLE events (
            event_id TEXT PRIMARY KEY,
            call_id TEXT NOT NULL,
            sequence_number INTEGER NOT NULL,
            timestamp TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            fingerprint TEXT
        );
        """
    )
    conn.execute(
        "INSERT INTO events(event_id, call_id, sequence_number, timestamp, payload_json, fingerprint) VALUES (?, ?, ?, ?, ?, ?)",
        ("tenant-a::leg-shared", ev_a.call_id, ev_a.sequence_number, ev_a.timestamp.isoformat(), ev_a.model_dump_json(), "legacy-fp-a"),
    )
    conn.commit()
    conn.close()

    pipeline = SentinelPipeline(db_path=db_file)
    try:
        # Legacy event and fingerprint must be preserved under (tenant-a, leg-shared)
        assert pipeline.store.get_event_fingerprint("tenant-a", "leg-shared") == "legacy-fp-a"
        assert len(pipeline.store.load_all_events()) == 1

        # Same event_id for tenant-b must persist independently after migration
        ev_b = _ev("leg-shared", "call-leg", 0, text="new-b", tenant_id="tenant-b")
        rb, _ = await pipeline.ingest_and_verify([ev_b])
        assert rb.accepted_count == 1
        assert len(pipeline.store.load_all_events()) == 2
    finally:
        pipeline.store.close()


def test_10_legacy_migration_colliding_keys_raises_and_preserves_original_rows(tmp_path) -> None:
    from src.audit import AuditStore
    from src.schemas import ConversationEvent

    db_file = str(tmp_path / "legacy_collide.db")
    ev1 = ConversationEvent.model_validate(_ev("dup-eid", "call-1", 0, text="first", tenant_id="tenant-a"))
    ev2 = ConversationEvent.model_validate(_ev("dup-eid", "call-1", 1, text="second", tenant_id="tenant-a"))

    conn = sqlite3.connect(db_file)
    conn.executescript(
        """
        CREATE TABLE events (
            event_id TEXT PRIMARY KEY,
            call_id TEXT NOT NULL,
            sequence_number INTEGER NOT NULL,
            timestamp TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            fingerprint TEXT
        );
        """
    )
    conn.execute(
        "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?)",
        ("dup-eid", ev1.call_id, ev1.sequence_number, ev1.timestamp.isoformat(), ev1.model_dump_json(), "fp-1"),
    )
    conn.execute(
        "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?)",
        ("tenant-a::dup-eid", ev2.call_id, ev2.sequence_number, ev2.timestamp.isoformat(), ev2.model_dump_json(), "fp-2"),
    )
    conn.commit()
    conn.close()

    with pytest.raises(sqlite3.IntegrityError):
        AuditStore(db_path=db_file)

    # Original events table and both rows must remain intact; no orphaned events_migrated table
    check = sqlite3.connect(db_file)
    try:
        tables = {r[0] for r in check.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert "events_migrated" not in tables
        rows = check.execute("SELECT event_id, fingerprint FROM events ORDER BY sequence_number ASC").fetchall()
        assert rows == [("dup-eid", "fp-1"), ("tenant-a::dup-eid", "fp-2")]
    finally:
        check.close()


def test_11_legacy_migration_forced_failure_rolls_back_and_recovers(tmp_path) -> None:
    from src.audit import AuditStore
    from src.schemas import ConversationEvent

    db_file = str(tmp_path / "legacy_rollback.db")
    ev1 = ConversationEvent.model_validate(_ev("ok-1", "call-rb", 0, text="valid", tenant_id="tenant-a"))
    ev2 = ConversationEvent.model_validate(_ev("ok-2", "call-rb", 1, text="fixed", tenant_id="tenant-a"))

    conn = sqlite3.connect(db_file)
    conn.executescript(
        """
        CREATE TABLE events (
            event_id TEXT PRIMARY KEY,
            call_id TEXT NOT NULL,
            sequence_number INTEGER NOT NULL,
            timestamp TEXT NOT NULL,
            payload_json TEXT NOT NULL
        );
        """
    )
    conn.execute(
        "INSERT INTO events VALUES (?, ?, ?, ?, ?)",
        ("tenant-a::ok-1", ev1.call_id, ev1.sequence_number, ev1.timestamp.isoformat(), ev1.model_dump_json()),
    )
    # Malformed JSON triggers sqlite3.OperationalError mid-migration during INSERT INTO events_migrated
    conn.execute(
        "INSERT INTO events VALUES (?, ?, ?, ?, ?)",
        ("tenant-a::ok-2", ev2.call_id, ev2.sequence_number, ev2.timestamp.isoformat(), "not-valid-json"),
    )
    conn.commit()
    conn.close()

    with pytest.raises(sqlite3.OperationalError):
        AuditStore(db_path=db_file)

    # Verify full rollback: original legacy schema (no fingerprint/tenant_id), both rows intact, no events_migrated
    check = sqlite3.connect(db_file)
    try:
        tables = {r[0] for r in check.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert "events_migrated" not in tables
        cols = {r[1] for r in check.execute("PRAGMA table_info(events)").fetchall()}
        assert "fingerprint" not in cols
        assert "tenant_id" not in cols
        assert check.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 2

        # Fix the bad payload and re-open AuditStore -> migration must now succeed cleanly
        check.execute("UPDATE events SET payload_json = ? WHERE event_id = ?", (ev2.model_dump_json(), "tenant-a::ok-2"))
        check.commit()
    finally:
        check.close()

    store = AuditStore(db_path=db_file)
    try:
        assert len(store.load_all_events()) == 2
        assert store.get_event_fingerprint("tenant-a", "ok-1") is not None
        assert store.get_event_fingerprint("tenant-a", "ok-2") is not None
    finally:
        store.close()
