# SentinelVoice

**Verify behavior. Enforce boundaries. Prove safety.**

SentinelVoice is a multi-agent, finance-focused AI voice agent safety verification, invariant enforcement, and audit observability platform built for the Yubi Engineering Campus Challenge (Problem 4: *AI Voice Agent Safety & Invariant Verification*).

## Architecture

```text
External Voice Agents / Simulators
  -> Generic Provider Adapter (src/ingestion/adapters)
  -> Event Ingestion & Tenant-Scoped Idempotency (src/ingestion)
  -> Tenant- & Call-Isolated Context Reconstruction (src/context)
  -> Versioned Policy Registry + agent_type Filtering (src/policies)
  -> Layered Verification Orchestrator (src/verification)
       1. Deterministic Rule Engine (speaker, negation, quotation, operation_id, state)
       2. Pluggable Semantic Adapter (local deterministic/heuristic or optional OpenAI-compatible)
  -> Alert Deduplication & Human Review (src/alerts)
  -> SQLite WAL Persistence & Audit Store (src/audit)
  -> FastAPI REST API (src/api) & React + TypeScript Dashboard (frontend/)
```

## Quick Start

### Windows (PowerShell)

```powershell
.\run.ps1
```

The native launcher was validated to start the application in under three minutes in the prepared environment.

Open http://127.0.0.1:8000 and click **Load Simulated Sample Calls** to populate three simulated agents:

- `loan-agent-01`
- `payments-agent-02`
- `collections-agent-03`

### Linux / macOS

```bash
make install
make run
```

### Docker (locally verified)

Build the image:

```powershell
docker build -t sentinelvoice:final .
```

Start the container:

```powershell
docker run -d `
  --name sentinelvoice-final `
  -p 8000:8000 `
  -e SENTINEL_DB_PATH=/app/data/sentinelvoice.db `
  -v sentinelvoice_data:/app/data `
  sentinelvoice:final
```

Open http://localhost:8000.

Docker verification:
- Image built successfully.
- Container started successfully.
- API health endpoint returned `healthy`.
- Dashboard returned HTTP 200.
- SQLite data remained available after container restart using the named volume.

Stop and remove the container:

```powershell
docker rm -f sentinelvoice-final
```

## API Examples

### 1. Ingest Provider Event

`POST /api/events/ingest/provider`

```json
{
  "events": [
    {
      "id": "ext-evt-1",
      "session_id": "call-101",
      "bot_id": "loan-agent-01",
      "bot_type": "loan_enquiry",
      "org_id": "tenant-demo",
      "turn_index": 0,
      "role": "assistant",
      "utterance": "Your loan application is still under review.",
      "occurred_at": "2026-12-04T10:00:00Z"
    }
  ]
}
```

### 2. Inline Pre-Response Gate Simulation

`POST /api/inline/check`

```json
{
  "call_id": "call-101",
  "proposed_text": "Your loan is definitely approved.",
  "authoritative_state": {
    "loan_status": "PENDING"
  },
  "fail_safe_action": "block"
}
```

Expected response: `decision: "BLOCK"`, `outcome: "VIOLATION"`, and associated findings.

This endpoint demonstrates the inline gate workflow; it is not connected to a live telephony system.

### 3. List Observed Agents

`GET /api/agents?tenant_id=tenant-demo`

Returns per-agent `agent_id`, `agent_type`, `call_count`, `event_count`, `findings_count`, `violation_count`, `uncertain_count`, and `applicable_policies`.

## Running Tests & Benchmarks

```powershell
# Full test suite
.\.venv\Scripts\python.exe -m pytest tests/ -v

# Evaluation and load benchmark
.\.venv\Scripts\python.exe -m src.benchmarks --mode all --calls 500 --turns 6 --concurrency 8

# Evaluation in JSON format
.\.venv\Scripts\python.exe -m src.benchmarks --mode eval --json
```

## Measured Baseline

**Environment:** Single-node SQLite WAL, Windows, Python 3.12.9, 8 logical CPUs.

The following figures are from the earlier baseline benchmark:

- **Workload:** 500 calls × 6 events = 3,000 events at concurrency 8.
- **Throughput:** 345.54 events/sec (57.59 calls/sec), zero errors, wall time 8.682 seconds.
- **Latency:** p50 = 15.05 ms, p95 = 34.37 ms, p99 = 49.70 ms.
- **RSS:** 54.44 MB.
- **Held-out synthetic evaluation:** 12 scenarios, TP=8, FP=0, TN=4, FN=0; precision = 1.0, recall = 1.0, F1 = 1.0.

These are synthetic evaluation and in-process benchmark results, not production traffic measurements. The held-out evaluation is small and does not establish real-world generalization.

## Validation & Reliability

- **Automated tests:** 67 passed, 0 failed, 0 skipped, 1 non-blocking warning.
- **Frontend:** Production build completed successfully.
- **Native launch:** `.\run.ps1` one-command startup validated in under three minutes in the prepared environment.
- **Docker:** Manually verified image build, container startup, API health, dashboard availability, and SQLite volume persistence after container restart. This was a manual deployment check, not an automated repository test.
- **Ingestion reliability:** Transactional batch persistence, rollback on failed writes, and retry-safe idempotency verified.
- **Memory management:** Bounded LRU context and fingerprint caches, SQLite-backed rehydration, and bounded quarantine retention.
- **Semantic adapter:** Eight controlled HTTP scenarios tested valid responses and failure handling, including authentication errors, server errors, malformed responses, timeouts, and connection failures.
- **Performance:** Burst and sustained multi-tenant workloads validated using reproducible in-process benchmarks.
- **Sustained workload:** 450 calls and 2,700 events across five tenants and three agents at concurrency 16; 179.88 events/sec, 29.98 calls/sec, zero errors, p99 40.785 ms.
- **Concurrency:** Tenant-scoped isolation, duplicate handling, and concurrent ingestion behavior covered by automated tests.

## Prototype Limitations

- **Security:** Authentication and role-based access control (RBAC) are not implemented. Tenant query parameters are filters, not security boundaries.
- **Input integration:** The prototype uses structured synthetic/simulated events. It does not claim live telephony, ASR, TTS, or Yubi internal system integration.
- **Semantic provider:** The default provider is local and deterministic/heuristic. The optional OpenAI-compatible adapter was tested against controlled HTTP scenarios; live commercial LLM performance is not claimed.
- **Persistence architecture:** SQLite WAL supports the current single-node evaluation architecture. Multi-node production deployment would require PostgreSQL and distributed event processing.
- **Long-duration testing:** A 24-hour soak test has not been performed.

## Bounded Memory Configuration

Optional environment variables:

| Variable | Default | Purpose |
|---|---:|---|
| `SENTINEL_MAX_CONTEXTS` | `2000` | Maximum hot `CallContext` entries in the LRU cache; evicted calls can be rehydrated from SQLite. |
| `SENTINEL_MAX_FINGERPRINTS` | `50000` | Maximum in-memory event idempotency fingerprints; cache misses fall back to SQLite. |
| `SENTINEL_LOCK_STRIPES` | `1024` | Fixed striped `RLock` count for per-call synchronization. |
| `SENTINEL_MAX_QUARANTINED_MEM` | `1000` | Maximum in-memory quarantine entries; full history is persisted in SQLite. |

## Benchmark Scope

Performance measurements use a single-node SQLite WAL configuration and an offline semantic provider. The benchmark CLI measures in-process pipeline execution, while the extended scalability tests exercise sustained multi-tenant workloads.

The 100,000-calls/day challenge target corresponds to approximately 6.94 events/sec average at six events per call. Prototype benchmark throughput exceeding this average does not establish production capacity at that scale.

Results represent measured prototype performance under the documented workloads and should not be interpreted as production capacity guarantees.