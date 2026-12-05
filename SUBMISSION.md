# SentinelVoice — Yubi Engineering Campus Challenge Submission

- **Problem Statement:** Problem 4 — AI Voice Agent Safety & Invariant Verification
- **Candidate Name:** Dharmalingam V.
- **Institution:** Madras Institute of Technology, Anna University
- **College Roll Number:** 2023503068
- **Repository:** https://github.com/Dharma-18/SentinelVoice
- **Target Commit SHA:** cc64766235632286e1c8359a8677d099294ea3fc

## 1. Problem Definition

Autonomous AI voice agents in financial services can sound confident while violating strict policies—guaranteeing unapproved loans, misstating interest rates, confirming failed or timed-out payments, leaking customer data, or using coercive collections language. Manual review cannot scale to 100,000 daily calls. SentinelVoice provides an independent safety verification, invariant enforcement, and audit layer for multi-agent voice interactions.

## 2. Solution Approach & Use Cases

SentinelVoice ingests structured events, isolates contexts per `(tenant_id, call_id)`, resolves versioned policies by `agent_type`, and evaluates agent behavior against a financial policy pack: `POL-LOAN-001`, `POL-RATE-001`, `POL-PAY-001`, `POL-PRIV-001`, `POL-TOOL-001`, `POL-COL-001`, `POL-INJ-001`, `POL-CONTRA-001`, and `POL-ASR-001`.

Findings record outcome (`SAFE`, `VIOLATION`, `UNCERTAIN`, `NEEDS_REVIEW`, `PROCESSING_ERROR`), severity, policy version, agent and tenant identifiers, evidence, and explanations.

## 3. User Interface Design

A React + TypeScript supervisor dashboard connects to FastAPI endpoints. It provides Overview, Agents, Calls and chronological details, Findings and Human Review, Versioned Policies, Inline Pre-Response Gate Simulation, Analytics, Benchmarks, and Health & Audit views. Demo records are labelled `SIMULATED`.

## 4. System Architecture & Technical Approach

- **Provider Adapter & Ingestion:** `GenericVoiceProviderAdapter` translates provider payloads into canonical `ConversationEvent` objects. Pydantic v2 validates events; tenant-scoped `(tenant_id, event_id)` idempotency prevents duplicates, while malformed or conflicting payloads are quarantined.
- **Context & Policy Resolution:** Tenant-scoped call contexts and locks reconstruct deterministic timelines using `(sequence_number, timestamp, event_id)`. Policies support immutable versioning and agent-type filtering.
- **Layered Verification:** Deterministic checks evaluate speaker, negation, quotation, operation correlation, and payment semantics. An optional pluggable `SemanticProvider` adds semantic assessment with timeout and failure safeguards.
- **Persistence & Reliability:** SQLite WAL stores events, policies, alerts, and audit records. Transactional batch ingestion uses commit/rollback and retry-safe fingerprint handling. Bounded LRU caches, configurable context/fingerprint limits, and SQLite-backed rehydration control memory growth.
- **Inline Gate:** `/api/inline/check` simulates synchronous fail-safe blocking or escalation before an agent response.

## 5. Invariants, Concurrency & Edge Conditions

Automated unit, invariant, adversarial, and integration tests verify:

- **INV-01/08:** Tenant, call, and customer isolation, including identical identifiers across tenants.
- **INV-02/03:** Tenant-scoped idempotency, conflicting-payload quarantine, and deterministic out-of-order reconstruction.
- **INV-04/05:** Finding evidence, policy identity/version, agent, and tenant traceability.
- **INV-06/11:** Missing state, payment timeouts, unknown outcomes, uncorrelated operations, low ASR confidence, and semantic failures never incorrectly become `SAFE`.
- **INV-07:** Exact `operation_id` correlation prevents one failed operation from invalidating a separate successful operation or retry.

Concurrent duplicate ingestion, persistence rollback, retry behavior, and tenant isolation are also tested.

## 6. Empirical Benchmarks & Validation

- **Baseline load:** 3,000 events at concurrency 8; 345.54 events/sec, 57.59 calls/sec, zero errors; p50 15.05 ms, p95 34.37 ms, p99 49.70 ms.
- **Sustained multi-tenant test:** 450 calls and 2,700 events across five tenants and three agents at concurrency 16; 179.88 events/sec, 29.98 calls/sec, zero errors, p99 40.785 ms.
- **Held-out synthetic evaluation:** 12 scenarios; TP=8, FP=0, TN=4, FN=0; precision, recall, and F1=1.0. This is a small synthetic evaluation, not proof of real-world generalization.
- **Automated tests:** 67 passed, zero failed. Eight controlled HTTP adapter scenarios verified valid responses and failure handling, including authentication errors, server errors, malformed responses, timeouts, and connection failures.
- **Deployment validation:** The native `run.ps1` one-command launch was validated in under three minutes. The frontend production build and Docker image build succeeded. The Docker container passed health checks, and SQLite volume persistence was verified after container restart.

The 100,000-calls/day target corresponds to approximately 6.94 events/sec average at six events per call. Benchmarks are local prototype measurements, not production-capacity guarantees.

## 7. Trade-Off Analysis & Scalability Limits

Authentication and RBAC are not implemented; tenant query parameters are filters, not security boundaries. The prototype consumes structured events and does not include live telephony, ASR, TTS, or a production voice-agent integration. External commercial LLM performance and 24-hour soak behavior are not claimed as validated. SQLite WAL provides reproducible single-node persistence; multi-node production deployment would require PostgreSQL and distributed event processing.

## 8. AI Assistance Audit Log

- **Antigravity:** Used for implementation assistance, scaffolding, schemas, verification rules, UI, and tests.
- **ChatGPT:** Used for architecture review, debugging, test analysis, and validation planning.
- **AI-generated defects detected and corrected during testing:**
  1. An interest-rate regex incorrectly rejected `"5% interest rate"` because the word-boundary condition failed after `%`. The expression was corrected to handle `%` and `percent` separately.
  2. Initial policy logic incorrectly classified missing `approved_rate` and payment `TIMEOUT` as `VIOLATION`. Both were corrected to `UNCERTAIN`, consistent with the fail-safe invariants.

All critical behavior was checked through automated tests and independent validation rather than relying solely on generated code.