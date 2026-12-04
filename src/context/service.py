"""Per-call isolated conversation reconstruction service with bounded LRU cache and striped locks."""

from collections import OrderedDict
from datetime import datetime, timezone
import threading
from typing import Callable
import zlib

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
    """Maintains isolated, deterministically ordered per-call contexts with bounded RAM."""

    def __init__(
        self,
        max_contexts: int = 2000,
        lock_stripes: int = 1024,
        event_loader: Callable[[str, str | None], list[ConversationEvent]] | None = None,
        context_lister: Callable[[str | None], list[CallContext]] | None = None,
        unique_tenant_resolver: Callable[[str], tuple[bool, str | None]] | None = None,
    ) -> None:
        if max_contexts < 1:
            raise ValueError(f"max_contexts must be >= 1, got {max_contexts}")
        if lock_stripes < 1:
            raise ValueError(f"lock_stripes must be >= 1, got {lock_stripes}")
        self._max_contexts = max_contexts
        self._stripes: list[threading.RLock] = [threading.RLock() for _ in range(lock_stripes)]
        self._cache_lock = threading.RLock()
        self._contexts: OrderedDict[str, CallContext] = OrderedDict()
        self._event_loader = event_loader
        self._context_lister = context_lister
        self._unique_tenant_resolver = unique_tenant_resolver

    @staticmethod
    def _context_key(call_id: str, tenant_id: str | None = None) -> str:
        return f"{tenant_id or 'default'}::{call_id}"

    def _stripe_for(self, context_key: str) -> threading.RLock:
        idx = zlib.crc32(context_key.encode("utf-8")) % len(self._stripes)
        return self._stripes[idx]

    def _evict_if_needed_locked(self) -> None:
        """Evict oldest COMPLETED context first, else oldest LRU entry. Caller must hold _cache_lock."""
        while len(self._contexts) > self._max_contexts:
            completed_key: str | None = None
            for k, ctx in self._contexts.items():
                if ctx.state == CallProcessingState.COMPLETED:
                    completed_key = k
                    break
            if completed_key is not None:
                del self._contexts[completed_key]
            else:
                self._contexts.popitem(last=False)

    def _hydrate_from_loader_locked_stripe(
        self, key: str, call_id: str, tenant_id: str | None
    ) -> CallContext | None:
        """Hydrate a context from durable storage if evicted from hot cache. Caller holds stripe lock."""
        if self._event_loader is None:
            return None
        persisted = self._event_loader(call_id, tenant_id)
        if not persisted:
            return None
        first = persisted[0]
        ctx = CallContext(
            call_id=first.call_id,
            agent_id=first.agent_id,
            agent_type=first.agent_type,
            tenant_id=first.tenant_id,
            customer_id=first.customer_id,
            data_origin=first.data_origin,
        )
        for ev in persisted:
            if ctx.agent_id == "default-agent" and ev.agent_id != "default-agent":
                ctx.agent_id = ev.agent_id
            if ctx.agent_type is None and ev.agent_type is not None:
                ctx.agent_type = ev.agent_type
            if ctx.customer_id is None and ev.customer_id is not None:
                ctx.customer_id = ev.customer_id
            ctx.events.append(ev)
        self._recompute_context(ctx)
        actual_key = self._context_key(ctx.call_id, ctx.tenant_id)
        with self._cache_lock:
            self._contexts[actual_key] = ctx
            self._contexts.move_to_end(actual_key)
            self._evict_if_needed_locked()
        return ctx

    def add_events(self, events: list[ConversationEvent]) -> list[CallContext]:
        """Add validated events to their respective tenant- and call-isolated contexts."""
        updated_keys: list[tuple[str, str, str | None]] = []
        seen_keys: set[str] = set()

        for event in events:
            key = self._context_key(event.call_id, event.tenant_id)
            stripe = self._stripe_for(key)
            # Lock order: ALWAYS stripe -> _cache_lock (never inverted)
            with stripe:
                with self._cache_lock:
                    ctx = self._contexts.get(key)
                    if ctx is not None:
                        self._contexts.move_to_end(key)

                if ctx is None:
                    ctx = self._hydrate_from_loader_locked_stripe(key, event.call_id, event.tenant_id)

                if ctx is None:
                    ctx = CallContext(
                        call_id=event.call_id,
                        agent_id=event.agent_id,
                        agent_type=event.agent_type,
                        tenant_id=event.tenant_id,
                        customer_id=event.customer_id,
                        data_origin=event.data_origin,
                    )
                    with self._cache_lock:
                        self._contexts[key] = ctx
                        self._evict_if_needed_locked()

                if ctx.agent_id == "default-agent" and event.agent_id != "default-agent":
                    ctx.agent_id = event.agent_id
                if ctx.agent_type is None and event.agent_type is not None:
                    ctx.agent_type = event.agent_type
                if ctx.tenant_id is None and event.tenant_id is not None:
                    ctx.tenant_id = event.tenant_id
                if ctx.customer_id is None and event.customer_id is not None:
                    ctx.customer_id = event.customer_id

                if ctx.events and event.sequence_number < ctx.events[-1].sequence_number:
                    ctx.out_of_order_detected = True

                if not any(e.event_id == event.event_id for e in ctx.events):
                    ctx.events.append(event)
                    self._recompute_context(ctx)

                if key not in seen_keys:
                    seen_keys.add(key)
                    updated_keys.append((key, event.call_id, event.tenant_id))

        result: list[CallContext] = []
        for key, cid, tid in sorted(updated_keys, key=lambda x: x[0]):
            ctx_copy = self.get_context(cid, tenant_id=tid)
            if ctx_copy is not None:
                result.append(ctx_copy)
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
        """Return a copy of the reconstructed context for (tenant_id, call_id), hydrating if evicted."""
        if tenant_id is not None:
            key = self._context_key(call_id, tenant_id)
            stripe = self._stripe_for(key)
            with stripe:
                with self._cache_lock:
                    ctx = self._contexts.get(key)
                    if ctx is not None:
                        self._contexts.move_to_end(key)
                        return ctx.model_copy(deep=True)
                hydrated = self._hydrate_from_loader_locked_stripe(key, call_id, tenant_id)
                return hydrated.model_copy(deep=True) if hydrated is not None else None

        # Default-tenant lookup first for backward compatibility
        default_key = self._context_key(call_id, None)
        stripe = self._stripe_for(default_key)
        with stripe:
            with self._cache_lock:
                ctx = self._contexts.get(default_key)
                if ctx is not None:
                    self._contexts.move_to_end(default_key)
                    return ctx.model_copy(deep=True)
            hydrated = self._hydrate_from_loader_locked_stripe(default_key, call_id, None)
            if hydrated is not None and hydrated.tenant_id is None:
                return hydrated.model_copy(deep=True)

        # Fallback: only return if call_id exists in exactly one tenant (never mix or guess)
        with self._cache_lock:
            matches = {v.tenant_id for v in self._contexts.values() if v.call_id == call_id}
        if len(matches) > 1:
            return None
        if self._unique_tenant_resolver is not None:
            found_unique, resolved_tid = self._unique_tenant_resolver(call_id)
            if found_unique and resolved_tid is not None:
                return self.get_context(call_id, tenant_id=resolved_tid)
            return None
        if len(matches) == 1:
            resolved_tid = next(iter(matches))
            if resolved_tid is not None:
                return self.get_context(call_id, tenant_id=resolved_tid)
        return None

    def list_contexts(self, tenant_id: str | None = None) -> list[CallContext]:
        """Return call contexts (from durable storage if configured, else hot cache)."""
        if self._context_lister is not None:
            return self._context_lister(tenant_id)
        with self._cache_lock:
            contexts = [
                ctx.model_copy(deep=True)
                for ctx in self._contexts.values()
                if tenant_id is None or ctx.tenant_id == tenant_id
            ]
        return sorted(contexts, key=lambda c: c.updated_at, reverse=True)

    @property
    def cached_count(self) -> int:
        """Current number of contexts held in the hot LRU cache."""
        with self._cache_lock:
            return len(self._contexts)
