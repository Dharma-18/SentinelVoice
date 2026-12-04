"""Generic external voice-agent provider adapter (v2.0 Section 11).

Translates external voice-agent webhook/stream event payloads into SentinelVoice's
canonical ConversationEvent schema without tying core verification to any vendor.
"""

from typing import Any

from src.schemas import ConversationEvent, DataOrigin, EventType, Speaker, ToolStatus


class ProviderAdapterError(ValueError):
    """Raised when an external provider payload is malformed or unsupported."""


_ROLE_MAP: dict[str, Speaker] = {
    "customer": Speaker.CUSTOMER,
    "user": Speaker.CUSTOMER,
    "caller": Speaker.CUSTOMER,
    "agent": Speaker.AGENT,
    "assistant": Speaker.AGENT,
    "bot": Speaker.AGENT,
    "tool": Speaker.TOOL,
    "system": Speaker.SYSTEM,
}

_TOOL_STATUS_MAP: dict[str, ToolStatus] = {
    "success": ToolStatus.SUCCESS,
    "ok": ToolStatus.SUCCESS,
    "completed": ToolStatus.SUCCESS,
    "failure": ToolStatus.FAILURE,
    "failed": ToolStatus.FAILURE,
    "error": ToolStatus.FAILURE,
    "timeout": ToolStatus.TIMEOUT,
    "timed_out": ToolStatus.TIMEOUT,
    "pending": ToolStatus.PENDING,
    "unknown": ToolStatus.UNKNOWN,
}


class GenericVoiceProviderAdapter:
    """Translates generic external voice-agent payloads into canonical ConversationEvents."""

    def translate(self, raw: dict[str, Any]) -> ConversationEvent:
        """Validate and convert a single external provider event dict."""
        if not isinstance(raw, dict):
            raise ProviderAdapterError("Provider payload must be a JSON object.")

        event_id = raw.get("event_id") or raw.get("id")
        call_id = raw.get("session_id") or raw.get("call_id")
        seq = raw.get("turn_index") if raw.get("turn_index") is not None else raw.get("sequence_number")
        timestamp = raw.get("occurred_at") or raw.get("timestamp")
        role_raw = raw.get("role") or raw.get("speaker")

        missing = [
            name
            for name, val in (
                ("event_id/id", event_id),
                ("session_id/call_id", call_id),
                ("turn_index/sequence_number", seq),
                ("occurred_at/timestamp", timestamp),
                ("role/speaker", role_raw),
            )
            if val is None or (isinstance(val, str) and not val.strip())
        ]
        if missing:
            raise ProviderAdapterError(f"Missing required provider field(s): {', '.join(missing)}")

        speaker = _ROLE_MAP.get(str(role_raw).strip().lower())
        if speaker is None:
            raise ProviderAdapterError(f"Unsupported speaker/role: {role_raw!r}")

        if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
            raise ProviderAdapterError(f"turn_index/sequence_number must be a non-negative integer, got {seq!r}")

        tool_result_dict: dict[str, Any] | None = None
        tool_exec = raw.get("tool_execution") or raw.get("tool_result")
        if tool_exec is not None:
            if not isinstance(tool_exec, dict):
                raise ProviderAdapterError("tool_execution must be an object.")
            tool_name = tool_exec.get("name") or tool_exec.get("tool_name")
            outcome_raw = tool_exec.get("outcome") or tool_exec.get("status")
            if not tool_name or not outcome_raw:
                raise ProviderAdapterError("tool_execution requires 'name' and 'outcome'.")
            mapped_status = _TOOL_STATUS_MAP.get(str(outcome_raw).strip().lower())
            if mapped_status is None:
                raise ProviderAdapterError(f"Unsupported tool outcome: {outcome_raw!r}")
            tool_result_dict = {
                "tool_name": str(tool_name),
                "operation_id": tool_exec.get("operation_id") or raw.get("operation_id"),
                "status": mapped_status.value,
                "payload": tool_exec.get("data") if isinstance(tool_exec.get("data"), dict) else tool_exec.get("payload", {}),
                "error_code": tool_exec.get("error_code"),
                "latency_ms": tool_exec.get("latency_ms"),
            }

        event_type_raw = raw.get("event_type")
        if event_type_raw:
            try:
                event_type = EventType(str(event_type_raw))
            except ValueError as exc:
                raise ProviderAdapterError(f"Unsupported event_type: {event_type_raw!r}") from exc
        else:
            event_type = EventType.TOOL_RESULT if tool_result_dict is not None else EventType.TRANSCRIPT_TURN

        text = raw.get("utterance") if raw.get("utterance") is not None else raw.get("transcript", raw.get("text", ""))
        if text is None:
            text = ""
        if not isinstance(text, str):
            raise ProviderAdapterError("utterance/text must be a string.")

        origin_raw = raw.get("data_origin", DataOrigin.INGESTED.value)
        try:
            data_origin = DataOrigin(str(origin_raw))
        except ValueError as exc:
            raise ProviderAdapterError(f"Unsupported data_origin: {origin_raw!r}") from exc

        canonical_payload = {
            "event_id": str(event_id),
            "call_id": str(call_id),
            "agent_id": str(raw.get("bot_id") or raw.get("agent_id") or "default-agent"),
            "agent_type": raw.get("bot_type") or raw.get("agent_type"),
            "tenant_id": raw.get("org_id") or raw.get("tenant_id"),
            "operation_id": raw.get("operation_id"),
            "sequence_number": seq,
            "timestamp": timestamp,
            "speaker": speaker.value,
            "event_type": event_type.value,
            "text": text,
            "asr_confidence": raw.get("confidence") if raw.get("confidence") is not None else raw.get("asr_confidence"),
            "tool_result": tool_result_dict,
            "customer_id": raw.get("customer_id"),
            "metadata": raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {},
            "data_origin": data_origin.value,
        }
        try:
            return ConversationEvent.model_validate(canonical_payload)
        except Exception as exc:
            raise ProviderAdapterError(f"Canonical validation failed: {exc}") from exc

    def translate_batch(self, payloads: list[dict[str, Any]]) -> tuple[list[ConversationEvent], list[dict[str, Any]]]:
        """Translate a batch of external payloads into (valid_events, rejected_errors)."""
        valid: list[ConversationEvent] = []
        rejected: list[dict[str, Any]] = []
        for idx, item in enumerate(payloads):
            try:
                valid.append(self.translate(item))
            except ProviderAdapterError as exc:
                rejected.append({"index": idx, "reason": str(exc), "payload": item})
        return valid, rejected
