"""Regression tests for bounded memory architecture (Tests 1-12)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import os
import sqlite3
import pytest
from fastapi.testclient import TestClient

from src.api import create_app
from src.audit import AuditStore
from src.common import SentinelPipeline
from src.config import MemoryConfig, get_memory_config
from src.schemas import CallProcessingState, ConversationEvent, EventType, Speaker


def _ev(eid: str, cid: str, seq: int, text: str = "hi", tenant_id: str | None = "t1", etype: str = "transcript_turn") -> dict:
    return {
        "event_id": eid,
        "call_id": cid,
        "agent_id": "loan-agent-01",
        "agent_type": "loan_enquiry",
        "tenant_id": tenant_id,
        "sequence_number": seq,
        "timestamp": datetime(2026, 12, 4, 23, 0, seq % 60, tzinfo=timezone.utc).isoformat(),
        "speaker": "agent",
        "event_type": etype,
        "text": text,
    }


@pytest.mark.asyncio
async def test_1_and_4_context_eviction_and_completed_priority(tmp_path) -> None:
    cfg = MemoryConfig(max_contexts=2, max_fingerprints=100, lock_stripes=16, max_quarantined_mem=10)
    pipeline = SentinelPipeline(db_path=str(tmp_path / "c1.db"), memory_config=cfg)
    try:
        # Call A is ACTIVE (oldest)
        await pipeline.ingest_and_verify([_ev("a0", "call-A", 0)])
        # Call B is COMPLETED (newer than A)
        await pipeline.ingest_and_verify([_ev("b0", "call-B", 0, etype="call_end")])
        # Call C triggers eviction -> COMPLETED call-B should be evicted before ACTIVE call-A
        await pipeline.ingest_and_verify([_ev("c0", "call-C", 0)])

        assert pipeline.context.cached_count == 2
        with pipeline.context._cache_lock:
            keys = set(pipeline.context._contexts.keys())
        assert "t1::call-A" in keys
        assert "t1::call-C" in keys
        assert "t1::call-B" not in keys
    finally:
        pipeline.store.close()


@pytest.mark.asyncio
async def test_2_and_3_late_event_hydration_and_active_partial_reconstruction(tmp_path) -> None:
    cfg = MemoryConfig(max_contexts=2, max_fingerprints=100, lock_stripes=16, max_quarantined_mem=10)
    pipeline = SentinelPipeline(db_path=str(tmp_path / "c2.db"), memory_config=cfg)
    try:
        await pipeline.ingest_and_verify([_ev("c1-0", "call-1", 0, text="turn 0")])
        await pipeline.ingest_and_verify([_ev("c2-0", "call-2", 0)])
        await pipeline.ingest_and_verify([_ev("c3-0", "call-3", 0)])
        assert pipeline.context.cached_count == 2

        # Late out-of-order event (seq 2, skipping seq 1) for evicted call-1
        await pipeline.ingest_and_verify([_ev("c1-2", "call-1", 2, text="turn 2")])
        ctx = pipeline.context.get_context("call-1", tenant_id="t1")
        assert ctx is not None
        assert [e.sequence_number for e in ctx.events] == [0, 2]
        assert ctx.missing_sequences == [1]
        assert ctx.state == CallProcessingState.PARTIAL
    finally:
        pipeline.store.close()


@pytest.mark.asyncio
async def test_5_6_7_fingerprint_eviction_duplicate_conflict_and_tenants(tmp_path) -> None:
    cfg = MemoryConfig(max_contexts=10, max_fingerprints=2, lock_stripes=16, max_quarantined_mem=50)
    pipeline = SentinelPipeline(db_path=str(tmp_path / "fp.db"), memory_config=cfg)
    try:
        # Ingest 4 events across two tenants with max_fingerprints=2
        await pipeline.ingest_and_verify([_ev("e-shared", "c1", 0, text="alpha", tenant_id="ta")])
        await pipeline.ingest_and_verify([_ev("e-shared", "c1", 0, text="beta", tenant_id="tb")])
        await pipeline.ingest_and_verify([_ev("e-3", "c2", 0, text="third", tenant_id="ta")])
        await pipeline.ingest_and_verify([_ev("e-4", "c3", 0, text="fourth", tenant_id="ta")])
        assert pipeline.ingestion.cached_fingerprint_count == 2

        # Re-submit evicted e-shared for tenant ta -> duplicate via SQLite fallback
        dup_res, _ = await pipeline.ingest_and_verify([_ev("e-shared", "c1", 0, text="alpha", tenant_id="ta")])
        assert dup_res.duplicate_count == 1
        assert dup_res.accepted_count == 0

        # Re-submit evicted e-shared for tenant tb with conflicting text -> quarantined via SQLite fallback
        conf_res, _ = await pipeline.ingest_and_verify([_ev("e-shared", "c1", 0, text="TAMPERED", tenant_id="tb")])
        assert conf_res.quarantined_count == 1
    finally:
        pipeline.store.close()


@pytest.mark.asyncio
async def test_8_quarantine_memory_bound_with_full_sqlite_history(tmp_path) -> None:
    cfg = MemoryConfig(max_contexts=10, max_fingerprints=50, lock_stripes=16, max_quarantined_mem=3)
    pipeline = SentinelPipeline(db_path=str(tmp_path / "q.db"), memory_config=cfg)
    try:
        bad_events = [{"event_id": f"bad-{i}"} for i in range(10)]
        res, _ = await pipeline.ingest_and_verify(bad_events)
        assert res.quarantined_count == 10
        assert len(pipeline.ingestion.get_quarantined()) == 3
        assert len(pipeline.store.list_quarantined(limit=50)) == 10
    finally:
        pipeline.store.close()


def test_9_concurrent_ingestion_using_striped_locks(tmp_path) -> None:
    cfg = MemoryConfig(max_contexts=4, max_fingerprints=100, lock_stripes=4, max_quarantined_mem=20)
    pipeline = SentinelPipeline(db_path=str(tmp_path / "conc.db"), memory_config=cfg)
    try:
        def _run_call(idx: int) -> None:
            import asyncio
            tenant = f"t-{idx % 3}"
            cid = f"shared-{idx % 5}"
            ev = _ev(f"ev-{idx}", cid, idx, text="concurrent", tenant_id=tenant)
            asyncio.run(pipeline.ingest_and_verify([ev]))

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(_run_call, range(40)))

        assert pipeline.context.cached_count <= 4
        assert pipeline.metrics["events_ingested"] == 40
    finally:
        pipeline.store.close()


@pytest.mark.asyncio
async def test_10_historical_api_results_after_context_eviction(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("SENTINEL_MAX_CONTEXTS", "2")
    monkeypatch.setenv("SENTINEL_MAX_FINGERPRINTS", "10")
    app = create_app(db_path=str(tmp_path / "api_hist.db"))
    client = TestClient(app)
    try:
        for i in range(5):
            r = client.post("/api/events/ingest", json={"events": [_ev(f"h-{i}", f"hist-call-{i}", 0, tenant_id="t1")]})
            assert r.status_code == 200
        assert app.state.pipeline.context.cached_count == 2
        assert len(client.get("/api/calls?tenant_id=t1").json()["calls"]) == 5
        assert client.get("/api/analytics/summary?tenant_id=t1").json()["total_calls"] == 5
        assert client.get("/api/agents?tenant_id=t1").json()["agents"][0]["call_count"] == 5
    finally:
        app.state.pipeline.store.close()


@pytest.mark.asyncio
async def test_11_existing_sqlite_database_migration_without_fingerprint_col(tmp_path) -> None:
    db_file = str(tmp_path / "legacy.db")
    ev = ConversationEvent.model_validate(_ev("leg-1", "leg-call", 0, text="legacy payload", tenant_id="t1"))
    # Create legacy schema WITHOUT fingerprint column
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
        "INSERT INTO events(event_id, call_id, sequence_number, timestamp, payload_json) VALUES (?, ?, ?, ?, ?)",
        ("t1::leg-1", ev.call_id, ev.sequence_number, ev.timestamp.isoformat(), ev.model_dump_json()),
    )
    conn.commit()
    conn.close()

    # Open pipeline with tiny cache=1 so leg-1 is NOT in RAM or evicted, forcing SQLite fallback
    cfg = MemoryConfig(max_contexts=5, max_fingerprints=1, lock_stripes=8, max_quarantined_mem=10)
    pipeline = SentinelPipeline(db_path=db_file, memory_config=cfg)
    try:
        # Evict leg-1 from tiny 1-entry fingerprint LRU
        await pipeline.ingest_and_verify([_ev("other-1", "c2", 0, tenant_id="t1")])
        # Re-submit leg-1 -> must still detect duplicate via migrated SQLite table
        dup_res, _ = await pipeline.ingest_and_verify([_ev("leg-1", "leg-call", 0, text="legacy payload", tenant_id="t1")])
        assert dup_res.duplicate_count == 1
    finally:
        pipeline.store.close()


def test_12_invalid_environment_configuration(monkeypatch) -> None:
    monkeypatch.setenv("SENTINEL_MAX_CONTEXTS", "0")
    with pytest.raises(ValueError, match="SENTINEL_MAX_CONTEXTS"):
        get_memory_config()

    monkeypatch.setenv("SENTINEL_MAX_CONTEXTS", "2000")
    monkeypatch.setenv("SENTINEL_MAX_FINGERPRINTS", "not-an-int")
    with pytest.raises(ValueError, match="SENTINEL_MAX_FINGERPRINTS"):
        get_memory_config()
