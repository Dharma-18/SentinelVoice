import type {
  AgentSummary,
  Alert,
  AnalyticsSummary,
  AuditRecord,
  CallContext,
  Finding,
  PolicyDefinition,
  ReviewStatus,
} from "./types";

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!res.ok) {
    const text = await res.text();
    let message = `HTTP ${res.status}`;
    if (text) {
      try {
        const parsed = JSON.parse(text) as { detail?: unknown };
        if (typeof parsed.detail === "string") {
          message = parsed.detail;
        } else if (Array.isArray(parsed.detail)) {
          message = parsed.detail
            .map((item) => {
              const obj = item as { loc?: unknown[]; msg?: string };
              const field = Array.isArray(obj.loc) ? String(obj.loc[obj.loc.length - 1] ?? "input") : "input";
              return `${field}: ${obj.msg ?? "Invalid value"}`;
            })
            .join("; ");
        } else {
          message = text;
        }
      } catch {
        message = text;
      }
    }
    throw new Error(message);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getHealth: () => request<Record<string, unknown>>("/api/health"),
  getSummary: () => request<AnalyticsSummary>("/api/analytics/summary"),
  loadDemo: () => request<{ label: string; findings_count: number }>("/api/demo/load", { method: "POST" }),
  listAgents: (tenantId?: string) =>
    request<{ agents: AgentSummary[] }>(`/api/agents${tenantId ? `?tenant_id=${encodeURIComponent(tenantId)}` : ""}`),
  listCalls: (search?: string) =>
    request<{ calls: CallContext[] }>(`/api/calls${search ? `?search=${encodeURIComponent(search)}` : ""}`),
  getCallDetail: (callId: string, tenantId?: string | null) =>
    request<{ call: CallContext; findings: Finding[] }>(
      `/api/calls/${encodeURIComponent(callId)}${tenantId ? `?tenant_id=${encodeURIComponent(tenantId)}` : ""}`
    ),
  listFindings: (params?: { severity?: string; outcome?: string; category?: string }) => {
    const q = new URLSearchParams();
    if (params?.severity) q.set("severity", params.severity);
    if (params?.outcome) q.set("outcome", params.outcome);
    if (params?.category) q.set("category", params.category);
    const qs = q.toString();
    return request<{ findings: Finding[] }>(`/api/findings${qs ? `?${qs}` : ""}`);
  },
  getFindingDetail: (findingId: string) =>
    request<{ finding: Finding; audit_trail: AuditRecord[] }>(`/api/findings/${encodeURIComponent(findingId)}`),
  reviewFinding: (findingId: string, body: { review_status: ReviewStatus; reviewed_by: string; review_notes?: string }) =>
    request<{ finding: Finding }>(`/api/findings/${encodeURIComponent(findingId)}/review`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  listPolicies: (includeHistory = false) =>
    request<{ policies: PolicyDefinition[] }>(`/api/policies?include_history=${includeHistory}`),
  togglePolicy: (policyId: string, enabled: boolean) =>
    request<{ policy: PolicyDefinition }>(`/api/policies/${encodeURIComponent(policyId)}`, {
      method: "PUT",
      body: JSON.stringify({ enabled }),
    }),
  listAlerts: () => request<{ alerts: Alert[] }>("/api/alerts"),
  ackAlert: (alertId: string) =>
    request<{ alert: Alert }>(`/api/alerts/${encodeURIComponent(alertId)}/acknowledge`, { method: "POST" }),
  listAudit: () => request<{ audit_logs: AuditRecord[] }>("/api/audit"),
  listQuarantine: () => request<{ quarantined: Array<Record<string, unknown>> }>("/api/quarantine"),
  inlineCheck: (body: {
    call_id: string;
    proposed_text: string;
    authoritative_state: Record<string, unknown>;
    fail_safe_action: string;
  }) =>
    request<Record<string, unknown>>("/api/inline/check", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  runEvaluation: (split = "held_out") =>
    request<Record<string, unknown>>(`/api/evaluation/run?split=${split}`, { method: "POST" }),
  listBenchmarks: () => request<{ runs: Array<Record<string, unknown>> }>("/api/benchmarks"),
  runBenchmark: (numCalls: number, turnsPerCall: number, concurrency: number) =>
    request<Record<string, unknown>>(
      `/api/benchmarks/run?num_calls=${numCalls}&turns_per_call=${turnsPerCall}&concurrency=${concurrency}`,
      { method: "POST" }
    ),
};
