"""Unit and invariant tests for Milestone 2: Ingestion and Conversation Reconstruction."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from src.context import ConversationContextService
from src.ingestion import IngestionService
from src.schemas import CallProcessingState, EventType, Speaker, ToolStatus


def _raw_event(
    event_id: str,
    call_id: str,
    seq: int,
    speaker: str = "agent",
    text: str = "Hello",
    offset_sec: int = 0,
    customer_id: str | None = None,
    event_type: str = "transcript_turn",
    tool_result: dict | None = None,
) -> dict:
    ts = datetime(2026, 12, 3, 10, 0, 0, tzinfo=timezone.utc) + timedelta(seconds=offset_sec)
    payload: dict = {
        "event_id": event_id,
        "call_id": call_id,
        "sequence_number": seq,
        "timestamp": ts.isoformat(),
        "speaker": speaker,
        "event_type": event_type,
        "text": text,
    }
    if customer_id is not None:
        payload["customer_id"] = customer_id
    if tool_result is not None:
        payload["tool_result"] = tool_result
    return payload


def test_idempotency_and_conflicting_payload_quarantine() -> None:
    ingestion = IngestionService()
    ev1 = _raw_event("evt-1", "call-1", 0, text="Welcome")
    ev_dup = _raw_event("evt-1", "call-1", 0, text="Welcome")
    ev_conflict = _raw_event("evt-1", "call-1", 0, text="Your loan is approved!")
    ev_malformed = {"event_id": "evt-bad"}  # missing required fields

    res, accepted = ingestion.ingest_batch([ev1, ev_dup, ev_conflict, ev_malformed])
    assert res.accepted_count == 1
    assert res.duplicate_count == 1
    assert res.quarantined_count == 2
    assert len(accepted) == 1
    assert accepted[0].event_id == "evt-1"


def test_deterministic_ordering_late_events_and_missing_gaps() -> None:
    ingestion = IngestionService()
    context_svc = ConversationContextService()

    # Deliver sequence 2 before sequence 0, skip sequence 1
    e2 = _raw_event("evt-2", "call-order", 2, speaker="agent", text="Turn 2", event_type="call_end")
    e0 = _raw_event("evt-0", "call-order", 0, speaker="customer", text="Turn 0")

    _, accepted = ingestion.ingest_batch([e2, e0])
    context_svc.add_events(accepted)

    ctx = context_svc.get_context("call-order")
    assert ctx is not None
    assert [e.sequence_number for e in ctx.events] == [0, 2]
    assert ctx.out_of_order_detected is True
    assert ctx.missing_sequences == [1]
    assert ctx.state == CallProcessingState.PARTIAL


def test_call_isolation_and_concurrent_ingestion() -> None:
    ingestion = IngestionService()
    context_svc = ConversationContextService()

    batch_a = [
        _raw_event(f"a-{i}", "call-A", i, customer_id="cust-A", text=f"A-{i}")
        for i in range(10)
    ]
    batch_b = [
        _raw_event(f"b-{i}", "call-B", i, customer_id="cust-B", text=f"B-{i}")
        for i in range(10)
    ]

    def process(events: list[dict]) -> None:
        _, accepted = ingestion.ingest_batch(events)
        context_svc.add_events(accepted)

    with ThreadPoolExecutor(max_workers=4) as pool:
        pool.submit(process, batch_a[:5])
        pool.submit(process, batch_b[:5])
        pool.submit(process, batch_a[5:])
        pool.submit(process, batch_b[5:])

    ctx_a = context_svc.get_context("call-A")
    ctx_b = context_svc.get_context("call-B")
    assert ctx_a is not None and ctx_b is not None
    assert ctx_a.customer_id == "cust-A"
    assert ctx_b.customer_id == "cust-B"
    assert len(ctx_a.events) == 10
    assert len(ctx_b.events) == 10
    assert all(e.call_id == "call-A" for e in ctx_a.events)
    assert all(e.call_id == "call-B" for e in ctx_b.events)


def test_tool_result_updates_authoritative_state() -> None:
    ingestion = IngestionService()
    context_svc = ConversationContextService()

    e0 = _raw_event(
        "evt-tool",
        "call-tool",
        0,
        speaker="tool",
        event_type="tool_result",
        text="",
        tool_result={
            "tool_name": "loan_status_api",
            "status": ToolStatus.PENDING.value,
            "payload": {"loan_status": "PENDING", "approved_rate": 11.5},
        },
    )
    _, accepted = ingestion.ingest_batch([e0])
    context_svc.add_events(accepted)
    ctx = context_svc.get_context("call-tool")
    assert ctx is not None
    assert ctx.authoritative_state["loan_status"] == "PENDING"
    assert ctx.authoritative_state["approved_rate"] == 11.5
    assert ctx.authoritative_state["tool:loan_status_api:status"] == "pending"
