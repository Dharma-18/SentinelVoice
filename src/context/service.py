"""Per-call isolated conversation reconstruction service (FR-02, INV-01, INV-03, INV-08)."""

from datetime import datetime, timezone
import threading

from src.schemas import (
    CallContext,
    CallProcessingState,
    ConversationEvent,
    EventType,
    ToolResult,
)


def _event_sort_key(event: ConversationEvent) -> tuple[int, datetime, str]:
    """Deterministic ordering key: sequence_number, then UTC timestamp, then event_id."""
    return (event.sequence_number, event.timestamp, event.event_id)


class ConversationContextService:
    """Maintains isolated, deterministically ordered per-call contexts."""

    def __init__(self) -> None:
        self._global_lock = threading.RLock()
        self._call_locks: dict[str, threading.RLock] = {}
        self._contexts: dict[str, CallContext] = {}

    def _context_key(self, call_id: str, tenant_id: str | None = None) -> str:
        return f"{tenant_id or 'default'}::{call_id}"

    def _get_call_lock(self, context_key: str) -> threading.RLock:
        with self._global_lock:
            if context_key not in self._call_locks:
                self._call_locks[context_key] = threading.RLock()
            return self._call_locks[context_key]

    def add_events(self, events: list[ConversationEvent]) -> list[CallContext]:
        """Add validated events to their respective tenant- and call-isolated contexts."""
        updated_keys: set[str] = set()
        for event in events:
            key = self._context_key(event.call_id, event.tenant_id)
            lock = self._get_call_lock(key)
            with lock:
                ctx = self._contexts.get(key)
                if ctx is None:
                    ctx = CallContext(
                        call_id=event.call_id,
                        agent_id=event.agent_id,
                        agent_type=event.agent_type,
                        tenant_id=event.tenant_id,
                        customer_id=event.customer_id,
                        data_origin=event.data_origin,
                    )
                    self._contexts[key] = ctx

                if ctx.agent_id == "default-agent" and event.agent_id != "default-agent":
                    ctx.agent_id = event.agent_id
                if ctx.agent_type is None and event.agent_type is not None:
                    ctx.agent_type = event.agent_type
                if ctx.tenant_id is None and event.tenant_id is not None:
                    ctx.tenant_id = event.tenant_id
                if ctx.customer_id is None and event.customer_id is not None:
                    ctx.customer_id = event.customer_id

                # Detect out-of-order arrival relative to current max sequence
                if ctx.events and event.sequence_number < ctx.events[-1].sequence_number:
                    ctx.out_of_order_detected = True

                # Avoid duplicate event_id inside context
                if not any(e.event_id == event.event_id for e in ctx.events):
                    ctx.events.append(event)
                    self._recompute_context(ctx)
                updated_keys.add(key)

        result: list[CallContext] = []
        for key in sorted(updated_keys):
            lock = self._get_call_lock(key)
            with lock:
                ctx = self._contexts.get(key)
                if ctx is not None:
                    result.append(ctx.model_copy(deep=True))
        return result

    def _recompute_context(self, ctx: CallContext) -> None:
        """Sort events deterministically and rebuild authoritative state & gaps."""
        ctx.events.sort(key=_event_sort_key)

        authoritative_state: dict = {}
        tool_history: list[ToolResult] = []
        has_end = False

        for ev in ctx.events:
            if ev.tool_result is not None:
                tool_history.append(ev.tool_result)
                authoritative_state[f"tool:{ev.tool_result.tool_name}:status"] = ev.tool_result.status.value
                for k, v in ev.tool_result.payload.items():
                    authoritative_state[k] = v
            if ev.event_type == EventType.CALL_STATE and ev.metadata:
                for k, v in ev.metadata.items():
                    authoritative_state[k] = v
            if ev.event_type == EventType.CALL_END:
                has_end = True

        # Detect missing sequence numbers starting from 0 up to max seen
        seqs = {ev.sequence_number for ev in ctx.events}
        max_seq = max(seqs) if seqs else -1
        missing = [s for s in range(max_seq + 1) if s not in seqs]

        ctx.authoritative_state = authoritative_state
        ctx.tool_history = tool_history
        ctx.missing_sequences = missing
        if has_end:
            ctx.state = CallProcessingState.PARTIAL if missing else CallProcessingState.COMPLETED
        else:
            ctx.state = CallProcessingState.PARTIAL if missing else CallProcessingState.ACTIVE
        ctx.updated_at = datetime.now(timezone.utc)

    def get_context(self, call_id: str, tenant_id: str | None = None) -> CallContext | None:
        """Return a copy of the reconstructed context for (tenant_id, call_id)."""
        if tenant_id is not None:
            key = self._context_key(call_id, tenant_id)
            lock = self._get_call_lock(key)
            with lock:
                ctx = self._contexts.get(key)
                return ctx.model_copy(deep=True) if ctx is not None else None

        # Default-tenant lookup first for backward compatibility
        default_key = self._context_key(call_id, None)
        lock = self._get_call_lock(default_key)
        with lock:
            ctx = self._contexts.get(default_key)
            if ctx is not None:
                return ctx.model_copy(deep=True)

        # Fallback: only return if call_id exists in exactly one tenant (never mix across tenants)
        with self._global_lock:
            matches = [k for k, v in self._contexts.items() if v.call_id == call_id]
        if len(matches) == 1:
            lock = self._get_call_lock(matches[0])
            with lock:
                ctx = self._contexts.get(matches[0])
                return ctx.model_copy(deep=True) if ctx is not None else None
        return None

    def list_contexts(self, tenant_id: str | None = None) -> list[CallContext]:
        """Return call contexts (optionally filtered by tenant_id) sorted by updated_at descending."""
        with self._global_lock:
            keys = list(self._contexts.keys())
        contexts: list[CallContext] = []
        for k in keys:
            lock = self._get_call_lock(k)
            with lock:
                ctx = self._contexts.get(k)
                if ctx is not None and (tenant_id is None or ctx.tenant_id == tenant_id):
                    contexts.append(ctx.model_copy(deep=True))
        return sorted(contexts, key=lambda c: c.updated_at, reverse=True)
