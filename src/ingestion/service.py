"""Event validation, idempotency, and quarantine handling (FR-01, INV-02, INV-09)."""

import hashlib
import json
import threading
from typing import Any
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
    """Validates incoming events, enforces idempotency, and quarantines invalid ones."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._seen_fingerprints: dict[tuple[str, str], str] = {}
        self._quarantined: list[QuarantinedEvent] = []

    @staticmethod
    def _idempotency_key(event: ConversationEvent) -> tuple[str, str]:
        return (event.tenant_id or "default", event.event_id)

    def ingest_batch(self, raw_events: list[dict[str, Any]]) -> tuple[IngestionResult, list[ConversationEvent]]:
        """Validate a batch of raw event dicts, returning summary and accepted events."""
        result = IngestionResult()
        accepted_events: list[ConversationEvent] = []

        for raw in raw_events:
            if not isinstance(raw, dict):
                q = QuarantinedEvent(
                    raw_payload={"value": str(raw)},
                    reason="Event payload must be a JSON object.",
                )
                with self._lock:
                    self._quarantined.append(q)
                result.quarantined.append(q)
                result.quarantined_count += 1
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
                with self._lock:
                    self._quarantined.append(q)
                result.quarantined.append(q)
                result.quarantined_count += 1
                continue

            fingerprint = _payload_fingerprint(event)
            idem_key = self._idempotency_key(event)
            with self._lock:
                existing_fp = self._seen_fingerprints.get(idem_key)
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

                self._seen_fingerprints[idem_key] = fingerprint
                result.accepted_count += 1
                result.accepted_event_ids.append(event.event_id)
                accepted_events.append(event)

        return result, accepted_events

    def get_quarantined(self) -> list[QuarantinedEvent]:
        """Return all quarantined events."""
        with self._lock:
            return list(self._quarantined)

    def register_existing_event(self, event: ConversationEvent) -> None:
        """Seed idempotency index from persisted events on startup."""
        with self._lock:
            self._seen_fingerprints[self._idempotency_key(event)] = _payload_fingerprint(event)
