"""Evaluation and load benchmark tests (Milestone 8)."""

import pytest

from src.benchmarks import run_evaluation, run_load_benchmark


@pytest.mark.asyncio
async def test_held_out_evaluation_precision_and_recall() -> None:
    report = await run_evaluation(split="held_out")
    assert report["dataset_size"] == 12
    assert report["confusion_matrix"]["fn"] == 0
    assert report["confusion_matrix"]["fp"] == 0
    assert report["precision"] == 1.0
    assert report["recall"] == 1.0
    assert report["f1"] == 1.0


@pytest.mark.asyncio
async def test_load_benchmark_runs_and_reports_percentiles() -> None:
    bench = await run_load_benchmark(num_calls=100, turns_per_call=6, concurrency=8)
    assert bench["workload"]["total_events"] == 600
    assert bench["results"]["error_count"] == 0
    assert bench["results"]["events_per_sec"] > 0
    assert bench["results"]["p50_call_latency_ms"] >= 0
    assert bench["results"]["p95_call_latency_ms"] >= bench["results"]["p50_call_latency_ms"]
    assert bench["results"]["p99_call_latency_ms"] >= bench["results"]["p95_call_latency_ms"]


def test_cli_json_and_exit_codes(capsys) -> None:
    import json
    from src.benchmarks.__main__ import main

    rc_ok = main(["--mode", "eval", "--json"])
    assert rc_ok == 0
    captured = json.loads(capsys.readouterr().out)
    assert "evaluation" in captured
    assert captured["evaluation"]["f1"] >= 0.9

    rc_fail = main(["--mode", "eval", "--min-f1", "1.1", "--json"])
    assert rc_fail == 1
    capsys.readouterr()
