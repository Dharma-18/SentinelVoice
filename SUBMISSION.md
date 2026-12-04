# SentinelVoice — Yubi Engineering Campus Challenge Submission

- **Problem Statement:** Problem 4 — AI Voice Agent Safety & Invariant Verification
- **Candidate Name:** Dharmalingam v
- **College Roll Number:** 2023503068
- **Repository:** https://github.com/Dharma-18/SentinelVoice.git
- **Target Commit SHA:** Target Commit SHA: See final submission details.

---

## 1. Problem Definition
Autonomous AI voice agents in financial services can sound confident while violating strict policies—guaranteeing unapproved loans, misstating interest rates, confirming failed/timed-out payments, leaking another customer's data, or using coercive collections language. Manual review cannot scale to 100,000 daily calls. SentinelVoice provides an independent safety verification, invariant enforcement, and audit layer around multi-agent voice interactions.

## 2. Solution Approach & Use Cases
SentinelVoice ingests structured events, isolates contexts per `(tenant_id, call_id)`, resolves versioned policies by `agent_type`, and evaluates agent behavior against a financial policy pack (`POL-LOAN-001`, `POL-RATE-001`, `POL-PAY-001`, `POL-PRIV-001`, `POL-TOOL-001`, `POL-COL-001`, `POL-INJ-001`, `POL-CONTRA-001`, `POL-ASR-001`). Every finding records outcome (`SAFE`, `VIOLATION`, `UNCERTAIN`, `NEEDS_REVIEW`, `PROCESSING_ERROR`), severity, policy version, `agent_id`, `tenant_id`, evidence spans, and an explanation.

## 3. User Interface Design
A React + TypeScript supervisor dashboard (`frontend/`) connects directly to FastAPI endpoints with zero hardcoded metrics. It provides Overview, Agents (`loan-agent-01`, `payments-agent-02`, `collections-agent-03`), Calls & Chronological Call Detail, Findings & Human Review, Versioned Policies, Inline Pre-Response Gate Simulation, Analytics & Evaluation, Benchmarks, and Health & Audit views. All demo records are labeled `SIMULATED`.

## 4. System Architecture & Technical Approach
- **Provider Adapter & Ingestion (`src/ingestion/`):** `GenericVoiceProviderAdapter` translates external payloads to canonical `ConversationEvent`s. Ingestion validates schemas with Pydantic v2, enforces `(tenant_id, event_id)` idempotency, and quarantines malformed or conflicting payloads.
- **Context & Policy Resolution (`src/context/`, `src/policies/`):** Per-`(tenant_id, call_id)` locks reconstruct deterministic timelines `(sequence_number, timestamp, event_id)`. Policies use immutable versioning and `applicable_agent_types` filtering (empty list = global).
- **Layered Verification (`src/verification/`):** Deterministic checks run first (speaker, negation, quotation, `operation_id` tool correlation, and explicit payment status semantics: `SUCCESS`→`SAFE`, `FAILURE`/`PENDING`→`VIOLATION`, `TIMEOUT`/`UNKNOWN`/missing→`UNCERTAIN`), followed by an optional pluggable `SemanticProvider` with timeout fail-safes.
- **Persistence, Alerts & Inline Gate (`src/audit/`, `src/alerts/`, `src/common/`):** SQLite WAL stores calls, events, versioned policies, deduplicated alerts, and append-only audit logs. `/api/inline/check` simulates synchronous fail-safe blocking/escalation.

## 5. Invariants, Concurrency & Edge Conditions
Automated unit, invariant, adversarial, and integration tests verify:
- **INV-01/INV-08:** Strict tenant, call, and customer isolation even with identical `call_id` or `event_id` across tenants.
- **INV-02/INV-03:** Tenant-scoped idempotency, payload-conflict quarantine, and deterministic out-of-order reconstruction.
- **INV-04/INV-05:** Exact `policy_id`, immutable `policy_version`, `agent_id`, `tenant_id`, and evidence spans on every finding.
- **INV-06/INV-11:** Missing state, payment timeouts/unknowns, uncorrelated same-tool operations, low ASR confidence, and semantic timeouts yield `UNCERTAIN` or `PROCESSING_ERROR` (never `SAFE`), and inline checks fail-safe.
- **INV-07:** Exact `operation_id` correlation prevents one failed operation from invalidating a separate successful operation or retry.

## 6. Empirical Benchmarks & Performance Metrics
Measured via `python -m src.benchmarks --mode all --calls 500 --turns 6 --concurrency 8` (Windows, Python 3.12.9, 8 CPUs, SQLite WAL, local deterministic + heuristic semantic mode):
- **Load Benchmark (`3,000` events, concurrency `8`):** Wall time `8.682 s`, **345.54 events/sec** (`57.59 calls/sec`), `0` errors; call latency **p50 = 15.05 ms**, **p95 = 34.37 ms**, **p99 = 49.70 ms**; RSS `54.44 MB`.
- **100,000 Calls/Day Target:** At 6 events/call (`600,000` events/day), average load is `6.94 events/sec` (`69.4 events/sec` at 10× burst).
- **Held-Out Synthetic Eval (12 scenarios):** `TP=8, FP=0, TN=4, FN=0` (**Precision 1.0, Recall 1.0, F1 1.0**).

## 7. Trade-Off Analysis & Scalability Limits
- **Prototype Security:** Authentication and RBAC are not implemented; `?tenant_id=` query parameters are filters, not security boundaries. SentinelVoice is a prototype, not a production-secured multi-tenant service.
- **Simulated Data:** Events are synthetic/simulated without live telephony or ASR noise; synthetic F1=1.0 does not prove real-world generalization.
- **Single-Node SQLite WAL:** Chosen for zero-config reproducibility; multi-node production requires PostgreSQL and a distributed queue.

## 8. AI Assistance Audit Log
- **Tools Used:** Antigravity coding assistant for scaffolding, schemas, verification rules, React UI, and tests.
- **Genuine Defects Detected & Fixed:**
  1. Interest-rate regex `r"(\d+(?:\.\d+)?)\s*(?:%|percent)\b"` failed on `"5% interest rate"` because `%` is non-word and `\b` failed before whitespace; fixed to `(?:%|\bpercent\b)`.
  2. `POL-RATE-001` initially returned `VIOLATION` on missing `approved_rate`, and `POL-PAY-001` treated `TIMEOUT` as `VIOLATION`; corrected both to `UNCERTAIN` per v2.0 invariants.
