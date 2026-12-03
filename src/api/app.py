"""FastAPI application and REST API routes for SentinelVoice."""

from collections import Counter
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from src.benchmarks import run_evaluation, run_load_benchmark
from src.common import SentinelPipeline
from src.common.demo_data import get_simulated_demo_events
from src.schemas import (
    AuditRecord,
    FindingReviewRequest,
    IngestionBatchRequest,
    InlineCheckRequest,
    Outcome,
    PolicyCreateRequest,
    PolicyUpdateRequest,
)


def create_app(db_path: str | None = None) -> FastAPI:
    """Create and configure the SentinelVoice FastAPI app."""
    resolved_db = db_path or os.environ.get("SENTINEL_DB_PATH", "sentinelvoice.db")
    pipeline = SentinelPipeline(db_path=resolved_db)

    app = FastAPI(
        title="SentinelVoice",
        description="AI Voice Agent Safety & Invariant Verification Platform",
        version="0.1.0",
    )
    app.state.pipeline = pipeline

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    async def get_health() -> dict[str, Any]:
        calls = pipeline.context.list_contexts()
        findings = pipeline.store.list_findings(limit=5000)
        return {
            "status": "healthy",
            "total_calls": len(calls),
            "total_findings": len(findings),
            "metrics": pipeline.metrics,
            "semantic_provider": type(pipeline.orchestrator.semantic).__name__,
        }

    @app.post("/api/events/ingest")
    async def ingest_events(req: IngestionBatchRequest) -> dict[str, Any]:
        res, findings = await pipeline.ingest_and_verify(req.events)
        return {
            "ingestion": res.model_dump(mode="json"),
            "findings_count": len(findings),
            "findings": [f.model_dump(mode="json") for f in findings],
        }

    @app.post("/api/inline/check")
    async def inline_check(req: InlineCheckRequest) -> dict[str, Any]:
        resp = await pipeline.inline_check(req)
        return resp.model_dump(mode="json")

    @app.post("/api/demo/load")
    async def load_demo_data() -> dict[str, Any]:
        events = get_simulated_demo_events()
        res, findings = await pipeline.ingest_and_verify(events)
        return {
            "label": "SIMULATED_SAMPLE_DATA",
            "ingestion": res.model_dump(mode="json"),
            "findings_count": len(findings),
        }

    @app.get("/api/calls")
    async def list_calls(search: str | None = Query(default=None)) -> dict[str, Any]:
        calls = pipeline.context.list_contexts()
        if search:
            q = search.lower()
            calls = [
                c
                for c in calls
                if q in c.call_id.lower() or (c.customer_id and q in c.customer_id.lower())
            ]
        return {"calls": [c.model_dump(mode="json") for c in calls]}

    @app.get("/api/calls/{call_id}")
    async def get_call_detail(call_id: str) -> dict[str, Any]:
        ctx = pipeline.context.get_context(call_id)
        if ctx is None:
            raise HTTPException(status_code=404, detail=f"Call '{call_id}' not found.")
        findings = pipeline.store.list_findings(call_id=call_id)
        return {
            "call": ctx.model_dump(mode="json"),
            "findings": [f.model_dump(mode="json") for f in findings],
        }

    @app.get("/api/findings")
    async def list_findings(
        severity: str | None = Query(default=None),
        outcome: str | None = Query(default=None),
        category: str | None = Query(default=None),
        call_id: str | None = Query(default=None),
    ) -> dict[str, Any]:
        findings = pipeline.store.list_findings(
            call_id=call_id, severity=severity, outcome=outcome, category=category
        )
        return {"findings": [f.model_dump(mode="json") for f in findings]}

    @app.get("/api/findings/{finding_id}")
    async def get_finding_detail(finding_id: str) -> dict[str, Any]:
        finding = pipeline.store.get_finding(finding_id)
        if finding is None:
            raise HTTPException(status_code=404, detail=f"Finding '{finding_id}' not found.")
        audit = pipeline.store.list_audit_logs(entity_id=finding_id)
        return {
            "finding": finding.model_dump(mode="json"),
            "audit_trail": [a.model_dump(mode="json") for a in audit],
        }

    @app.post("/api/findings/{finding_id}/review")
    async def review_finding(finding_id: str, req: FindingReviewRequest) -> dict[str, Any]:
        updated = pipeline.store.update_finding_review(
            finding_id=finding_id,
            review_status=req.review_status,
            reviewed_by=req.reviewed_by,
            review_notes=req.review_notes,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail=f"Finding '{finding_id}' not found.")
        return {"finding": updated.model_dump(mode="json")}

    @app.get("/api/policies")
    async def list_policies(include_history: bool = Query(default=False)) -> dict[str, Any]:
        pols = pipeline.policies.list_policies(include_history=include_history)
        return {"policies": [p.model_dump(mode="json") for p in pols]}

    @app.post("/api/policies")
    async def create_policy(req: PolicyCreateRequest) -> dict[str, Any]:
        try:
            pol = pipeline.policies.register_policy(req)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        pipeline.store.save_policy(pol)
        pipeline.store.append_audit(
            AuditRecord(
                entity_type="policy",
                entity_id=pol.policy_id,
                action="POLICY_CREATED",
                policy_id=pol.policy_id,
                policy_version=pol.version,
            )
        )
        return {"policy": pol.model_dump(mode="json")}

    @app.put("/api/policies/{policy_id}")
    async def update_policy(policy_id: str, req: PolicyUpdateRequest) -> dict[str, Any]:
        try:
            pol = pipeline.policies.update_policy(policy_id, req)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        pipeline.store.save_policy(pol)
        pipeline.store.append_audit(
            AuditRecord(
                entity_type="policy",
                entity_id=pol.policy_id,
                action="POLICY_VERSION_CREATED",
                policy_id=pol.policy_id,
                policy_version=pol.version,
            )
        )
        return {"policy": pol.model_dump(mode="json")}

    @app.get("/api/alerts")
    async def list_alerts() -> dict[str, Any]:
        alerts = pipeline.store.list_alerts()
        return {"alerts": [a.model_dump(mode="json") for a in alerts]}

    @app.post("/api/alerts/{alert_id}/acknowledge")
    async def acknowledge_alert(alert_id: str) -> dict[str, Any]:
        alert = pipeline.alerts.acknowledge_alert(alert_id)
        if alert is None:
            raise HTTPException(status_code=404, detail=f"Alert '{alert_id}' not found.")
        return {"alert": alert.model_dump(mode="json")}

    @app.get("/api/audit")
    async def list_audit(entity_id: str | None = Query(default=None)) -> dict[str, Any]:
        records = pipeline.store.list_audit_logs(entity_id=entity_id)
        return {"audit_logs": [r.model_dump(mode="json") for r in records]}

    @app.get("/api/quarantine")
    async def list_quarantine() -> dict[str, Any]:
        items = pipeline.store.list_quarantined()
        return {"quarantined": [q.model_dump(mode="json") for q in items]}

    @app.get("/api/analytics/summary")
    async def analytics_summary() -> dict[str, Any]:
        calls = pipeline.context.list_contexts()
        findings = pipeline.store.list_findings(limit=5000)
        by_severity = Counter(f.severity.value for f in findings)
        by_outcome = Counter(f.outcome.value for f in findings)
        by_category = Counter(f.category for f in findings)
        by_policy = Counter(f.policy_id for f in findings)
        open_reviews = sum(
            1
            for f in findings
            if f.review_status.value == "OPEN"
            and f.outcome in {Outcome.VIOLATION, Outcome.UNCERTAIN, Outcome.NEEDS_REVIEW, Outcome.PROCESSING_ERROR}
        )
        simulated_calls = sum(1 for c in calls if c.data_origin.value != "ingested")
        return {
            "total_calls": len(calls),
            "simulated_calls": simulated_calls,
            "total_findings": len(findings),
            "open_reviews": open_reviews,
            "by_severity": dict(by_severity),
            "by_outcome": dict(by_outcome),
            "by_category": dict(by_category),
            "by_policy": dict(by_policy),
        }

    @app.get("/api/benchmarks")
    async def list_benchmarks() -> dict[str, Any]:
        return {"runs": pipeline.store.list_benchmark_runs()}

    @app.post("/api/benchmarks/run")
    async def trigger_benchmark(
        num_calls: int = Query(default=200, ge=10, le=5000),
        turns_per_call: int = Query(default=6, ge=2, le=20),
        concurrency: int = Query(default=8, ge=1, le=64),
    ) -> dict[str, Any]:
        result = await run_load_benchmark(
            num_calls=num_calls,
            turns_per_call=turns_per_call,
            concurrency=concurrency,
        )
        pipeline.store.save_benchmark_run(result["run_id"], result)
        return result

    @app.post("/api/evaluation/run")
    async def trigger_evaluation(split: str = Query(default="held_out")) -> dict[str, Any]:
        return await run_evaluation(split=split)

    # Serve built React frontend if present
    dist_dir = Path("frontend/dist")
    if dist_dir.exists():
        app.mount("/", StaticFiles(directory=str(dist_dir), html=True), name="frontend")

    return app


app = create_app()
