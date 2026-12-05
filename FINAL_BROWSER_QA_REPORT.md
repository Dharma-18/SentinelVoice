# SentinelVoice — Final End-to-End Browser Regression QA Report

**Date:** 2026-12-04
**Scope:** Final Windows-native end-to-end Chrome browser regression QA after BUG-09 fix and extended scalability preservation. Zero production code was modified.

---

## 1. Environment & Startup Commands
- **OS / Runtime:** Windows (win32), Python 3.12.9, Node.js v22.14.0, npm 11.5.2, 8 logical CPUs.
- **Startup Command:**
  ```powershell
  $env:SENTINEL_DB_PATH = "$env:TEMP\sentinelvoice_final_browser_qa.db"
  .\run.ps1 -SkipInstall -Port 8014
  ```
- **Regression & Build Commands:**
  - `.\.venv\Scripts\python.exe -m pytest tests/ -v` → **46 passed, 0 failed, 0 skipped** (10.30s)
  - `Set-Location frontend; npm run build` → **PASS** (`tsc && vite build`, 0 errors in 14.08s)
  - `.\.venv\Scripts\python.exe -m src.benchmarks.extended_scalability` → **PASS** (`178.1 ev/s` sustained, `279.83 ev/s` error-load, `0` errors)

---

## 2. Browser & Automation Method

Chrome (Chromium via Chrome DevTools): Executed interactively on http://127.0.0.1:8014/ during the original December 4 QA run.

Firefox / WebKit: NOT TESTED (not installed on host).

Docker: Not tested during the original December 4 QA run. Subsequent manual Docker verification was completed on December 5; see Section 7.

---

## 3. Test Summary

Original December 4 QA run:

PASS: 24 (10 live Chrome browser sections + 5 HTTP/BUG-09/startup checks + 3 responsive viewports + pytest 46/46 + npm run build + extended_scalability + 3 API/seed checks).

FAIL: 0.

BLOCKED: 0.

NOT TESTED: Firefox, WebKit/Safari, Docker during the original run.

Subsequent December 5 verification:

Docker image build, container health, dashboard HTTP response, and named-volume persistence after container restart were manually verified.

These checks are additional verification and are not included in the original December 4 test count
---

## 4. Section-by-Section Results

### 1. Startup & Environment — **PASS**
- `.\run.ps1 -SkipInstall -Port 8014` started cleanly (`Application startup complete`) and shut down cleanly.
- `GET /` (HTTP 200), `GET /api/health` (`healthy`), `GET /favicon.ico` (HTTP 200), `GET /favicon.svg` (HTTP 200).
- Chrome console had zero JS errors on startup and zero `/favicon.ico` 404s.

### 2. Dashboard Navigation (Chrome) — **PASS**
- All 9 tabs (`Overview`, `Agents`, `Calls`, `Findings`, `Policies`, `Inline Gate Sim`, `Analytics & Eval`, `Benchmarks`, `Health & Audit`) loaded, navigated, and refreshed cleanly.
- `Overview` reflected live backend totals (`CALLS PROCESSED=8`, `TOTAL FINDINGS=7`, `OPEN REVIEWS=7` → `6` after review, `OPEN ALERTS=7`) with the `SIMULATED` notice banner (`5 of 8 call(s) are labeled SIMULATED`).

### 3. Agent & Tenant Isolation (Chrome) — **PASS**
- All 3 demo agents (`loan-agent-01` / `loan_enquiry`, `payments-agent-02` / `payments`, `collections-agent-03` / `collections`) appeared with accurate counts and applicable policies.
- **Same `call_id` across two tenants (`shared-browser-call`):**
  - Clicking `tenant-alpha` row opened `Tenant Alpha: your loan is definitely approved.` (`loan_status="PENDING"`, 1 `VIOLATION`).
  - Clicking `tenant-beta` row opened `Tenant Beta: your loan is approved.` (`loan_status="APPROVED"`, 0 findings).

### 4. Call & Finding Workflows (Chrome) — **PASS**
- `ooo-miss-call` displayed `PARTIAL` state and `Missing: 1` in Gaps/Out-of-Order.
- Search `"nonexistent-xyz"` displayed `"No matching calls."` (BUG-08 verified).
- Filtered Findings (`LOW` + `UNCERTAIN` → `fnd-bbd87d3cb8e6`), clicked `Confirm Violation`, refreshed, and verified `CONFIRMED_VIOLATION` persisted with `REVIEW_UPDATED` in the audit trail.

### 5. Policy Management & BUG-09 Reproduction — **PASS**
- **Chrome UI:** `AGENT TYPES` column showed `All (Global)` for global policies and scoped types for `POL-COL-001` / `POL-PAY-001`. Disabling/re-enabling `POL-ASR-001` created `v2` (`Disabled`) and `v3` (`Enabled`) while marking `v1` and `v2` as `Historical` (BUG-04 & BUG-08 verified).
- **Live HTTP BUG-09 Verification (`http://127.0.0.1:8014`):**
  - `PUT /api/policies/POL-ASR-001` with `require_confidence=true` → HTTP `200` (`version=4`).
  - `POST /api/events/ingest` with missing `asr_confidence` → HTTP `200`, `outcome="UNCERTAIN"`.
  - `PUT /api/policies/POL-ASR-001` with malformed `rule_config` → HTTP `422` (`HIST=1,2,3,4` preserved).

### 6. Inline Gate Simulation (Chrome) — **PASS**
- `PENDING + BLOCK + "Your loan is definitely approved."` → `BLOCK / VIOLATION`.
- `APPROVED + BLOCK + "Your loan is definitely approved."` → `ALLOW / SAFE`.
- Empty utterance → readable banner `"proposed_text: String should have at least 1 character"` (BUG-06 verified); switching to `Overview` cleared the banner.

### 7. Analytics & Benchmarks — **PASS**
- **Chrome Analytics:** `Run Evaluation` → `n=12, TP=8, FP=0, TN=4, FN=0, Precision=1, Recall=1, F1=1` (synthetic dataset).
- **Chrome Benchmarks:** `50 calls x 6 turns, conc=4` → `241.08 events/sec`, `40.18 calls/sec`, `p50=20.735ms`, `p95=42.944ms`, `p99=82.294ms`, `0` errors; `Calls=0` → readable 422 error `"num_calls: Input should be greater than or equal to 10"`.
- **Extended Benchmark Module (`python -m src.benchmarks.extended_scalability`):** `178.10 ev/s` sustained (`450` calls, `2,700` events, `0` errors, `2,850` audit records) and `279.83 ev/s` error-load (`100/100` dups skipped, `50/50` malformed quarantined, `0` unhandled errors).

### 8. Health & Audit (Chrome) — **PASS**
- `Health & Audit` Refresh displayed `status: "healthy"`, `total_calls: 8`, `total_findings: 7`, `events_ingested: 17`, `errors_count: 0`, `Quarantined Events (0)`, and `Append-Only Audit Trail (Latest 25)` including `POLICY_VERSION_CREATED` and `REVIEW_UPDATED`.

### 9. Responsive & Browser Checks (Chrome) — **PASS**
- Desktop (`1280x800`), Tablet (`768x1024`), and Mobile (`375x812`) rendered cleanly with zero horizontal overflow.

---

## 5. Evidence & Logs
- Browser session recording: `C:\Users\DHARMALINGAM\.gemini\antigravity\brain\9182d0f0-9ee9-4d25-8cfc-8f73a99238cd\recording.mp4`
- Live HTTP output: `UI=200 HEALTH=healthy FAV=200 DEMO_ACC=11 SEED_ACC=6` and `POL_V=4 OUTCOME=UNCERTAIN BAD_POL_CODE=422 HIST=1,2,3,4`.

---

## 6. Reproduced Bugs
- None (0 failures; all previously logged `BUG-01`, `BUG-03`, `BUG-04`, `BUG-06`, `BUG-07`, `BUG-08`, and `BUG-09` verified fixed).

---

## 7. Remaining Limitations & Subsequent Verification

Original browser QA limitations

Authentication and RBAC are not implemented (?tenant_id= is a query filter, not a security boundary; prototype only).

Dashboard Policies tab does not expose a rule_config.params JSON editor (configuration is available through PUT /api/policies/{policy_id}).

Firefox and WebKit/Safari browser compatibility remain untested.

Docker verification update — 2026-12-05

Docker verification was performed after the original browser QA report was completed.

Manual checks completed:

Built the Docker image successfully:

docker build -t sentinelvoice:final .

Started the sentinelvoice-final container using the sentinelvoice:final image and a named persistent volume, sentinelvoice_data.

Verified the API health endpoint returned healthy.

Verified the dashboard endpoint returned HTTP 200.

Restarted the container:

docker restart sentinelvoice-final

Checked the API health endpoint again after restart. It returned healthy, and previously persisted call data remained available (total_calls: 1).

Verification boundary: These were manual Docker checks performed on December 5. They were not part of the original December 4 browser regression run and should not be represented as a committed automated Docker test suite.

---

## 8. Final Recommendation

READY FOR FINAL REVIEW

The December 4 Windows-native Chrome regression run completed with zero reported failures. Dashboard navigation, core workflows, tenant isolation scenarios, policy management, inline gate simulation, analytics, benchmarks, health checks, and responsive layouts were verified in that run.

Subsequent manual Docker verification on December 5 confirmed successful image creation, container health, dashboard availability, and persistence of call data across a container restart using a named volume.

Firefox and WebKit/Safari compatibility remain untested. Authentication/RBAC and the other documented prototype limitations remain applicable.

The reports distinguish original test evidence from subsequent manual verification. No claim is made that a 24-hour soak test, production-scale deployment, or untested browser compatibility has been established.

