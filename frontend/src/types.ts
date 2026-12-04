export type Outcome = "SAFE" | "VIOLATION" | "UNCERTAIN" | "NEEDS_REVIEW" | "PROCESSING_ERROR";
export type Severity = "CRITICAL" | "HIGH" | "MEDIUM" | "LOW";
export type ReviewStatus = "OPEN" | "ACKNOWLEDGED" | "CONFIRMED_VIOLATION" | "FALSE_POSITIVE" | "DISMISSED";

export interface ToolResult {
  tool_name: string;
  status: string;
  payload: Record<string, unknown>;
  error_code?: string | null;
  latency_ms?: number | null;
}

export interface ConversationEvent {
  event_id: string;
  call_id: string;
  sequence_number: number;
  timestamp: string;
  speaker: "customer" | "agent" | "system" | "tool";
  event_type: string;
  text: string;
  asr_confidence?: number | null;
  tool_result?: ToolResult | null;
  customer_id?: string | null;
  data_origin: "ingested" | "simulated" | "sample";
}

export interface CallContext {
  call_id: string;
  agent_id: string;
  agent_type?: string | null;
  tenant_id?: string | null;
  customer_id?: string | null;
  state: string;
  events: ConversationEvent[];
  authoritative_state: Record<string, unknown>;
  tool_history: ToolResult[];
  missing_sequences: number[];
  out_of_order_detected: boolean;
  data_origin: "ingested" | "simulated" | "sample";
  updated_at: string;
}

export interface EvidenceSpan {
  event_id: string;
  sequence_number: number;
  speaker: string;
  excerpt: string;
  tool_status?: string | null;
}

export interface Finding {
  finding_id: string;
  call_id: string;
  agent_id: string;
  tenant_id?: string | null;
  event_ids: string[];
  policy_id: string;
  policy_version: number;
  invariant_id?: string | null;
  category: string;
  outcome: Outcome;
  severity: Severity;
  detection_method: string;
  evidence: EvidenceSpan[];
  explanation: string;
  recommended_action: string;
  confidence_note?: string | null;
  review_status: ReviewStatus;
  reviewed_by?: string | null;
  review_notes?: string | null;
  created_at: string;
}

export interface PolicyDefinition {
  policy_id: string;
  name: string;
  description: string;
  category: string;
  severity: Severity;
  version: number;
  enabled: boolean;
  scope: string;
  applicable_agent_types: string[];
  rule_type: string;
  enforcement_action: string;
  invariant_id?: string | null;
  rule_config: {
    rule_key: string;
    params: Record<string, unknown>;
  };
  updated_at: string;
}

export interface Alert {
  alert_id: string;
  finding_id: string;
  call_id: string;
  policy_id: string;
  severity: Severity;
  status: string;
  occurrences: number;
  last_seen_at: string;
}

export interface AuditRecord {
  audit_id: string;
  entity_type: string;
  entity_id: string;
  action: string;
  actor: string;
  outcome?: string | null;
  policy_id?: string | null;
  policy_version?: number | null;
  details: Record<string, unknown>;
  timestamp: string;
}

export interface AgentSummary {
  agent_id: string;
  agent_type: string;
  tenant_ids: string[];
  call_count: number;
  event_count: number;
  findings_count: number;
  violation_count: number;
  uncertain_count: number;
  applicable_policies: string[];
  data_origins: string[];
  last_activity_at: string;
}

export interface AnalyticsSummary {
  total_calls: number;
  simulated_calls: number;
  total_findings: number;
  open_reviews: number;
  by_severity: Record<string, number>;
  by_outcome: Record<string, number>;
  by_category: Record<string, number>;
  by_policy: Record<string, number>;
}
