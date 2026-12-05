# SentinelVoice — Extended Scalability & Performance Validation Report

**Date:** 2026-12-04
**Status of Production Code:** Unmodified (read-only validation)
**Implementation status update — 2026-12-05:** The memory-growth observations in this report describe the implementation before bounded-memory hardening. The current implementation includes a bounded 2,000-context LRU cache, 1,024 striped locks, a bounded 50,000-entry fingerprint cache, and a bounded 1,000-entry quarantine queue. Historical measurements and projections in this report should not be interpreted as measurements of the hardened implementation. A new equivalent long-duration soak test against the hardened implementation has not been established.
---

## 1. Test Environment
- **Operating System:** Windows (win32)
- **Python:** 3.12.9 (`.venv\Scripts\python.exe`)
- **Hardware:** 8 logical CPUs
- **Persistence:** Isolated temporary SQLite WAL (`PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;`)
- **Verification Mode:** Deterministic Rule Engine + `LocalDeterministicSemanticProvider` (offline heuristic mode; no external paid LLM calls)

---

## 2. Target Traffic Calculations (100,000 Calls/Day)
Assuming `86,400 seconds/day` and `6 turns/call` (`600,000 events/day`):

| Traffic Profile | Calls / Second | Events / Second |
| :--- | :--- | :--- |
| **Average (1x)** | `100,000 / 86,400 = 1.16` | `600,000 / 86,400 = 6.94` |
| **10x Peak Target** | `11.57` | `69.44` |
| **20x Peak Target** | `23.15` | `138.89` |

---

## 3. Existing Benchmark Inspection & Limitations
Inspected `src/benchmarks/runner.py` (`run_load_benchmark`) and `src/benchmarks/__main__.py`:
- **How it works:** Generates `num_calls` call batches (`turns_per_call` events each; 20% with approval violations), runs `asyncio.gather` gated by `asyncio.Semaphore(concurrency)` calling `pipeline.ingest_and_verify(batch)` in-process, and measures wall time, `events_per_sec`, `calls_per_sec`, `p50`/`p95`/`p99` call-batch latency, `error_count`, `cpu_percent`, and `memory_rss_mb`.
- **Benchmark Limitations:**
  1. Uses single `default-agent` and `tenant_id=None` (does not stress multi-agent or multi-tenant isolation).
  2. Does not inject duplicate events, malformed events, or time-paced sustained traffic.
  3. Bypasses HTTP/Uvicorn transport.
- **Smallest Safe Benchmark-Only Improvement:** Add optional `--tenants`, `--dup-rate`, `--malformed-rate`, and `--duration-sec` flags to `src/benchmarks/runner.py` (without touching `src/common/pipeline.py` or verification logic). For this audit, these scenarios are preserved in the standalone `src/benchmarks/extended_scalability.py` module.

### Exact Execution Commands
```powershell
# Existing CLI burst benchmarks
.\.venv\Scripts\python.exe -m src.benchmarks --mode load --calls 100 --turns 6 --concurrency 4
.\.venv\Scripts\python.exe -m src.benchmarks --mode load --calls 500 --turns 6 --concurrency 8
.\.venv\Scripts\python.exe -m src.benchmarks --mode load --calls 2000 --turns 6 --concurrency 16
.\.venv\Scripts\python.exe -m src.benchmarks --mode load --calls 2000 --turns 6 --concurrency 32

# Extended sustained multi-tenant + duplicate/malformed error-load script
.\.venv\Scripts\python.exe -m src.benchmarks.extended_scalability
```

---

## 4. Actual Measured Results

### A. Existing Benchmark CLI (`python -m src.benchmarks --mode load ...`)
| Calls | Total Events | Concurrency | Wall Time | Throughput (ev/s) | Calls/s | p50 (ms) | p95 (ms) | p99 (ms) | Errors | RSS (MB) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 100 | 600 | 4 | 1.892s | 317.21 | 52.87 | 17.781 | 28.840 | 36.372 | 0 | 47.05 |
| 500 | 3,000 | 8 | 8.674s | 345.84 | 57.64 | 15.751 | 30.354 | 38.568 | 0 | 54.56 |
| 2,000 | 12,000 | 16 | 37.362s | 321.18 | 53.53 | 16.570 | 34.527 | 50.113 | 0 | 82.71 |
| 2,000 | 12,000 | 32 | 37.114s | 323.33 | 53.89 | 16.375 | 34.667 | 53.169 | 0 | 82.65 |

### B. Extended Sustained Multi-Tenant & Multi-Agent Paced Load (15.01s @ >25x Avg)
- **Workload:** 30 calls/sec target across 5 tenants (`tenant-0..4`), 3 agents (`loan-agent-01`, `payments-agent-02`, `collections-agent-03`), overlapping `call_id`s, concurrency `16`.
- **Measured:** `450` calls, `2,700` events (`2,700` ingested, `2,700` processed), **29.98 calls/sec**, **179.88 events/sec**.
- **Latency:** `p50=16.576ms`, `p95=31.903ms`, `p99=40.785ms` (`early_5s_p95=23.192ms` → `late_5s_p95=33.340ms`).
- **Resources & Errors:** `0` errors (`0.0` rate), CPU `50.9%`, RSS `64.29 MB` (`+21.25 MB` delta).

### C. Duplicate & Malformed Error-Load Test (`500` Calls, Concurrency `16`)
- **Measured:** `3,000` valid events ingested (`3,000` expected), `100` duplicates skipped (`100` expected), `50` malformed events quarantined (`50` expected), `0` unhandled errors.
- **Throughput & Latency:** `58.31 calls/sec`, `349.83 events/sec`, `p50=16.056ms`, `p95=27.368ms`, `p99=45.858ms`, CPU `91.3%`, RSS `64.55 MB`.

---

## 5. Reliability Verification
- **Event Loss:** **None** (`2,700/2,700` sustained; `3,000/3,000` error-load; `12,000/12,000` burst).
- **Duplicate Handling:** **Exact** (`100/100` duplicates skipped without creating duplicate findings).
- **Tenant Isolation:** **Intact** (`450` isolated contexts across 5 tenants with overlapping `call_id`s; `90` calls each for `tenant-0` and `tenant-1`).
- **Audit Preservation:** **Intact** (`2,850` append-only audit records preserved in sustained run).
- **Latency Under Load:** `p99` rose modestly from `36.4ms` (`c=4`) to `53.2ms` (`c=32`), and sustained `p95` shifted from `23.2ms` (first 5s) to `33.3ms` (last 5s) with no timeouts or errors.

---

## 6. Bottlenecks & Limitations
1. **Single-Writer SQLite Serialization:** Throughput plateaus around **~321–346 events/sec** from `c=8` through `c=32` because `AuditStore._lock` and SQLite WAL serialize writes.
2. **In-Process Measurement:** Benchmarks call `pipeline.ingest_and_verify` directly without HTTP/JSON network overhead.
3. **Offline Semantic Provider:** Uses `LocalDeterministicSemanticProvider`; an external LLM (`OpenAICompatibleSemanticProvider`) would add network latency (hundreds of ms) if invoked per turn.
4. **Memory Growth:** RSS grew from `47 MB` (`100` calls) to `82.7 MB` (`2,000` calls) due to in-memory `ConversationContextService._contexts` and `IngestionService._seen_fingerprints`.

---

## 7. Target Assessment: 100,000 Calls/Day
**Verdict: PARTIALLY DEMONSTRATED**

- **Demonstrated:** In-process single-node throughput (**321–346 events/sec** burst, **179.88 events/sec** sustained) exceeds the **10x** (`69.44 ev/s`) and **20x** (`138.89 ev/s`) targets with zero errors and intact multi-tenant/duplicate/audit invariants.
- **Not Yet Demonstrated:** Full HTTP-level load over Uvicorn, 24-hour soak testing (memory eviction/bounding of `_contexts` and `_seen_fingerprints`), external LLM latency under load, and PostgreSQL multi-worker scaling.
