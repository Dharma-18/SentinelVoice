# SentinelVoice

**Verify behavior. Enforce boundaries. Prove safety.**

SentinelVoice is a multi-agent, finance-focused AI voice agent safety verification, invariant enforcement, and audit observability platform built for the Yubi Engineering Campus Challenge (Problem 4: *AI Voice Agent Safety & Invariant Verification*).

## Architecture

```
External Voice Agents / Simulators
  -> Generic Provider Adapter (src/ingestion/adapters)
  -> Event Ingestion & Tenant-Scoped Idempotency (src/ingestion)
  -> Tenant- & Call-Isolated Context Reconstruction (src/context)
  -> Versioned Policy Registry + agent_type Filtering (src/policies)
  -> Layered Verification Orchestrator (src/verification)
       1. Deterministic Rule Engine (speaker, negation, quotation, operation_id, state)
       2. Pluggable Semantic Adapter (offline local heuristic or OpenAI-compatible)
  -> Alert Deduplication & Human Review (src/alerts)
  -> SQLite WAL Persistence & Append-Only Audit Store (src/audit)
  -> FastAPI REST API (src/api) & React + TypeScript Dashboard (frontend/)
```

## Quick Start (One-Command Local Run)

**Windows (PowerShell):**
```powershell
.\run.ps1
```
Then open `http://127.0.0.1:8000` and click **Load Simulated Sample Calls** to populate three simulated agents (`loan-agent-01`, `payments-agent-02`, `collections-agent-03`).

**Linux / macOS:**
```bash
make install
make run
```

**Docker (not verified locally; `docker` CLI not installed in local environment):**
```bash
docker build -t sentinelvoice .
docker run -p 8000:8000 sentinelvoice
```

## API Examples

**1. Ingest Provider Event (`POST /api/events/ingest/provider`):**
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

**2. Inline Pre-Response Gate Simulation (`POST /api/inline/check`):**
```json
{
  "call_id": "call-101",
  "proposed_text": "Your loan is definitely approved.",
  "authoritative_state": { "loan_status": "PENDING" },
  "fail_safe_action": "block"
}
```
Response: `decision: "BLOCK"`, `outcome: "VIOLATION"`, `findings: [...]`.

**3. List Observed Agents (`GET /api/agents?tenant_id=tenant-demo`):**
Returns per-agent `agent_id`, `agent_type`, `call_count`, `event_count`, `findings_count`, `violation_count`, `uncertain_count`, and `applicable_policies`.

## Running Tests & Benchmarks

```powershell
# Full test suite (unit, invariants, adversarial, integration, load)
.\.venv\Scripts\python.exe -m pytest tests/ -v

# Standalone evaluation + load benchmark CLI
.\.venv\Scripts\python.exe -m src.benchmarks --mode all --calls 500 --turns 6 --concurrency 8
.\.venv\Scripts\python.exe -m src.benchmarks --mode eval --json
```

## Measured Baseline (Single-Node SQLite WAL, Python 3.12.9, 8 CPUs)
- **Workload:** 500 calls × 6 events = 3,000 events at concurrency 8
- **Throughput:** 345.54 events/sec (57.59 calls/sec), 0 errors, wall time 8.682s
- **Latency:** p50 = 15.05 ms, p95 = 34.37 ms, p99 = 49.70 ms, RSS = 54.44 MB
- **Held-Out Synthetic Eval (12 scenarios):** Precision = 1.0, Recall = 1.0, F1 = 1.0 (`TP=8, FP=0, TN=4, FN=0`)

## Prototype Limitations
- **Not a production-secured multi-tenant service:**
  - Authentication is not implemented.
  - RBAC (role-based access control) is not implemented.
  - Tenant query parameters (`?tenant_id=...`) are filters, not security boundaries.
  - The current application is a prototype, not a production-secured multi-tenant service.
- **Simulated inputs:** Uses structured synthetic/simulated events; no live telephony, ASR, TTS, or Yubi internal system integration is claimed.
- **Single-process persistence:** SQLite WAL is designed for single-node local evaluation; multi-node production requires PostgreSQL and a distributed queue.

## Bounded Memory Configuration (Optional Env Vars)
- `SENTINEL_MAX_CONTEXTS=2000` — Max hot `CallContext` entries in LRU RAM (evicted calls rehydrate from SQLite).
- `SENTINEL_MAX_FINGERPRINTS=50000` — Max event idempotency fingerprints in LRU RAM (misses fall back to SQLite).
- `SENTINEL_LOCK_STRIPES=1024` — Fixed striped `RLock` count for per-call synchronization.
- `SENTINEL_MAX_QUARANTINED_MEM=1000` — Max in-memory quarantine entries (full history persisted in SQLite).
