"""Event validation, bounded idempotency, and bounded in-memory quarantine handling."""

from collections import OrderedDict, deque
import hashlib
import json
import threading
from typing import Any, Callable
from pydantic import ValidationError

from src.schemas import (
    ConversationEvent,
    IngestionResult,
    QuarantinedEvent,
)


def _payload_fingerprint(event: ConversationEvent) -> str:
    """Compute a deterministic hash of an event's logical content."""
    canonical = event.model_dump(mode="json")
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class IngestionService:
    """Validates incoming events, enforces bounded-RAM idempotency, and quarantines invalid ones."""

    def __init__(
        self,
        max_fingerprints: int = 50000,
        max_quarantined_mem: int = 1000,
        fingerprint_lookup: Callable[[str | None, str], str | None] | None = None,
    ) -> None:
        if max_fingerprints < 1:
            raise ValueError(f"max_fingerprints must be >= 1, got {max_fingerprints}")
        if max_quarantined_mem < 1:
            raise ValueError(f"max_quarantined_mem must be >= 1, got {max_quarantined_mem}")
        self._max_fingerprints = max_fingerprints
        self._fingerprint_lookup = fingerprint_lookup
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._seen_fingerprints: OrderedDict[tuple[str, str], str] = OrderedDict()
        self._pending_fingerprints: dict[tuple[str, str], str] = {}
        self._quarantined: deque[QuarantinedEvent] = deque(maxlen=max_quarantined_mem)

    @staticmethod
    def _idempotency_key(event: ConversationEvent) -> tuple[str, str]:
        return (event.tenant_id or "default", event.event_id)

    def _record_fingerprint_locked(self, idem_key: tuple[str, str], fp: str) -> None:
        self._seen_fingerprints[idem_key] = fp
        self._seen_fingerprints.move_to_end(idem_key)
        while len(self._seen_fingerprints) > self._max_fingerprints:
            self._seen_fingerprints.popitem(last=False)

    def reserve_batch(
        self, raw_events: list[dict[str, Any]]
    ) -> tuple[IngestionResult, list[ConversationEvent], list[tuple[tuple[str, str], str]]]:
        """Validate a batch and reserve in-flight idempotency keys until durable persistence commits."""
        result = IngestionResult()
        accepted_events: list[ConversationEvent] = []
        reservations: list[tuple[tuple[str, str], str]] = []

        parsed_entries: list[
            tuple[str, QuarantinedEvent]
            | tuple[str, dict[str, Any], ConversationEvent, str, tuple[str, str]]
        ] = []
        batch_keys: set[tuple[str, str]] = set()

        for raw in raw_events:
            if not isinstance(raw, dict):
                q = QuarantinedEvent(
                    raw_payload={"value": str(raw)},
                    reason="Event payload must be a JSON object.",
                )
                parsed_entries.append(("quarantine", q))
                continue

            try:
                event = ConversationEvent.model_validate(raw)
            except ValidationError as exc:
                q = QuarantinedEvent(
                    raw_payload=raw,
                    reason=f"Schema validation failed: {exc.error_count()} error(s)",
                    call_id=raw.get("call_id") if isinstance(raw.get("call_id"), str) else None,
                    event_id=raw.get("event_id") if isinstance(raw.get("event_id"), str) else None,
                )
                parsed_entries.append(("quarantine", q))
                continue

            fingerprint = _payload_fingerprint(event)
            idem_key = self._idempotency_key(event)
            batch_keys.add(idem_key)
            parsed_entries.append(("valid", raw, event, fingerprint, idem_key))

        with self._cond:
            while any(k in self._pending_fingerprints for k in batch_keys):
                self._cond.wait()

            batch_reserved: dict[tuple[str, str], str] = {}
            for entry in parsed_entries:
                if entry[0] == "quarantine":
                    q = entry[1]
                    self._quarantined.append(q)
                    result.quarantined.append(q)
                    result.quarantined_count += 1
                    continue

                _, raw, event, fingerprint, idem_key = entry
                existing_fp = batch_reserved.get(idem_key)
                if existing_fp is None:
                    existing_fp = self._seen_fingerprints.get(idem_key)
                    if existing_fp is not None:
                        self._seen_fingerprints.move_to_end(idem_key)
                    elif self._fingerprint_lookup is not None:
                        existing_fp = self._fingerprint_lookup(event.tenant_id, event.event_id)
                        if existing_fp is not None:
                            self._record_fingerprint_locked(idem_key, existing_fp)

                if existing_fp is not None:
                    if existing_fp == fingerprint:
                        result.duplicate_count += 1
                        result.duplicate_event_ids.append(event.event_id)
                    else:
                        q = QuarantinedEvent(
                            raw_payload=raw,
                            reason="Conflicting payload for existing event_id (INV-02 violation attempt).",
                            call_id=event.call_id,
                            event_id=event.event_id,
                        )
                        self._quarantined.append(q)
                        result.quarantined.append(q)
                        result.quarantined_count += 1
                    continue

                batch_reserved[idem_key] = fingerprint
                reservations.append((idem_key, fingerprint))
                result.accepted_count += 1
                result.accepted_event_ids.append(event.event_id)
                accepted_events.append(event)

            for idem_key, fp in reservations:
                self._pending_fingerprints[idem_key] = fp

        return result, accepted_events, reservations

    def commit_reservations(self, reservations: list[tuple[tuple[str, str], str]]) -> None:
        """Promote in-flight reservations to completed LRU idempotency entries after durable save."""
        if not reservations:
            return
        with self._cond:
            for idem_key, fp in reservations:
                self._pending_fingerprints.pop(idem_key, None)
                self._record_fingerprint_locked(idem_key, fp)
            self._cond.notify_all()

    def rollback_reservations(self, reservations: list[tuple[tuple[str, str], str]]) -> None:
        """Release in-flight reservations on persistence failure so retries remain eligible."""
        if not reservations:
            return
        with self._cond:
            for idem_key, _ in reservations:
                self._pending_fingerprints.pop(idem_key, None)
            self._cond.notify_all()

    def ingest_batch(self, raw_events: list[dict[str, Any]]) -> tuple[IngestionResult, list[ConversationEvent]]:
        """Validate a batch of raw event dicts, returning summary and accepted events."""
        result, accepted_events, reservations = self.reserve_batch(raw_events)
        self.commit_reservations(reservations)
        return result, accepted_events

    def get_quarantined(self) -> list[QuarantinedEvent]:
        """Return recent in-memory quarantined events (complete history is in AuditStore)."""
        with self._lock:
            return list(self._quarantined)

    def register_existing_event(self, event: ConversationEvent) -> None:
        """Seed bounded idempotency cache from persisted events on startup."""
        with self._lock:
            self._record_fingerprint_locked(self._idempotency_key(event), _payload_fingerprint(event))

    @property
    def cached_fingerprint_count(self) -> int:
        with self._lock:
            return len(self._seen_fingerprints)
