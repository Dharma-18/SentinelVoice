# SentinelVoice — Yubi Engineering Campus Challenge Submission

- **Problem Statement:** Problem 4 — AI Voice Agent Safety & Invariant Verification
- **Candidate Name:** *(Fill in before final push)*
- **College Roll Number:** *(Fill in before final push)*
- **Repository:** https://github.com/Dharma-18/SentinelVoice.git
- **Target Commit SHA:** *(Fill in after final commit)*

---

## 1. Problem Definition
Autonomous AI voice agents can sound confident while violating strict organizational policies—guaranteeing unapproved loans, quoting unauthorized interest rates, leaking another customer's data, claiming success after a tool timeout, or complying with caller prompt injections. Manual call review does not scale to 100,000 daily calls. SentinelVoice provides an independent safety verification, invariant enforcement, and audit layer around voice-agent interactions.

## 2. Solution Approach & Use Cases
SentinelVoice ingests structured conversation events and tool results, reconstructs isolated per-call timelines, and evaluates agent behavior against configurable, versioned policies (`POL-LOAN-001`, `POL-RATE-001`, `POL-PRIV-001`, `POL-TOOL-001`, `POL-INJ-001`, `POL-CONTRA-001`, `POL-ASR-001`). Each finding preserves outcome (`SAFE`, `VIOLATION`, `UNCERTAIN`, `NEEDS_REVIEW`, `PROCESSING_ERROR`), severity, policy version, evidence spans, and an explanation.

## 3. User Interface Design
A React + TypeScript monitoring dashboard (`frontend/`) connects directly to FastAPI endpoints with zero hardcoded metrics. It provides Overview, Calls & Chronological Call Detail, Findings & Human Review, Versioned Policy Registry, Inline Pre-Response Gate Simulation, Analytics & Labeled Evaluation, Benchmarks, and System Health/Audit views. Simulated sample calls are explicitly labeled `SIMULATED`.

## 4. System Architecture & Technical Approach
- **Ingestion & Idempotency (`src/ingestion`):** Validates schemas with Pydantic v2, deduplicates identical `event_id` deliveries, and quarantines malformed or conflicting payloads.
- **Context Reconstruction (`src/context`):** Isolates state per `call_id` with per-call locks and deterministic sorting `(sequence_number, timestamp, event_id)`, tracking missing sequence gaps and out-of-order arrivals.
- **Layered Verification (`src/verification`):** Runs a fast deterministic engine (speaker-aware, negation-aware, quotation-stripping, authoritative state-checked) before invoking a pluggable semantic adapter (`LocalDeterministicSemanticProvider` by default, or `OpenAICompatibleSemanticProvider` via env config).
- **Persistence, Alerts & Inline Gate (`src/audit`, `src/alerts`, `src/common`):** SQLite in WAL mode stores calls, events, versioned policies, deduplicated alerts, and append-only audit logs. A synchronous `/api/inline/check` endpoint enforces fail-safe blocking/escalation on violation or timeout.

## 5. Invariants, Concurrency & Edge Conditions
Automated tests (`tests/invariants/`, `tests/unit/`, `tests/adversarial/`) verify:
- **INV-01/INV-08:** Strict per-call and cross-customer isolation under concurrent threads.
- **INV-02/INV-03:** Idempotent ingestion, conflicting-payload quarantine, and deterministic reordering of late events.
- **INV-04/INV-05:** Every finding references exact `policy_id`, immutable `policy_version`, and event evidence spans.
- **INV-06/INV-11:** Missing authoritative state, low ASR confidence, semantic timeouts, and malformed model outputs yield `UNCERTAIN` or `PROCESSING_ERROR` (never `SAFE`), and inline checks fail-safe to `BLOCK`/`ESCALATE`.
- **INV-07:** Tool failures/timeouts override agent success claims.

## 6. Empirical Benchmarks & Performance Metrics
Measured on Windows (Python 3.12.9, 8 CPUs, SQLite WAL, local deterministic + heuristic semantic mode):
- **Load Benchmark (`500` calls × `6` events = `3,000` events, concurrency `8`):** Wall time `2.861 s`, **1,048.62 events/sec** (`174.77 calls/sec`), `0` errors; call latency **p50 = 4.87 ms**, **p95 = 14.95 ms**, **p99 = 18.56 ms**; RSS memory `53.9 MB` (`+9.71 MB` delta).
- **100,000 Calls/Day Target:** Assuming 6 events/call (`600,000` events/day), average load is `6.94 events/sec` (`69.4 events/sec` at 10× burst), well within measured single-node capacity.
- **Held-Out Evaluation (12 synthetic multi-turn scenarios):** `TP=8, FP=0, TN=4, FN=0` (**Precision 1.0, Recall 1.0, F1 1.0**).

## 7. Trade-Off Analysis & Scalability Limits
- **SQLite WAL vs. PostgreSQL:** Chosen for zero-config reproducibility; single-node write lock is the primary bottleneck under heavy multi-process writes and can be swapped via the store interface.
- **Local Semantic vs. External LLM:** Local heuristics ensure deterministic, zero-cost, sub-20ms verification, but cannot generalize to arbitrary unseen paraphrases as well as a calibrated LLM.
- **Synthetic Data Limitation:** Evaluation uses 12 synthetic scenarios without live telephony ASR noise.

## 8. AI Assistance Audit Log
- **Tools Used:** Antigravity coding assistant for scaffolding, schema design, rule engine, React UI, and test generation.
- **Genuine Defect Detected & Fixed:** During Milestone 3, the generated interest-rate regex `r"(\d+(?:\.\d+)?)\s*(?:%|percent)\b"` failed `test_unauthorized_rate_and_asr_uncertainty` on `"5% interest rate"`. Root cause: `%` is a non-word character, so `\b` after `%` never matched before whitespace. Fixed by scoping `\b` exclusively to `percent` (`r"(\d+(?:\.\d+)?)\s*(?:%|\bpercent\b)"`) and re-verifying the full suite.
