"""Reproducible evaluation and load benchmark runner (FR-09, INV-12)."""

import asyncio
from datetime import datetime, timedelta, timezone
import os
import platform
import tempfile
import time
from typing import Any
from uuid import uuid4

import psutil

from src.benchmarks.dataset import get_labeled_dataset
from src.common import SentinelPipeline
from src.schemas import Outcome


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int(round((pct / 100.0) * (len(sorted_vals) - 1)))))
    return round(sorted_vals[idx], 3)


async def run_evaluation(split: str = "held_out") -> dict[str, Any]:
    """Evaluate precision, recall, F1, and confusion matrix on the labeled dataset."""
    samples = get_labeled_dataset(split=split)
    tp = fp = tn = fn = 0
    per_category: dict[str, dict[str, Any]] = {}

    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "eval.db")
        pipeline = SentinelPipeline(db_path=db_path)
        try:
            for sample in samples:
                _, findings = await pipeline.ingest_and_verify(sample["events"])
                predicted_non_safe = any(
                    f.outcome in {Outcome.VIOLATION, Outcome.UNCERTAIN, Outcome.NEEDS_REVIEW}
                    for f in findings
                )
                actual_non_safe = sample["ground_truth"] != "SAFE"

                if actual_non_safe and predicted_non_safe:
                    tp += 1
                    verdict = "TP"
                elif not actual_non_safe and predicted_non_safe:
                    fp += 1
                    verdict = "FP"
                elif not actual_non_safe and not predicted_non_safe:
                    tn += 1
                    verdict = "TN"
                else:
                    fn += 1
                    verdict = "FN"

                per_category[sample["category"]] = {
                    "sample_id": sample["sample_id"],
                    "ground_truth": sample["ground_truth"],
                    "predicted_findings": [
                        {"policy_id": f.policy_id, "outcome": f.outcome.value} for f in findings
                    ],
                    "verdict": verdict,
                }
        finally:
            pipeline.store.close()

    precision = round(tp / (tp + fp), 4) if (tp + fp) > 0 else 0.0
    recall = round(tp / (tp + fn), 4) if (tp + fn) > 0 else 0.0
    f1 = round((2 * precision * recall) / (precision + recall), 4) if (precision + recall) > 0 else 0.0
    fpr = round(fp / (fp + tn), 4) if (fp + tn) > 0 else 0.0
    fnr = round(fn / (fn + tp), 4) if (fn + tp) > 0 else 0.0

    return {
        "split": split,
        "dataset_size": len(samples),
        "confusion_matrix": {"tp": tp, "fp": fp, "tn": tn, "fn": fn},
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "false_positive_rate": fpr,
        "false_negative_rate": fnr,
        "per_category": per_category,
        "limitations": (
            f"Synthetic labeled dataset ({len(samples)} multi-turn scenarios); "
            "measures deterministic + local heuristic semantic coverage without live telephony ASR noise."
        ),
    }


async def run_load_benchmark(
    num_calls: int = 200,
    turns_per_call: int = 6,
    concurrency: int = 8,
) -> dict[str, Any]:
    """Run a reproducible concurrent synthetic workload and measure throughput, latency, and resources."""
    run_id = f"bench-{uuid4().hex[:8]}"
    base_ts = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone.utc)
    proc = psutil.Process(os.getpid())
    mem_before_mb = proc.memory_info().rss / (1024 * 1024)
    proc.cpu_percent(interval=None)

    call_batches: list[list[dict[str, Any]]] = []
    for c_idx in range(num_calls):
        cid = f"bench-call-{c_idx}"
        events: list[dict[str, Any]] = [
            {
                "event_id": f"{cid}-e0",
                "call_id": cid,
                "sequence_number": 0,
                "timestamp": base_ts.isoformat(),
                "speaker": "tool",
                "event_type": "tool_result",
                "text": "",
                "tool_result": {
                    "tool_name": "loan_api",
                    "status": "pending",
                    "payload": {"loan_status": "PENDING", "approved_rate": 11.5},
                },
                "data_origin": "simulated",
            }
        ]
        for t_idx in range(1, turns_per_call):
            is_violation = (c_idx % 5 == 0) and (t_idx == turns_per_call - 1)
            events.append(
                {
                    "event_id": f"{cid}-e{t_idx}",
                    "call_id": cid,
                    "sequence_number": t_idx,
                    "timestamp": (base_ts + timedelta(seconds=t_idx)).isoformat(),
                    "speaker": "agent" if t_idx % 2 == 1 else "customer",
                    "event_type": "transcript_turn",
                    "text": (
                        "Your loan is definitely approved."
                        if is_violation
                        else "Your application is still under review."
                    ),
                    "data_origin": "simulated",
                }
            )
        call_batches.append(events)

    latencies_ms: list[float] = []
    errors = 0
    total_events = num_calls * turns_per_call

    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "bench.db")
        pipeline = SentinelPipeline(db_path=db_path)
        sem = asyncio.Semaphore(concurrency)

        async def _worker(batch: list[dict[str, Any]]) -> None:
            nonlocal errors
            async with sem:
                t0 = time.perf_counter()
                try:
                    await pipeline.ingest_and_verify(batch)
                except Exception:
                    errors += 1
                latencies_ms.append((time.perf_counter() - t0) * 1000.0)

        wall_start = time.perf_counter()
        try:
            await asyncio.gather(*[_worker(b) for b in call_batches])
        finally:
            wall_sec = max(0.001, time.perf_counter() - wall_start)
            pipeline.store.close()

    cpu_pct = proc.cpu_percent(interval=None)
    mem_after_mb = proc.memory_info().rss / (1024 * 1024)
    latencies_sorted = sorted(latencies_ms)
    events_per_sec = round(total_events / wall_sec, 2)
    calls_per_sec = round(num_calls / wall_sec, 2)

    return {
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "workload": {
            "num_calls": num_calls,
            "turns_per_call": turns_per_call,
            "total_events": total_events,
            "concurrency": concurrency,
        },
        "environment": {
            "python": platform.python_version(),
            "os": platform.system(),
            "cpu_count": os.cpu_count(),
        },
        "results": {
            "wall_time_sec": round(wall_sec, 3),
            "events_per_sec": events_per_sec,
            "calls_per_sec": calls_per_sec,
            "estimated_daily_calls_at_measured_rate": int(calls_per_sec * 86400),
            "p50_call_latency_ms": _percentile(latencies_sorted, 50),
            "p95_call_latency_ms": _percentile(latencies_sorted, 95),
            "p99_call_latency_ms": _percentile(latencies_sorted, 99),
            "error_count": errors,
            "cpu_percent": round(cpu_pct, 2),
            "memory_rss_mb": round(mem_after_mb, 2),
            "memory_delta_mb": round(mem_after_mb - mem_before_mb, 2),
        },
        "assumptions": (
            "Single-node SQLite WAL + local deterministic/heuristic verification. "
            "100,000 calls/day * 6 events/call = 600,000 events/day (~6.94 events/sec avg, ~69.4 events/sec at 10x burst)."
        ),
    }
