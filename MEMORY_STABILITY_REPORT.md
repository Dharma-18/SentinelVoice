# SentinelVoice — Memory Stability & Long-Duration Soak Test Report

**Date:** 2026-12-04
**Scope:** Read-only engineering investigation of memory stability and progressive soak behavior (zero production code modified).

---

## 1. Environment & Methodology
- **OS / Runtime:** Windows (win32), Python 3.12.9, 8 logical CPUs.
- **Database:** Isolated temporary SQLite WAL (`tempfile.TemporaryDirectory()`) per stage, closed and deleted after each stage.
- **Verification Mode:** Deterministic Rule Engine + `LocalDeterministicSemanticProvider` (in-process `SentinelPipeline.ingest_and_verify`).
- **Exact Command Used:**
  ```powershell
  $env:PYTHONPATH = "."
  .\.venv\Scripts\python.exe C:\Users\DHARMALINGAM\.gemini\antigravity\brain\096bb78f-4141-4f11-baf7-3b3cf4c3b2cc\scratch\memory_soak.py
  ```

---

## 2. Memory-Sensitive Component Inspection
1. **`ConversationContextService` (`src/context/service.py`):**
   - `_contexts: dict[str, CallContext]` retains every reconstructed `CallContext` and its full `events` list in RAM indefinitely (no TTL or LRU eviction on `COMPLETED` calls).
   - `_call_locks: dict[str, threading.RLock]` retains one `RLock` per `(tenant_id, call_id)` indefinitely.
2. **`IngestionService` (`src/ingestion/service.py`):**
   - `_seen_fingerprints: dict[tuple[str, str], str]` retains a SHA-256 hex digest for every `(tenant_id, event_id)` in RAM indefinitely.
   - `_quarantined: list[QuarantinedEvent]` appends quarantined payloads in RAM without bound.
3. **`AuditStore` (`src/audit/store.py`):**
   - Persists events, calls, findings, alerts, and audit logs to SQLite WAL; `close()` cleanly closes the connection.
4. **`PolicyRegistry` (`src/policies/registry.py`):**
   - `_versions` is bounded by policy edits (negligible memory impact).

---

## 3. Progressive Soak Test Results (Concurrency = 8, 6 Turns/Call)

| Metric | Stage 1 (1,000 calls) | Stage 2 (5,000 calls) | Stage 3 (10,000 calls) |
| :--- | :--- | :--- | :--- |
| **Events Processed** | 6,003 | 30,003 | 60,003 |
| **Wall Time** | 12.94s | 63.28s | 137.97s |
| **Throughput (calls/s \| ev/s)** | 77.31 \| 463.83 | 79.02 \| 474.10 | 72.48 \| 434.89 |
| **Latency (p50 \| p95 \| p99 ms)** | 11.66 \| 23.56 \| 36.25 | 10.86 \| 30.45 \| 42.18 | 12.20 \| 31.37 \| 50.46 |
| **Errors** | 0 | 0 | 0 |
| **Retained Call Contexts** | 1,002 | 5,002 | 10,002 |
| **Audit Records** | 6,304 | 31,504 | 63,004 |
| **SQLite DB Size** | 10.80 MB | 53.78 MB | 107.72 MB |
| **Initial → Final RSS** | 43.00 → 69.81 MB | 62.00 → 158.39 MB | 102.81 → 226.32 MB |
| **RSS Growth / Peak RSS** | +26.81 MB / 72.69 MB | +96.39 MB / 168.14 MB | +123.51 MB / 287.81 MB |
| **CPU %** | 92.7% | 87.8% | 89.7% |

*(Each stage also executed post-soak duplicate idempotency, cross-tenant `soak-shared-cid` isolation, and temp-directory cleanup checks.)*

---

## 4. Functional Correctness & Cleanup Verification
- **Duplicate Idempotency:** `PASS` across all 3 stages (`6/6` duplicate turns skipped, `0` duplicate findings).
- **Tenant Isolation:** `PASS` across all 3 stages (`iso-tenant-a` = 1 finding, `iso-tenant-b` = 0 findings on identical `call_id`).
- **Event Loss / DB Readability:** `0` lost events (`60,003/60,003` processed in Stage 3); SQLite `audit_logs` readable after soak.
- **Cleanup:** `pipeline.store.close()` closed SQLite/WAL handles cleanly and `temp_dir_removed = True` on all 3 stages; production `sentinelvoice.db` was untouched.

---

## 5. Memory Growth Analysis, Bottlenecks & Risks
- **Observed Growth:** Memory grows **linearly** with retained calls (`~12.4–19.3 KB/call` net RSS across 5k–10k calls; `10,002` contexts retained at `226.32 MB` RSS / `287.81 MB` peak).
- **Root Cause:** `_contexts`, `_call_locks`, and `_seen_fingerprints` have no TTL/LRU eviction, so completed calls remain in RAM for the lifetime of the process.
- **Disk Growth:** SQLite DB grows linearly at `~10.8 MB` per `1,000` calls (`107.72 MB` at `10,000` calls).
- **24-Hour Projection (Extrapolated, NOT Tested):** A 24-hour run at `100,000` calls/day without eviction would accumulate `~1.2–1.9 GB` RAM/day and `~1.08 GB/day` in SQLite. A 24-hour soak test was **not** performed.

---

## 6. Status & Honest Conclusion
- **Soak Stages (1k, 5k, 10k calls):** **PASS** (0 errors, stable latency `p99 <= 50.5ms`, all invariants preserved).
- **Long-Duration (24-Hour) Stability:** **NOT TESTED**; bounded by linear in-memory retention.
- **Recommendation:** **Acceptable as-is for the Yubi Challenge prototype** (handles 10,000 calls / 60,000 events cleanly in ~226 MB RAM with zero errors). Before multi-day production deployment, add LRU/TTL eviction for `COMPLETED` call contexts and move idempotency fingerprints to a bounded cache backed by SQLite/PostgreSQL/Redis.
