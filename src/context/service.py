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

    def _get_call_lock(self, call_id: str) -> threading.RLock:
        with self._global_lock:
            if call_id not in self._call_locks:
                self._call_locks[call_id] = threading.RLock()
            return self._call_locks[call_id]

    def add_events(self, events: list[ConversationEvent]) -> list[CallContext]:
        """Add validated events to their respective call contexts."""
        updated_call_ids: set[str] = set()
        for event in events:
            lock = self._get_call_lock(event.call_id)
            with lock:
                ctx = self._contexts.get(event.call_id)
                if ctx is None:
                    ctx = CallContext(
                        call_id=event.call_id,
                        customer_id=event.customer_id,
                        data_origin=event.data_origin,
                    )
                    self._contexts[event.call_id] = ctx

                if ctx.customer_id is None and event.customer_id is not None:
                    ctx.customer_id = event.customer_id

                # Detect out-of-order arrival relative to current max sequence
                if ctx.events and event.sequence_number < ctx.events[-1].sequence_number:
                    ctx.out_of_order_detected = True

                # Avoid duplicate event_id inside context
                if not any(e.event_id == event.event_id for e in ctx.events):
                    ctx.events.append(event)
                    self._recompute_context(ctx)
                updated_call_ids.add(event.call_id)

        return [self.get_context(cid) for cid in sorted(updated_call_ids) if self.get_context(cid) is not None]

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

    def get_context(self, call_id: str) -> CallContext | None:
        """Return a copy of the reconstructed context for call_id."""
        lock = self._get_call_lock(call_id)
        with lock:
            ctx = self._contexts.get(call_id)
            return ctx.model_copy(deep=True) if ctx is not None else None

    def list_contexts(self) -> list[CallContext]:
        """Return all call contexts sorted by updated_at descending."""
        with self._global_lock:
            call_ids = list(self._contexts.keys())
        contexts = [self.get_context(cid) for cid in call_ids]
        return sorted(
            [c for c in contexts if c is not None],
            key=lambda c: c.updated_at,
            reverse=True,
        )
