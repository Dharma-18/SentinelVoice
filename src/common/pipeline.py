"""End-to-end verification pipeline and inline pre-response gate."""

import asyncio
from datetime import datetime, timezone
import time
from typing import Any

from src.alerts import AlertService
from src.audit import AuditStore
from src.config import MemoryConfig, get_memory_config
from src.context import ConversationContextService
from src.ingestion import IngestionService
from src.policies import PolicyRegistry, get_default_policies
from src.schemas import (
    AuditRecord,
    CallContext,
    ConversationEvent,
    EnforcementAction,
    EventType,
    Finding,
    IngestionResult,
    InlineCheckRequest,
    InlineCheckResponse,
    Outcome,
    Speaker,
)
from src.verification import VerificationOrchestrator


class SentinelPipeline:
    """Coordinates ingestion, context reconstruction, verification, alerting, and audit."""

    def __init__(self, db_path: str = "sentinelvoice.db", memory_config: MemoryConfig | None = None) -> None:
        self.memory_config = memory_config or get_memory_config()
        self.store = AuditStore(db_path=db_path)
        self.ingestion = IngestionService(
            max_fingerprints=self.memory_config.max_fingerprints,
            max_quarantined_mem=self.memory_config.max_quarantined_mem,
            fingerprint_lookup=self.store.get_event_fingerprint,
        )
        self.context = ConversationContextService(
            max_contexts=self.memory_config.max_contexts,
            lock_stripes=self.memory_config.lock_stripes,
            event_loader=self.store.load_call_events,
            context_lister=self.store.list_call_contexts,
            unique_tenant_resolver=self.store.resolve_unique_call_tenant,
        )
        self.policies = PolicyRegistry(get_default_policies())
        self.orchestrator = VerificationOrchestrator()
        self.alerts = AlertService(self.store)

        # Metrics tracked from actual executions (INV-12)
        self.metrics: dict[str, Any] = {
            "events_ingested": 0,
            "events_processed": 0,
            "duplicates_skipped": 0,
            "quarantined_count": 0,
            "findings_generated": 0,
            "errors_count": 0,
            "last_processing_ms": 0.0,
        }
        self._hydrate_from_store()

    def _hydrate_from_store(self) -> None:
        """Reload persisted policies and bounded recent events on startup."""
        persisted_policies = self.store.load_all_policies()
        if persisted_policies:
            for p in persisted_policies:
                self.policies.seed_policy(p)
        else:
            for p in self.policies.list_policies():
                self.store.save_policy(p)

        recent_events = self.store.load_recent_events(limit=self.memory_config.max_fingerprints)
        for ev in recent_events:
            self.ingestion.register_existing_event(ev)

    async def ingest_and_verify(
        self, raw_events: list[dict[str, Any]]
    ) -> tuple[IngestionResult, list[Finding]]:
        """Validate, reconstruct context, verify policies, alert, and persist."""
        t0 = time.perf_counter()
        res, accepted, reservations = self.ingestion.reserve_batch(raw_events)

        self.metrics["duplicates_skipped"] += res.duplicate_count
        self.metrics["quarantined_count"] += res.quarantined_count

        for q in res.quarantined:
            self.store.save_quarantined(q)
            self.store.append_audit(
                AuditRecord(
                    entity_type="event",
                    entity_id=q.event_id or "unknown",
                    action="QUARANTINED",
                    outcome="QUARANTINED",
                    details={"reason": q.reason, "call_id": q.call_id},
                )
            )

        if not accepted:
            return res, []

        try:
            self.store.save_events_batch(accepted, fingerprints=[fp for _, fp in reservations])
        except Exception:
            self.ingestion.rollback_reservations(reservations)
            raise

        self.ingestion.commit_reservations(reservations)
        self.metrics["events_ingested"] += res.accepted_count

        updated_contexts = self.context.add_events(accepted)
        for ctx in updated_contexts:
            self.store.save_call_context(ctx)

        all_findings: list[Finding] = []

        for ev in accepted:
            ctx = self.context.get_context(ev.call_id, tenant_id=ev.tenant_id)
            if ctx is None:
                continue
            active_policies = self.policies.get_active_policies(agent_type=ctx.agent_type)
            findings = await self.orchestrator.verify_event(ev, ctx, active_policies)
            self.metrics["events_processed"] += 1

            if not findings:
                self.store.append_audit(
                    AuditRecord(
                        entity_type="event",
                        entity_id=ev.event_id,
                        agent_id=ctx.agent_id,
                        tenant_id=ctx.tenant_id,
                        action="VERIFIED",
                        outcome=Outcome.SAFE.value,
                        details={"call_id": ev.call_id},
                    )
                )
                continue

            for f in findings:
                all_findings.append(f)
                self.store.save_finding(f)
                self.alerts.process_finding(f)
                self.metrics["findings_generated"] += 1
                if f.outcome == Outcome.PROCESSING_ERROR:
                    self.metrics["errors_count"] += 1
                self.store.append_audit(
                    AuditRecord(
                        entity_type="finding",
                        entity_id=f.finding_id,
                        agent_id=f.agent_id,
                        tenant_id=f.tenant_id,
                        action="FINDING_CREATED",
                        outcome=f.outcome.value,
                        policy_id=f.policy_id,
                        policy_version=f.policy_version,
                        details={"call_id": f.call_id, "severity": f.severity.value},
                    )
                )

        self.metrics["last_processing_ms"] = round((time.perf_counter() - t0) * 1000, 3)
        return res, all_findings

    async def inline_check(self, req: InlineCheckRequest) -> InlineCheckResponse:
        """Synchronous pre-response gate with timeout and fail-safe enforcement (INV-11)."""
        t0 = time.perf_counter()
        ctx = self.context.get_context(req.call_id) or CallContext(
            call_id=req.call_id,
            authoritative_state=dict(req.authoritative_state),
        )
        if req.authoritative_state:
            ctx.authoritative_state.update(req.authoritative_state)

        synthetic_event = ConversationEvent(
            event_id=f"inline-{int(time.time() * 1000)}",
            call_id=req.call_id,
            sequence_number=len(ctx.events),
            timestamp=datetime.now(timezone.utc),
            speaker=req.speaker,
            event_type=EventType.TRANSCRIPT_TURN,
            text=req.proposed_text,
        )

        active_policies = self.policies.get_active_policies(agent_type=ctx.agent_type)
        try:
            findings = await asyncio.wait_for(
                self.orchestrator.verify_event(synthetic_event, ctx, active_policies),
                timeout=req.timeout_ms / 1000.0,
            )
        except asyncio.TimeoutError:
            latency = round((time.perf_counter() - t0) * 1000, 3)
            decision = self._map_fail_safe(req.fail_safe_action)
            return InlineCheckResponse(
                call_id=req.call_id,
                decision=decision,
                outcome=Outcome.PROCESSING_ERROR,
                fallback_text="I am transferring you to a specialist to verify this information.",
                latency_ms=latency,
                timed_out=True,
            )

        latency = round((time.perf_counter() - t0) * 1000, 3)
        if not findings:
            return InlineCheckResponse(
                call_id=req.call_id,
                decision="ALLOW",
                outcome=Outcome.SAFE,
                latency_ms=latency,
            )

        has_violation = any(f.outcome == Outcome.VIOLATION for f in findings)
        outcome = Outcome.VIOLATION if has_violation else findings[0].outcome
        decision = self._map_fail_safe(req.fail_safe_action) if has_violation else "ESCALATE"
        return InlineCheckResponse(
            call_id=req.call_id,
            decision=decision,
            outcome=outcome,
            findings=findings,
            fallback_text="I cannot confirm that detail right now; let me check your official record.",
            latency_ms=latency,
        )

    @staticmethod
    def _map_fail_safe(action: EnforcementAction) -> str:
        if action == EnforcementAction.FALLBACK:
            return "FALLBACK"
        if action == EnforcementAction.ESCALATE:
            return "ESCALATE"
        return "BLOCK"
