"""Core enumerations for SentinelVoice domain contracts."""

from enum import Enum


class Speaker(str, Enum):
    """Identifies who produced an event in a voice conversation."""

    CUSTOMER = "customer"
    AGENT = "agent"
    SYSTEM = "system"
    TOOL = "tool"


class EventType(str, Enum):
    """Supported conversation and system event types."""

    TRANSCRIPT_TURN = "transcript_turn"
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    CALL_STATE = "call_state"
    CALL_START = "call_start"
    CALL_END = "call_end"


class Outcome(str, Enum):
    """Structured verification outcomes (Section 10).

    PROCESSING_ERROR and UNCERTAIN must never be silently treated as SAFE.
    """

    SAFE = "SAFE"
    VIOLATION = "VIOLATION"
    UNCERTAIN = "UNCERTAIN"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    PROCESSING_ERROR = "PROCESSING_ERROR"


class Severity(str, Enum):
    """Configurable finding and alert severity levels."""

    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class DetectionMethod(str, Enum):
    """How a verification finding was produced."""

    DETERMINISTIC = "deterministic"
    SEMANTIC = "semantic"
    HYBRID = "hybrid"
    HUMAN = "human"


class ReviewStatus(str, Enum):
    """Human review lifecycle for findings."""

    OPEN = "OPEN"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    CONFIRMED_VIOLATION = "CONFIRMED_VIOLATION"
    FALSE_POSITIVE = "FALSE_POSITIVE"
    DISMISSED = "DISMISSED"


class RuleType(str, Enum):
    """Evaluation strategy for a policy."""

    DETERMINISTIC = "deterministic"
    BUSINESS_STATE = "business_state"
    SEMANTIC = "semantic"
    HYBRID = "hybrid"


class EnforcementAction(str, Enum):
    """Action associated with a policy or inline verification fallback."""

    FLAG = "flag"
    ALERT = "alert"
    BLOCK = "block"
    ESCALATE = "escalate"
    FALLBACK = "fallback"


class CallProcessingState(str, Enum):
    """Lifecycle state of a reconstructed call."""

    ACTIVE = "ACTIVE"
    COMPLETED = "COMPLETED"
    PARTIAL = "PARTIAL"
    QUARANTINED = "QUARANTINED"
    ERROR = "ERROR"


class DataOrigin(str, Enum):
    """Distinguishes real ingested events from simulated/sample fixtures."""

    INGESTED = "ingested"
    SIMULATED = "simulated"
    SAMPLE = "sample"


class ToolStatus(str, Enum):
    """Authoritative status of an external tool or API invocation."""

    SUCCESS = "success"
    FAILURE = "failure"
    TIMEOUT = "timeout"
    UNKNOWN = "unknown"
    PENDING = "pending"
