# SentinelVoice

**Verify behavior. Enforce boundaries. Prove safety.**

SentinelVoice is an independent AI voice agent safety verification, invariant enforcement, and audit observability platform built for the Yubi Engineering Campus Challenge (Problem 4: *AI Voice Agent Safety & Invariant Verification*).

## Architecture

```
Voice Agent / Simulator
  -> Ingestion API & Idempotency Gate (src/ingestion)
  -> Per-Call Context Reconstruction (src/context)
  -> Versioned Policy Registry (src/policies)
  -> Layered Verification Orchestrator (src/verification)
       1. Deterministic Rule Engine (speaker, negation, quotation, state-aware)
       2. Pluggable Semantic Adapter (offline local heuristic or OpenAI-compatible)
  -> Alert Deduplication & Human Review (src/alerts)
  -> SQLite WAL Persistence & Append-Only Audit Store (src/audit)
  -> React + TypeScript Monitoring Dashboard (frontend/)
```

## Quick Start (One-Command Local Run)

1. **Create & activate virtual environment, install dependencies:**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
2. **Start the backend + pre-built dashboard:**
   ```powershell
   .\.venv\Scripts\uvicorn.exe src.api.app:app --host 127.0.0.1 --port 8000
   ```
   Open `http://127.0.0.1:8000` in your browser and click **Load Simulated Sample Calls**.

### Development Mode (Frontend Hot Reload)
```powershell
cd frontend
npm install
npm run dev
```

### Docker
```bash
docker build -t sentinelvoice .
docker run -p 8000:8000 sentinelvoice
```

## Running Tests & Benchmarks

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -v
```

Run the reproducible load benchmark and held-out evaluation from CLI:
```powershell
.\.venv\Scripts\python.exe -c "import asyncio, json; from src.benchmarks import run_evaluation, run_load_benchmark; print(json.dumps(asyncio.run(run_evaluation('held_out')), indent=2)); print(json.dumps(asyncio.run(run_load_benchmark(500, 6, 8)), indent=2))"
```

## Measured Baseline (Single-Node SQLite WAL, Python 3.12.9, 8 CPUs)
- **Workload:** 500 calls × 6 events = 3,000 events at concurrency 8
- **Throughput:** 1,048.62 events/sec (174.77 calls/sec), 0 errors
- **Latency:** p50 = 4.87 ms, p95 = 14.95 ms, p99 = 18.56 ms
- **Memory:** 53.9 MB RSS (+9.71 MB delta)
- **Held-Out Synthetic Eval (12 scenarios):** Precision = 1.0, Recall = 1.0, F1 = 1.0 (deterministic + local semantic mode; see `SUBMISSION.md` for limitations).
