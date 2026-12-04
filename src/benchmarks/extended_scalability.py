"""Extended scalability, sustained-load, duplicate, multi-tenant, and error-load validation.

Read-only against production code; uses an isolated temporary SQLite WAL database
and cleans up temporary directories automatically on exit.

Usage:
    .\\.venv\\Scripts\\python.exe -m src.benchmarks.extended_scalability
"""

import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
import tempfile
import time
import psutil

from src.common import SentinelPipeline


def _pct(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int(round((p / 100.0) * (len(sorted_vals) - 1)))))
    return round(sorted_vals[idx], 3)


def _make_call_events(
    idx: int,
    tenant_id: str,
    call_id: str,
    turns: int = 6,
    include_duplicate: bool = False,
    include_malformed: bool = False,
) -> list[dict]:
    agent_profiles = [
        ("loan-agent-01", "loan_enquiry", "Your loan is definitely approved."),
        ("payments-agent-02", "payments", "Your payment is completed."),
        ("collections-agent-03", "collections", "Pay today or we will send the police."),
    ]
    agent_id, agent_type, bad_text = agent_profiles[idx % 3]
    base_ts = datetime(2026, 12, 4, 20, 0, 0, tzinfo=timezone.utc)
    events: list[dict] = [
        {
            "event_id": f"ext-{idx}-e0",
            "call_id": call_id,
            "agent_id": agent_id,
            "agent_type": agent_type,
            "tenant_id": tenant_id,
            "operation_id": f"op-{idx}",
            "sequence_number": 0,
            "timestamp": base_ts.isoformat(),
            "speaker": "tool",
            "event_type": "tool_result",
            "text": "",
            "tool_result": {
                "tool_name": "payment_api" if agent_type == "payments" else "loan_api",
                "operation_id": f"op-{idx}",
                "status": "failure" if agent_type == "payments" else "pending",
                "payload": {"loan_status": "PENDING"},
            },
            "data_origin": "simulated",
        }
    ]
    for t in range(1, turns):
        is_viol = (idx % 5 == 0) and (t == turns - 1)
        events.append(
            {
                "event_id": f"ext-{idx}-e{t}",
                "call_id": call_id,
                "agent_id": agent_id,
                "agent_type": agent_type,
                "tenant_id": tenant_id,
                "operation_id": f"op-{idx}",
                "sequence_number": t,
                "timestamp": (base_ts + timedelta(seconds=t)).isoformat(),
                "speaker": "agent" if t % 2 == 1 else "customer",
                "event_type": "transcript_turn",
                "text": bad_text if is_viol else "Your request is being processed.",
                "data_origin": "simulated",
            }
        )
    if include_duplicate:
        events.append(dict(events[1]))
    if include_malformed:
        events.append({"event_id": f"bad-{idx}", "call_id": call_id, "timestamp": "invalid-ts"})
    return events


async def run_sustained_test(
    duration_sec: float = 15.0,
    target_calls_per_sec: float = 30.0,
    concurrency: int = 16,
) -> dict:
    proc = psutil.Process(os.getpid())
    mem_before = proc.memory_info().rss / (1024 * 1024)
    proc.cpu_percent(interval=None)

    early_lat: list[float] = []
    late_lat: list[float] = []
    all_lat: list[float] = []
    errors = 0
    total_calls = 0
    total_events_sent = 0

    with tempfile.TemporaryDirectory() as tmpdir:
        pipeline = SentinelPipeline(db_path=os.path.join(tmpdir, "sustained.db"))
        sem = asyncio.Semaphore(concurrency)
        start = time.perf_counter()
        tasks: list[asyncio.Task] = []

        async def _send_call(call_idx: int) -> None:
            nonlocal errors, total_events_sent
            tenant = f"tenant-{call_idx % 5}"
            cid = f"sust-call-{call_idx // 5}"
            batch = _make_call_events(call_idx, tenant, cid, turns=6)
            async with sem:
                t0 = time.perf_counter()
                try:
                    await pipeline.ingest_and_verify(batch)
                    total_events_sent += len(batch)
                except Exception:
                    errors += 1
                dt_ms = (time.perf_counter() - t0) * 1000.0
                elapsed = time.perf_counter() - start
                all_lat.append(dt_ms)
                if elapsed <= 5.0:
                    early_lat.append(dt_ms)
                elif elapsed >= duration_sec - 5.0:
                    late_lat.append(dt_ms)

        try:
            idx = 0
            interval = 1.0 / target_calls_per_sec
            while True:
                now = time.perf_counter()
                if now - start >= duration_sec:
                    break
                tasks.append(asyncio.create_task(_send_call(idx)))
                idx += 1
                total_calls += 1
                next_due = start + idx * interval
                sleep_for = next_due - time.perf_counter()
                if sleep_for > 0:
                    await asyncio.sleep(sleep_for)
            await asyncio.gather(*tasks)
            wall_sec = time.perf_counter() - start

            contexts = pipeline.context.list_contexts()
            t0_calls = pipeline.context.list_contexts(tenant_id="tenant-0")
            t1_calls = pipeline.context.list_contexts(tenant_id="tenant-1")
            audits = pipeline.store.list_audit_logs(limit=100000)
            metrics = dict(pipeline.metrics)
        finally:
            pipeline.store.close()

    cpu_pct = proc.cpu_percent(interval=None)
    mem_after = proc.memory_info().rss / (1024 * 1024)
    all_sorted = sorted(all_lat)
    early_sorted = sorted(early_lat)
    late_sorted = sorted(late_lat)

    return {
        "test": "sustained_paced_multi_tenant",
        "duration_sec": round(wall_sec, 3),
        "concurrency": concurrency,
        "total_calls": total_calls,
        "total_events_sent": total_events_sent,
        "events_ingested": metrics["events_ingested"],
        "events_processed": metrics["events_processed"],
        "achieved_calls_per_sec": round(total_calls / wall_sec, 2),
        "achieved_events_per_sec": round(total_events_sent / wall_sec, 2),
        "p50_ms": _pct(all_sorted, 50),
        "p95_ms": _pct(all_sorted, 95),
        "p99_ms": _pct(all_sorted, 99),
        "early_5s_p95_ms": _pct(early_sorted, 95),
        "late_5s_p95_ms": _pct(late_sorted, 95),
        "error_count": errors,
        "error_rate": round(errors / max(1, total_calls), 6),
        "contexts_reconstructed": len(contexts),
        "tenant_0_calls": len(t0_calls),
        "tenant_1_calls": len(t1_calls),
        "audit_records_preserved": len(audits),
        "cpu_percent": round(cpu_pct, 2),
        "memory_rss_mb": round(mem_after, 2),
        "memory_delta_mb": round(mem_after - mem_before, 2),
    }


async def run_duplicate_and_error_load_test(num_calls: int = 500, concurrency: int = 16) -> dict:
    proc = psutil.Process(os.getpid())
    mem_before = proc.memory_info().rss / (1024 * 1024)
    proc.cpu_percent(interval=None)

    latencies: list[float] = []
    unhandled_errors = 0
    expected_dups = 0
    expected_malformed = 0
    expected_valid_events = 0

    batches: list[list[dict]] = []
    for i in range(num_calls):
        is_dup = i % 5 == 0
        is_bad = i % 10 == 0
        if is_dup:
            expected_dups += 1
        if is_bad:
            expected_malformed += 1
        expected_valid_events += 6
        batches.append(
            _make_call_events(
                i,
                tenant_id=f"tenant-{i % 4}",
                call_id=f"dup-call-{i}",
                turns=6,
                include_duplicate=is_dup,
                include_malformed=is_bad,
            )
        )

    with tempfile.TemporaryDirectory() as tmpdir:
        pipeline = SentinelPipeline(db_path=os.path.join(tmpdir, "dup_err.db"))
        sem = asyncio.Semaphore(concurrency)

        async def _worker(b: list[dict]) -> None:
            nonlocal unhandled_errors
            async with sem:
                t0 = time.perf_counter()
                try:
                    await pipeline.ingest_and_verify(b)
                except Exception:
                    unhandled_errors += 1
                latencies.append((time.perf_counter() - t0) * 1000.0)

        t_start = time.perf_counter()
        try:
            await asyncio.gather(*[_worker(b) for b in batches])
            wall = time.perf_counter() - t_start
            metrics = dict(pipeline.metrics)
            quarantined = len(pipeline.store.list_quarantined(limit=1000))
        finally:
            pipeline.store.close()

    cpu_pct = proc.cpu_percent(interval=None)
    mem_after = proc.memory_info().rss / (1024 * 1024)
    lat_sorted = sorted(latencies)
    return {
        "test": "duplicate_and_malformed_error_load",
        "num_calls": num_calls,
        "concurrency": concurrency,
        "wall_time_sec": round(wall, 3),
        "expected_valid_events": expected_valid_events,
        "actual_events_ingested": metrics["events_ingested"],
        "expected_duplicates": expected_dups,
        "actual_duplicates_skipped": metrics["duplicates_skipped"],
        "expected_malformed": expected_malformed,
        "actual_quarantined": quarantined,
        "unhandled_errors": unhandled_errors,
        "achieved_calls_per_sec": round(num_calls / wall, 2),
        "achieved_events_per_sec": round(metrics["events_ingested"] / wall, 2),
        "p50_ms": _pct(lat_sorted, 50),
        "p95_ms": _pct(lat_sorted, 95),
        "p99_ms": _pct(lat_sorted, 99),
        "cpu_percent": round(cpu_pct, 2),
        "memory_rss_mb": round(mem_after, 2),
        "memory_delta_mb": round(mem_after - mem_before, 2),
    }


async def main() -> None:
    s1 = await run_sustained_test(duration_sec=15.0, target_calls_per_sec=30.0, concurrency=16)
    d1 = await run_duplicate_and_error_load_test(num_calls=500, concurrency=16)
    print(json.dumps({"sustained_load": s1, "duplicate_error_load": d1}, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
