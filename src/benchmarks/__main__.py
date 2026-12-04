"""CLI entrypoint for SentinelVoice evaluation and load benchmarks.

Usage:
    python -m src.benchmarks --mode all --calls 500 --turns 6 --concurrency 8
    python -m src.benchmarks --mode eval --json
"""

import argparse
import asyncio
import json
import sys
from typing import Any

from src.benchmarks.runner import run_evaluation, run_load_benchmark


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m src.benchmarks",
        description="Run SentinelVoice synthetic evaluation and/or load benchmarks.",
    )
    parser.add_argument(
        "--mode",
        choices=["eval", "load", "all"],
        default="all",
        help="Which benchmark suite to run (default: all).",
    )
    parser.add_argument(
        "--split",
        choices=["dev", "held_out"],
        default="held_out",
        help="Evaluation dataset split (default: held_out).",
    )
    parser.add_argument("--calls", type=int, default=500, help="Number of synthetic calls for load benchmark.")
    parser.add_argument("--turns", type=int, default=6, help="Events per call for load benchmark.")
    parser.add_argument("--concurrency", type=int, default=8, help="Concurrent worker limit.")
    parser.add_argument("--min-f1", type=float, default=0.9, help="Minimum F1 threshold for non-zero exit.")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON output only.")
    return parser.parse_args(argv)


async def _run(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    output: dict[str, Any] = {}
    exit_code = 0

    if args.mode in {"eval", "all"}:
        eval_res = await run_evaluation(split=args.split)
        output["evaluation"] = eval_res
        if eval_res.get("f1", 0.0) < args.min_f1:
            exit_code = 1

    if args.mode in {"load", "all"}:
        load_res = await run_load_benchmark(
            num_calls=args.calls,
            turns_per_call=args.turns,
            concurrency=args.concurrency,
        )
        output["load_benchmark"] = load_res
        if load_res.get("results", {}).get("error_count", 1) > 0:
            exit_code = 1

    return output, exit_code


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        output, exit_code = asyncio.run(_run(args))
    except Exception as exc:
        err = {"error": f"{type(exc).__name__}: {exc}"}
        print(json.dumps(err, indent=2), file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(output, indent=2))
        return exit_code

    print("=== SentinelVoice Benchmark & Evaluation Report (Synthetic) ===")
    if "evaluation" in output:
        ev = output["evaluation"]
        cm = ev["confusion_matrix"]
        print(
            f"[Evaluation | split={ev['split']} | n={ev['dataset_size']}] "
            f"TP={cm['tp']} FP={cm['fp']} TN={cm['tn']} FN={cm['fn']} | "
            f"Precision={ev['precision']} Recall={ev['recall']} F1={ev['f1']}"
        )
        print(f"  Note: {ev['limitations']}")
    if "load_benchmark" in output:
        lb = output["load_benchmark"]
        r = lb["results"]
        w = lb["workload"]
        print(
            f"[Load Benchmark | {w['num_calls']} calls x {w['turns_per_call']} events = {w['total_events']} events | conc={w['concurrency']}]"
        )
        print(
            f"  Throughput: {r['events_per_sec']} events/sec ({r['calls_per_sec']} calls/sec) | "
            f"Wall: {r['wall_time_sec']}s | Errors: {r['error_count']}"
        )
        print(
            f"  Latency: p50={r['p50_call_latency_ms']}ms p95={r['p95_call_latency_ms']}ms p99={r['p99_call_latency_ms']}ms | "
            f"RSS: {r['memory_rss_mb']} MB"
        )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
