"""FastAPI application and REST API routes for SentinelVoice."""

from collections import Counter
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles

from src.benchmarks import run_evaluation, run_load_benchmark
from src.common import SentinelPipeline
from src.common.demo_data import get_simulated_demo_events
from src.ingestion.adapters import GenericVoiceProviderAdapter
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
        return {
            "status": "healthy",
            "total_calls": pipeline.store.count_calls(),
            "total_findings": pipeline.store.count_findings(),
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

    @app.post("/api/events/ingest/provider")
    async def ingest_provider_events(req: IngestionBatchRequest) -> dict[str, Any]:
        adapter = GenericVoiceProviderAdapter()
        translated, rejected = adapter.translate_batch(req.events)
        if not translated and rejected:
            raise HTTPException(
                status_code=422,
                detail={"message": "All provider events failed validation.", "rejected": rejected},
            )
        canonical_dicts = [ev.model_dump(mode="json") for ev in translated]
        res, findings = await pipeline.ingest_and_verify(canonical_dicts) if canonical_dicts else (None, [])
        return {
            "translated_count": len(translated),
            "rejected_count": len(rejected),
            "rejected": rejected,
            "ingestion": res.model_dump(mode="json") if res else None,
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
    async def list_calls(
        search: str | None = Query(default=None),
        tenant_id: str | None = Query(default=None),
    ) -> dict[str, Any]:
        calls = pipeline.store.list_call_contexts(tenant_id=tenant_id, search=search)
        return {"calls": [c.model_dump(mode="json") for c in calls]}

    @app.get("/api/calls/{call_id}")
    async def get_call_detail(
        call_id: str,
        tenant_id: str | None = Query(default=None),
    ) -> dict[str, Any]:
        ctx = pipeline.context.get_context(call_id, tenant_id=tenant_id)
        if ctx is None:
            raise HTTPException(status_code=404, detail=f"Call '{call_id}' not found.")
        findings = pipeline.store.list_findings(call_id=call_id, tenant_id=ctx.tenant_id)
        return {
            "call": ctx.model_dump(mode="json"),
            "findings": [f.model_dump(mode="json") for f in findings],
        }

    @app.get("/api/agents")
    async def list_agents(tenant_id: str | None = Query(default=None)) -> dict[str, Any]:
        summaries = pipeline.store.get_agent_summaries(tenant_id=tenant_id)
        out: list[dict[str, Any]] = []
        for entry in summaries:
            atype = None if entry["agent_type"] == "unspecified" else entry["agent_type"]
            applicable = [p.policy_id for p in pipeline.policies.get_active_policies(agent_type=atype)]
            out.append({**entry, "applicable_policies": applicable})
        return {"agents": out}

    @app.get("/api/findings")
    async def list_findings(
        severity: str | None = Query(default=None),
        outcome: str | None = Query(default=None),
        category: str | None = Query(default=None),
        call_id: str | None = Query(default=None),
        tenant_id: str | None = Query(default=None),
    ) -> dict[str, Any]:
        findings = pipeline.store.list_findings(
            call_id=call_id,
            severity=severity,
            outcome=outcome,
            category=category,
            tenant_id=tenant_id,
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
    async def list_alerts(tenant_id: str | None = Query(default=None)) -> dict[str, Any]:
        alerts = pipeline.store.list_alerts(tenant_id=tenant_id)
        return {"alerts": [a.model_dump(mode="json") for a in alerts]}

    @app.post("/api/alerts/{alert_id}/acknowledge")
    async def acknowledge_alert(alert_id: str) -> dict[str, Any]:
        alert = pipeline.alerts.acknowledge_alert(alert_id)
        if alert is None:
            raise HTTPException(status_code=404, detail=f"Alert '{alert_id}' not found.")
        return {"alert": alert.model_dump(mode="json")}

    @app.get("/api/audit")
    async def list_audit(
        entity_id: str | None = Query(default=None),
        tenant_id: str | None = Query(default=None),
    ) -> dict[str, Any]:
        records = pipeline.store.list_audit_logs(entity_id=entity_id, tenant_id=tenant_id)
        return {"audit_logs": [r.model_dump(mode="json") for r in records]}

    @app.get("/api/quarantine")
    async def list_quarantine() -> dict[str, Any]:
        items = pipeline.store.list_quarantined()
        return {"quarantined": [q.model_dump(mode="json") for q in items]}

    @app.get("/api/analytics/summary")
    async def analytics_summary(tenant_id: str | None = Query(default=None)) -> dict[str, Any]:
        return pipeline.store.get_analytics_summary(tenant_id=tenant_id)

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

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> Response:
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
            '<rect width="32" height="32" rx="7" fill="#0f172a"/>'
            '<path d="M16 5l9 4v7c0 5.5-3.8 10.3-9 11.5C10.8 26.3 7 21.5 7 16V9l9-4z" fill="#1d4ed8"/>'
            '<path d="M12.5 16.5l2.5 2.5 5-5.5" stroke="#fff" stroke-width="2.2" fill="none" stroke-linecap="round" stroke-linejoin="round"/>'
            "</svg>"
        )
        return Response(content=svg, media_type="image/svg+xml")

    # Serve built React frontend if present
    dist_dir = Path("frontend/dist")
    if dist_dir.exists():
        app.mount("/", StaticFiles(directory=str(dist_dir), html=True), name="frontend")

    return app


app = create_app()
