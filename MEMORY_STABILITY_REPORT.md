# SentinelVoice — Memory Stability & Long-Duration Soak Test Report

**Original Test Date:** 2026-12-04  
**Status Update:** 2026-12-05  
**Scope:** Read-only engineering investigation of memory stability and progressive soak behavior. The original investigation did not modify production code.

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

## 2. Memory-Sensitive Component Inspection — Original State

The following observations describe the implementation inspected during the December 4 investigation. They are historical findings, not descriptions of the current implementation.

1. **`ConversationContextService` (`src/context/service.py`):**
   - `_contexts: dict[str, CallContext]` retained reconstructed `CallContext` objects and their event lists in RAM without a configured capacity limit.
   - `_call_locks: dict[str, threading.RLock]` retained one lock per `(tenant_id, call_id)` without a configured cleanup policy.

2. **`IngestionService` (`src/ingestion/service.py`):**
   - `_seen_fingerprints: dict[tuple[str, str], str]` retained SHA-256 fingerprints for processed `(tenant_id, event_id)` pairs without a configured capacity limit.
   - `_quarantined: list[QuarantinedEvent]` retained quarantined payloads in an unbounded list.

3. **`AuditStore` (`src/audit/store.py`):**
   - Persists events, calls, findings, alerts, and audit logs to SQLite WAL.
   - `close()` cleanly closes the database connection.

4. **`PolicyRegistry` (`src/policies/registry.py`):**
   - `_versions` grows with policy edits and was assessed as having comparatively low memory impact in this investigation.

---

## 3. Progressive Soak Test Results

**Concurrency = 8, 6 Turns/Call**

| Metric | Stage 1 (1,000 calls) | Stage 2 (5,000 calls) | Stage 3 (10,000 calls) |
|---|---:|---:|---:|
| Events Processed | 6,003 | 30,003 | 60,003 |
| Wall Time | 12.94s | 63.28s | 137.97s |
| Throughput (calls/s \| ev/s) | 77.31 \| 463.83 | 79.02 \| 474.10 | 72.48 \| 434.89 |
| Latency (p50 \| p95 \| p99 ms) | 11.66 \| 23.56 \| 36.25 | 10.86 \| 30.45 \| 42.18 | 12.20 \| 31.37 \| 50.46 |
| Errors | 0 | 0 | 0 |
| Retained Call Contexts | 1,002 | 5,002 | 10,002 |
| Audit Records | 6,304 | 31,504 | 63,004 |
| SQLite DB Size | 10.80 MB | 53.78 MB | 107.72 MB |
| Initial → Final RSS | 43.00 → 69.81 MB | 62.00 → 158.39 MB | 102.81 → 226.32 MB |
| RSS Growth / Peak RSS | +26.81 MB / 72.69 MB | +96.39 MB / 168.14 MB | +123.51 MB / 287.81 MB |
| CPU % | 92.7% | 87.8% | 89.7% |

Each stage also executed post-soak duplicate idempotency, cross-tenant `soak-shared-cid` isolation, and temporary-directory cleanup checks.

---

## 4. Functional Correctness & Cleanup Verification

- **Duplicate Idempotency:** `PASS` across all 3 stages (`6/6` duplicate turns skipped, `0` duplicate findings).
- **Tenant Isolation:** `PASS` across all 3 stages (`iso-tenant-a` = 1 finding, `iso-tenant-b` = 0 findings on identical `call_id`).
- **Event Loss / DB Readability:** `0` lost events (`60,003/60,003` processed in Stage 3); SQLite `audit_logs` readable after soak.
- **Cleanup:** `pipeline.store.close()` closed SQLite/WAL handles cleanly and `temp_dir_removed = True` on all 3 stages; production `sentinelvoice.db` was untouched.

---

## 5. Original Memory Growth Analysis, Bottlenecks & Risks

The following analysis applies to the pre-hardening implementation tested on December 4.

- **Observed Growth:** Memory grew linearly with retained calls (`~12.4–19.3 KB/call` net RSS across 5k–10k calls; `10,002` contexts retained at `226.32 MB` RSS / `287.81 MB` peak).
- **Root Cause:** `_contexts`, `_call_locks`, and `_seen_fingerprints` had no configured TTL/LRU eviction or capacity limit in the inspected version.
- **Disk Growth:** SQLite DB grew linearly at approximately `10.8 MB` per `1,000` calls (`107.72 MB` at `10,000` calls).
- **24-Hour Projection (Extrapolated, NOT Tested):** A 24-hour run at `100,000` calls/day without eviction was projected to accumulate approximately `1.2–1.9 GB` RAM/day and `1.08 GB/day` in SQLite. A 24-hour soak test was not performed.

These projections are extrapolations from the original test conditions. They are not measured production-capacity results.

---

## 6. Subsequent Bounded-Memory Hardening — 2026-12-05

After the original investigation, the in-memory retention structures were hardened in the current implementation.

The current source includes:

- **Conversation context cache:** Bounded LRU storage with a configured maximum of 2,000 contexts.
- **Lock management:** 1,024 striped locks instead of retaining a separate lock object indefinitely for every call.
- **Idempotency fingerprint cache:** Bounded storage with a configured maximum of 50,000 fingerprints.
- **Quarantine retention:** Bounded deque with a maximum of 1,000 retained entries.
- **Context eviction:** Completed contexts are preferred for eviction, with LRU behavior used to keep retained context memory bounded.

These are implementation-level capacity limits verified through source inspection. The original 1k/5k/10k soak measurements above were collected before this hardening and must not be interpreted as a post-hardening soak benchmark.

A new equivalent 10,000-call soak test against the hardened implementation and a 24-hour soak test have not been established by this report.

---

## 7. Status & Honest Conclusion

- **Original Soak Stages (1k, 5k, 10k calls):** `PASS` — 0 errors, p99 latency at or below 50.5 ms, and the tested invariants were preserved.
- **Original Memory Behavior:** Linear in-memory retention was observed in the pre-hardening implementation.
- **Bounded-Memory Hardening:** Implemented in the current source, with explicit limits for contexts, fingerprints, and quarantine retention.
- **Post-Hardening 10,000-Call Soak:** Not established by the original measurements.
- **Long-Duration (24-Hour) Stability:** `NOT TESTED`.

**Conclusion:** The December 4 investigation identified genuine memory-retention risks in the earlier implementation. Subsequent bounded-memory hardening addressed the identified unbounded in-memory structures. The original soak results remain useful historical evidence, but they are not a performance or memory-stability certification of the hardened version. Further long-duration testing would be required before making production-scale stability claims.