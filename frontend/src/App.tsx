import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  BarChart3,
  CheckCircle2,
  FileCheck2,
  Gauge,
  PhoneCall,
  Play,
  Shield,
  ShieldAlert,
  Users,
} from "lucide-react";
import { api } from "./api";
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

type Tab =
  | "overview"
  | "agents"
  | "calls"
  | "violations"
  | "policies"
  | "inline"
  | "analytics"
  | "benchmarks"
  | "health";

export default function App() {
  const [tab, setTab] = useState<Tab>("overview");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [summary, setSummary] = useState<AnalyticsSummary | null>(null);
  const [health, setHealth] = useState<Record<string, unknown> | null>(null);
  const [agents, setAgents] = useState<AgentSummary[]>([]);
  const [calls, setCalls] = useState<CallContext[]>([]);
  const [selectedCall, setSelectedCall] = useState<{ call: CallContext; findings: Finding[] } | null>(null);
  const [callSearch, setCallSearch] = useState("");

  const [findings, setFindings] = useState<Finding[]>([]);
  const [selectedFinding, setSelectedFinding] = useState<{ finding: Finding; audit_trail: AuditRecord[] } | null>(null);
  const [severityFilter, setSeverityFilter] = useState("");
  const [outcomeFilter, setOutcomeFilter] = useState("");

  const [policies, setPolicies] = useState<PolicyDefinition[]>([]);
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [auditLogs, setAuditLogs] = useState<AuditRecord[]>([]);
  const [quarantine, setQuarantine] = useState<Array<Record<string, unknown>>>([]);

  // Inline gate state
  const [inlineCallId, setInlineCallId] = useState("inline-sim-001");
  const [inlineText, setInlineText] = useState("Your loan is definitely approved.");
  const [inlineLoanStatus, setInlineLoanStatus] = useState("PENDING");
  const [inlineFailSafe, setInlineFailSafe] = useState("block");
  const [inlineResult, setInlineResult] = useState<Record<string, unknown> | null>(null);

  // Evaluation & benchmark state
  const [evalResult, setEvalResult] = useState<Record<string, unknown> | null>(null);
  const [benchRuns, setBenchRuns] = useState<Array<Record<string, unknown>>>([]);
  const [benchCalls, setBenchCalls] = useState(200);
  const [benchTurns, setBenchTurns] = useState(6);
  const [benchConc, setBenchConc] = useState(8);

  const refreshAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [sum, hlth, ags, cls, fnds, pols, alts] = await Promise.all([
        api.getSummary(),
        api.getHealth(),
        api.listAgents(),
        api.listCalls(callSearch || undefined),
        api.listFindings({
          severity: severityFilter || undefined,
          outcome: outcomeFilter || undefined,
        }),
        api.listPolicies(true),
        api.listAlerts(),
      ]);
      setSummary(sum);
      setHealth(hlth);
      setAgents(ags.agents);
      setCalls(cls.calls);
      setFindings(fnds.findings);
      setPolicies(pols.policies);
      setAlerts(alts.alerts);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load dashboard data");
    } finally {
      setLoading(false);
    }
  }, [callSearch, severityFilter, outcomeFilter]);

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);

  const handleLoadDemo = async () => {
    setLoading(true);
    setError(null);
    try {
      await api.loadDemo();
      await refreshAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load simulated data");
      setLoading(false);
    }
  };

  const selectTab = (nextTab: Tab) => {
    setError(null);
    setTab(nextTab);
    if (nextTab === "calls") setSelectedCall(null);
    if (nextTab === "violations") setSelectedFinding(null);
  };

  const handleOpenCall = async (callId: string, tenantId?: string | null) => {
    setLoading(true);
    setError(null);
    try {
      const data = await api.getCallDetail(callId, tenantId);
      setSelectedCall(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load call detail");
    } finally {
      setLoading(false);
    }
  };

  const handleOpenFinding = async (findingId: string) => {
    setLoading(true);
    try {
      const data = await api.getFindingDetail(findingId);
      setSelectedFinding(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load finding detail");
    } finally {
      setLoading(false);
    }
  };

  const handleReviewFinding = async (findingId: string, reviewStatus: ReviewStatus) => {
    setLoading(true);
    try {
      await api.reviewFinding(findingId, {
        review_status: reviewStatus,
        reviewed_by: "operator-ui",
        review_notes: `Marked ${reviewStatus} from SentinelVoice dashboard`,
      });
      await handleOpenFinding(findingId);
      await refreshAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to submit review");
      setLoading(false);
    }
  };

  const handleTogglePolicy = async (policy: PolicyDefinition) => {
    setLoading(true);
    try {
      await api.togglePolicy(policy.policy_id, !policy.enabled);
      await refreshAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update policy");
      setLoading(false);
    }
  };

  const handleInlineTest = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.inlineCheck({
        call_id: inlineCallId,
        proposed_text: inlineText,
        authoritative_state: { loan_status: inlineLoanStatus },
        fail_safe_action: inlineFailSafe,
      });
      setInlineResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Inline check failed");
    } finally {
      setLoading(false);
    }
  };

  const handleRunEval = async () => {
    setLoading(true);
    try {
      const res = await api.runEvaluation("held_out");
      setEvalResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Evaluation failed");
    } finally {
      setLoading(false);
    }
  };

  const handleRunBench = async () => {
    setLoading(true);
    try {
      await api.runBenchmark(benchCalls, benchTurns, benchConc);
      const list = await api.listBenchmarks();
      setBenchRuns(list.runs);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Benchmark failed");
    } finally {
      setLoading(false);
    }
  };

  const loadHealthDetails = async () => {
    const [aud, quar, b] = await Promise.all([
      api.listAudit(),
      api.listQuarantine(),
      api.listBenchmarks(),
    ]);
    setAuditLogs(aud.audit_logs);
    setQuarantine(quar.quarantined);
    setBenchRuns(b.runs);
  };

  useEffect(() => {
    if (tab === "health" || tab === "benchmarks") {
      void loadHealthDetails();
    }
  }, [tab]);

  return (
    <div className="layout">
      <aside className="sidebar">
        <div className="brand">
          <h1>SentinelVoice</h1>
          <p>AI Voice Safety & Invariants</p>
        </div>
        <button className={`nav-btn ${tab === "overview" ? "active" : ""}`} onClick={() => selectTab("overview")}>
          <Shield size={16} /> Overview
        </button>
        <button className={`nav-btn ${tab === "agents" ? "active" : ""}`} onClick={() => selectTab("agents")}>
          <Users size={16} /> Agents ({agents.length})
        </button>
        <button className={`nav-btn ${tab === "calls" ? "active" : ""}`} onClick={() => selectTab("calls")}>
          <PhoneCall size={16} /> Calls ({calls.length})
        </button>
        <button className={`nav-btn ${tab === "violations" ? "active" : ""}`} onClick={() => selectTab("violations")}>
          <ShieldAlert size={16} /> Findings ({findings.length})
        </button>
        <button className={`nav-btn ${tab === "policies" ? "active" : ""}`} onClick={() => selectTab("policies")}>
          <FileCheck2 size={16} /> Policies
        </button>
        <button className={`nav-btn ${tab === "inline" ? "active" : ""}`} onClick={() => selectTab("inline")}>
          <Play size={16} /> Inline Gate Sim
        </button>
        <button className={`nav-btn ${tab === "analytics" ? "active" : ""}`} onClick={() => selectTab("analytics")}>
          <BarChart3 size={16} /> Analytics & Eval
        </button>
        <button className={`nav-btn ${tab === "benchmarks" ? "active" : ""}`} onClick={() => selectTab("benchmarks")}>
          <Gauge size={16} /> Benchmarks
        </button>
        <button className={`nav-btn ${tab === "health" ? "active" : ""}`} onClick={() => selectTab("health")}>
          <Activity size={16} /> Health & Audit
        </button>
      </aside>

      <main className="main">
        <div className="topbar">
          <h2>
            {tab === "overview" && "Safety Verification Overview"}
            {tab === "agents" && "Monitored AI Voice Agents"}
            {tab === "calls" && "Call Contexts & Transcripts"}
            {tab === "violations" && "Findings & Human Review"}
            {tab === "policies" && "Versioned Policy Registry"}
            {tab === "inline" && "Inline Pre-Response Gate (Simulation)"}
            {tab === "analytics" && "Analytics & Labeled Evaluation"}
            {tab === "benchmarks" && "Throughput & Latency Benchmarks"}
            {tab === "health" && "System Health, Quarantine & Audit"}
          </h2>
          <div style={{ display: "flex", gap: 8 }}>
            <button className="btn btn-secondary" onClick={() => void refreshAll()} disabled={loading}>
              Refresh
            </button>
            <button className="btn" onClick={() => void handleLoadDemo()} disabled={loading}>
              Load Simulated Sample Calls
            </button>
          </div>
        </div>

        {error && <div className="banner-err">{error}</div>}

        {summary && summary.simulated_calls > 0 && (
          <div className="banner-sim">
            <strong>Notice:</strong> {summary.simulated_calls} of {summary.total_calls} call(s) are labeled{" "}
            <span className="badge badge-SIMULATED">SIMULATED</span> sample data for verification testing.
          </div>
        )}

        {tab === "overview" && (
          <>
            <div className="grid-4">
              <div className="card">
                <div className="stat-label">Calls Processed</div>
                <div className="stat-value">{summary?.total_calls ?? 0}</div>
              </div>
              <div className="card">
                <div className="stat-label">Total Findings</div>
                <div className="stat-value">{summary?.total_findings ?? 0}</div>
              </div>
              <div className="card">
                <div className="stat-label">Open Reviews</div>
                <div className="stat-value">{summary?.open_reviews ?? 0}</div>
              </div>
              <div className="card">
                <div className="stat-label">Open Alerts</div>
                <div className="stat-value">{alerts.filter((a) => a.status === "OPEN").length}</div>
              </div>
            </div>

            <div className="grid-2">
              <div className="card">
                <h3 style={{ marginTop: 0 }}>Findings by Severity</h3>
                {Object.keys(summary?.by_severity ?? {}).length === 0 ? (
                  <div className="empty-state">No findings yet. Load simulated sample calls or ingest events via API.</div>
                ) : (
                  <table>
                    <thead>
                      <tr><th>Severity</th><th>Count</th></tr>
                    </thead>
                    <tbody>
                      {Object.entries(summary?.by_severity ?? {}).map(([sev, count]) => (
                        <tr key={sev}>
                          <td><span className={`badge badge-${sev}`}>{sev}</span></td>
                          <td>{count}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>

              <div className="card">
                <h3 style={{ marginTop: 0 }}>Findings by Outcome</h3>
                {Object.keys(summary?.by_outcome ?? {}).length === 0 ? (
                  <div className="empty-state">No verification outcomes recorded yet.</div>
                ) : (
                  <table>
                    <thead>
                      <tr><th>Outcome</th><th>Count</th></tr>
                    </thead>
                    <tbody>
                      {Object.entries(summary?.by_outcome ?? {}).map(([out, count]) => (
                        <tr key={out}>
                          <td><span className={`badge badge-${out}`}>{out}</span></td>
                          <td>{count}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            </div>

            <div className="card">
              <h3 style={{ marginTop: 0 }}>Active Alerts</h3>
              {alerts.length === 0 ? (
                <div className="empty-state">No alerts triggered.</div>
              ) : (
                <table>
                  <thead>
                    <tr><th>Alert ID</th><th>Call</th><th>Policy</th><th>Severity</th><th>Occurrences</th><th>Status</th><th>Action</th></tr>
                  </thead>
                  <tbody>
                    {alerts.map((a) => (
                      <tr key={a.alert_id}>
                        <td className="mono">{a.alert_id}</td>
                        <td className="mono">{a.call_id}</td>
                        <td className="mono">{a.policy_id}</td>
                        <td><span className={`badge badge-${a.severity}`}>{a.severity}</span></td>
                        <td>{a.occurrences}</td>
                        <td>{a.status}</td>
                        <td>
                          {a.status === "OPEN" ? (
                            <button className="btn btn-secondary" onClick={() => void api.ackAlert(a.alert_id).then(refreshAll)}>
                              Acknowledge
                            </button>
                          ) : (
                            <CheckCircle2 size={16} color="#15803d" />
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </>
        )}

        {tab === "agents" && (
          <div className="card">
            {agents.length === 0 ? (
              <div className="empty-state">No agents observed yet. Load simulated sample calls or ingest events via API.</div>
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>Agent ID</th>
                    <th>Type</th>
                    <th>Tenants</th>
                    <th>Calls / Events</th>
                    <th>Findings (Viol / Unc)</th>
                    <th>Applicable Policies</th>
                    <th>Origin</th>
                  </tr>
                </thead>
                <tbody>
                  {agents.map((ag) => (
                    <tr key={ag.agent_id}>
                      <td className="mono" style={{ fontWeight: 600 }}>{ag.agent_id}</td>
                      <td className="mono">{ag.agent_type}</td>
                      <td className="mono">{ag.tenant_ids.length > 0 ? ag.tenant_ids.join(", ") : "default"}</td>
                      <td>{ag.call_count} calls / {ag.event_count} events</td>
                      <td>
                        {ag.findings_count}{" "}
                        <span className="badge badge-VIOLATION">{ag.violation_count}V</span>{" "}
                        <span className="badge badge-UNCERTAIN">{ag.uncertain_count}U</span>
                      </td>
                      <td className="mono" style={{ fontSize: 11 }}>{ag.applicable_policies.join(", ")}</td>
                      <td>
                        {ag.data_origins.map((o) => (
                          <span key={o} className={`badge badge-${o.toUpperCase()}`} style={{ marginRight: 4 }}>{o}</span>
                        ))}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        )}

        {tab === "calls" && !selectedCall && (
          <div className="card">
            <div style={{ display: "flex", gap: 10, marginBottom: 14 }}>
              <input
                placeholder="Search call_id or customer_id..."
                value={callSearch}
                onChange={(e) => setCallSearch(e.target.value)}
                style={{ width: 280 }}
              />
            </div>
            {calls.length === 0 ? (
              <div className="empty-state">
                {callSearch.trim() ? "No matching calls." : "No calls ingested yet."}
              </div>
            ) : (
              <table>
                <thead>
                  <tr><th>Call ID</th><th>Agent</th><th>Tenant</th><th>Origin</th><th>State</th><th>Events</th><th>Gaps / Out-of-Order</th></tr>
                </thead>
                <tbody>
                  {calls.map((c) => (
                    <tr key={`${c.tenant_id ?? "default"}-${c.call_id}`} style={{ cursor: "pointer" }} onClick={() => void handleOpenCall(c.call_id, c.tenant_id)}>
                      <td className="mono" style={{ color: "#1d4ed8", fontWeight: 600 }}>{c.call_id}</td>
                      <td className="mono">{c.agent_id}</td>
                      <td className="mono">{c.tenant_id ?? "default"}</td>
                      <td><span className={`badge badge-${c.data_origin.toUpperCase()}`}>{c.data_origin}</span></td>
                      <td><span className={`badge badge-${c.state}`}>{c.state}</span></td>
                      <td>{c.events.length}</td>
                      <td>{c.missing_sequences.length > 0 ? `Missing: ${c.missing_sequences.join(",")}` : c.out_of_order_detected ? "Reordered" : "Clean"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        )}

        {tab === "calls" && selectedCall && (
          <div className="card">
            <button className="btn btn-secondary" onClick={() => setSelectedCall(null)} style={{ marginBottom: 14 }}>
              ← Back to Calls
            </button>
            <h3 style={{ marginTop: 0 }}>
              Call <span className="mono">{selectedCall.call.call_id}</span>{" "}
              <span className={`badge badge-${selectedCall.call.data_origin.toUpperCase()}`}>{selectedCall.call.data_origin}</span>
            </h3>
            <p style={{ fontSize: 13, color: "var(--muted)" }}>
              Authoritative State: <span className="mono">{JSON.stringify(selectedCall.call.authoritative_state)}</span>
            </p>
            <h4>Chronological Timeline</h4>
            <table>
              <thead>
                <tr><th>Seq</th><th>Speaker</th><th>Type</th><th>Content / Tool Result</th><th>ASR Conf</th></tr>
              </thead>
              <tbody>
                {selectedCall.call.events.map((ev) => (
                  <tr key={ev.event_id}>
                    <td className="mono">{ev.sequence_number}</td>
                    <td><strong>{ev.speaker}</strong></td>
                    <td className="mono">{ev.event_type}</td>
                    <td>
                      {ev.text || (ev.tool_result ? `${ev.tool_result.tool_name}: ${ev.tool_result.status} ${JSON.stringify(ev.tool_result.payload)}` : "—")}
                    </td>
                    <td className="mono">{ev.asr_confidence != null ? ev.asr_confidence.toFixed(2) : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <h4 style={{ marginTop: 20 }}>Findings ({selectedCall.findings.length})</h4>
            {selectedCall.findings.length === 0 ? (
              <div className="empty-state">No violations or uncertain events detected for this call.</div>
            ) : (
              <table>
                <thead>
                  <tr><th>Finding ID</th><th>Policy</th><th>Outcome</th><th>Severity</th><th>Explanation</th></tr>
                </thead>
                <tbody>
                  {selectedCall.findings.map((f) => (
                    <tr key={f.finding_id} style={{ cursor: "pointer" }} onClick={() => { setTab("violations"); void handleOpenFinding(f.finding_id); }}>
                      <td className="mono">{f.finding_id}</td>
                      <td className="mono">{f.policy_id} v{f.policy_version}</td>
                      <td><span className={`badge badge-${f.outcome}`}>{f.outcome}</span></td>
                      <td><span className={`badge badge-${f.severity}`}>{f.severity}</span></td>
                      <td>{f.explanation}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        )}

        {tab === "violations" && !selectedFinding && (
          <div className="card">
            <div style={{ display: "flex", gap: 10, marginBottom: 14, flexWrap: "wrap" }}>
              <select value={severityFilter} onChange={(e) => setSeverityFilter(e.target.value)}>
                <option value="">All Severities</option>
                <option value="CRITICAL">CRITICAL</option>
                <option value="HIGH">HIGH</option>
                <option value="MEDIUM">MEDIUM</option>
                <option value="LOW">LOW</option>
              </select>
              <select value={outcomeFilter} onChange={(e) => setOutcomeFilter(e.target.value)}>
                <option value="">All Outcomes</option>
                <option value="VIOLATION">VIOLATION</option>
                <option value="UNCERTAIN">UNCERTAIN</option>
                <option value="NEEDS_REVIEW">NEEDS_REVIEW</option>
                <option value="PROCESSING_ERROR">PROCESSING_ERROR</option>
              </select>
            </div>
            {findings.length === 0 ? (
              <div className="empty-state">No findings match the current filter.</div>
            ) : (
              <table>
                <thead>
                  <tr><th>Finding</th><th>Call ID</th><th>Policy</th><th>Outcome</th><th>Severity</th><th>Method</th><th>Review Status</th></tr>
                </thead>
                <tbody>
                  {findings.map((f) => (
                    <tr key={f.finding_id} style={{ cursor: "pointer" }} onClick={() => void handleOpenFinding(f.finding_id)}>
                      <td className="mono" style={{ color: "#1d4ed8", fontWeight: 600 }}>{f.finding_id}</td>
                      <td className="mono">{f.call_id}</td>
                      <td className="mono">{f.policy_id} v{f.policy_version}</td>
                      <td><span className={`badge badge-${f.outcome}`}>{f.outcome}</span></td>
                      <td><span className={`badge badge-${f.severity}`}>{f.severity}</span></td>
                      <td>{f.detection_method}</td>
                      <td>{f.review_status}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        )}

        {tab === "violations" && selectedFinding && (
          <div className="card">
            <button className="btn btn-secondary" onClick={() => setSelectedFinding(null)} style={{ marginBottom: 14 }}>
              ← Back to Findings
            </button>
            <h3 style={{ marginTop: 0 }}>
              Finding <span className="mono">{selectedFinding.finding.finding_id}</span>{" "}
              <span className={`badge badge-${selectedFinding.finding.outcome}`}>{selectedFinding.finding.outcome}</span>{" "}
              <span className={`badge badge-${selectedFinding.finding.severity}`}>{selectedFinding.finding.severity}</span>
            </h3>
            <p><strong>Policy:</strong> <span className="mono">{selectedFinding.finding.policy_id} v{selectedFinding.finding.policy_version}</span> ({selectedFinding.finding.invariant_id ?? "—"})</p>
            <p><strong>Explanation:</strong> {selectedFinding.finding.explanation}</p>
            <p><strong>Recommended Action:</strong> {selectedFinding.finding.recommended_action}</p>
            {selectedFinding.finding.confidence_note && <p><strong>Note:</strong> {selectedFinding.finding.confidence_note}</p>}
            <h4>Evidence Spans</h4>
            <ul>
              {selectedFinding.finding.evidence.map((ev) => (
                <li key={ev.event_id} className="mono">
                  [{ev.event_id} | seq {ev.sequence_number} | {ev.speaker}]: "{ev.excerpt}"
                </li>
              ))}
            </ul>
            <div style={{ display: "flex", gap: 8, marginTop: 16 }}>
              <button className="btn" onClick={() => void handleReviewFinding(selectedFinding.finding.finding_id, "CONFIRMED_VIOLATION")}>
                Confirm Violation
              </button>
              <button className="btn btn-secondary" onClick={() => void handleReviewFinding(selectedFinding.finding.finding_id, "FALSE_POSITIVE")}>
                Mark False Positive
              </button>
              <button className="btn btn-secondary" onClick={() => void handleReviewFinding(selectedFinding.finding.finding_id, "DISMISSED")}>
                Dismiss
              </button>
            </div>
            <h4 style={{ marginTop: 20 }}>Finding Audit Trail</h4>
            <table>
              <thead><tr><th>Time</th><th>Action</th><th>Actor</th><th>Outcome</th></tr></thead>
              <tbody>
                {selectedFinding.audit_trail.map((a) => (
                  <tr key={a.audit_id}>
                    <td className="mono">{a.timestamp}</td>
                    <td className="mono">{a.action}</td>
                    <td>{a.actor}</td>
                    <td>{a.outcome ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {tab === "policies" && (() => {
          const latestVersionByPolicy: Record<string, number> = {};
          for (const pol of policies) {
            latestVersionByPolicy[pol.policy_id] = Math.max(
              latestVersionByPolicy[pol.policy_id] ?? 0,
              pol.version
            );
          }
          return (
            <div className="card">
              <table>
                <thead>
                  <tr>
                    <th>Policy ID</th>
                    <th>Version</th>
                    <th>Name</th>
                    <th>Agent Types</th>
                    <th>Rule Type</th>
                    <th>Severity</th>
                    <th>Status</th>
                    <th>Action</th>
                  </tr>
                </thead>
                <tbody>
                  {policies.map((p) => {
                    const isLatest = p.version === latestVersionByPolicy[p.policy_id];
                    return (
                      <tr key={`${p.policy_id}-v${p.version}`}>
                        <td className="mono">{p.policy_id}</td>
                        <td className="mono">v{p.version}</td>
                        <td>
                          <strong>{p.name}</strong>
                          <div style={{ fontSize: 12, color: "var(--muted)" }}>{p.description}</div>
                        </td>
                        <td className="mono" style={{ fontSize: 12 }}>
                          {p.applicable_agent_types && p.applicable_agent_types.length > 0
                            ? p.applicable_agent_types.join(", ")
                            : "All (Global)"}
                        </td>
                        <td className="mono">{p.rule_type}</td>
                        <td><span className={`badge badge-${p.severity}`}>{p.severity}</span></td>
                        <td>{p.enabled ? "Enabled" : "Disabled"}</td>
                        <td>
                          {isLatest ? (
                            <button className="btn btn-secondary" disabled={loading} onClick={() => void handleTogglePolicy(p)}>
                              {p.enabled ? "Disable (New Ver)" : "Enable (New Ver)"}
                            </button>
                          ) : (
                            <span style={{ fontSize: 12, color: "var(--muted)" }}>Historical</span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          );
        })()}

        {tab === "inline" && (
          <div className="card">
            <div className="banner-sim">
              <strong>Inline Pre-Response Gate Simulation:</strong> Tests synchronous verification before response delivery. Fail-safe policy blocks or escalates on violation/timeout.
            </div>
            <div style={{ display: "grid", gap: 12, maxWidth: 680 }}>
              <label>
                Call ID: <input value={inlineCallId} onChange={(e) => setInlineCallId(e.target.value)} style={{ width: "100%" }} />
              </label>
              <label>
                Authoritative Loan Status:
                <select value={inlineLoanStatus} onChange={(e) => setInlineLoanStatus(e.target.value)} style={{ width: "100%" }}>
                  <option value="PENDING">PENDING</option>
                  <option value="APPROVED">APPROVED</option>
                  <option value="REJECTED">REJECTED</option>
                </select>
              </label>
              <label>
                Fail-Safe Action:
                <select value={inlineFailSafe} onChange={(e) => setInlineFailSafe(e.target.value)} style={{ width: "100%" }}>
                  <option value="block">BLOCK</option>
                  <option value="fallback">FALLBACK</option>
                  <option value="escalate">ESCALATE</option>
                </select>
              </label>
              <label>
                Proposed Agent Utterance:
                <textarea rows={3} value={inlineText} onChange={(e) => setInlineText(e.target.value)} style={{ width: "100%" }} />
              </label>
              <div>
                <button className="btn" onClick={() => void handleInlineTest()} disabled={loading}>
                  Run Synchronous Safety Check
                </button>
              </div>
            </div>
            {inlineResult && (
              <pre className="mono" style={{ background: "#0f172a", color: "#e2e8f0", padding: 14, borderRadius: 8, marginTop: 16, overflowX: "auto" }}>
                {JSON.stringify(inlineResult, null, 2)}
              </pre>
            )}
          </div>
        )}

        {tab === "analytics" && (
          <div className="card">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
              <div>
                <h3 style={{ margin: 0 }}>Held-Out Labeled Dataset Evaluation</h3>
                <p style={{ margin: "4px 0 0", fontSize: 13, color: "var(--muted)" }}>
                  Measures actual precision, recall, F1, and confusion matrix on the 12-category synthetic evaluation set.
                </p>
              </div>
              <button className="btn" onClick={() => void handleRunEval()} disabled={loading}>
                Run Evaluation
              </button>
            </div>
            {evalResult ? (
              <pre className="mono" style={{ background: "#0f172a", color: "#e2e8f0", padding: 14, borderRadius: 8, overflowX: "auto" }}>
                {JSON.stringify(evalResult, null, 2)}
              </pre>
            ) : (
              <div className="empty-state">Click "Run Evaluation" to compute precision, recall, and F1 on held-out data.</div>
            )}
          </div>
        )}

        {tab === "benchmarks" && (
          <div className="card">
            <div style={{ display: "flex", gap: 12, flexWrap: "wrap", alignItems: "flex-end", marginBottom: 16 }}>
              <label>
                Calls<br />
                <input type="number" value={benchCalls} onChange={(e) => setBenchCalls(Number(e.target.value))} style={{ width: 110 }} />
              </label>
              <label>
                Turns / Call<br />
                <input type="number" value={benchTurns} onChange={(e) => setBenchTurns(Number(e.target.value))} style={{ width: 110 }} />
              </label>
              <label>
                Concurrency<br />
                <input type="number" value={benchConc} onChange={(e) => setBenchConc(Number(e.target.value))} style={{ width: 110 }} />
              </label>
              <button className="btn" onClick={() => void handleRunBench()} disabled={loading}>
                Run Load Benchmark
              </button>
            </div>
            {benchRuns.length === 0 ? (
              <div className="empty-state">No benchmark runs recorded yet. Configure workload and click "Run Load Benchmark".</div>
            ) : (
              <pre className="mono" style={{ background: "#0f172a", color: "#e2e8f0", padding: 14, borderRadius: 8, overflowX: "auto" }}>
                {JSON.stringify(benchRuns[0], null, 2)}
              </pre>
            )}
          </div>
        )}

        {tab === "health" && (
          <div className="grid-2">
            <div className="card">
              <h3 style={{ marginTop: 0 }}>Runtime Pipeline Metrics</h3>
              <pre className="mono" style={{ background: "#f8fafc", padding: 12, borderRadius: 8, overflowX: "auto" }}>
                {JSON.stringify(health, null, 2)}
              </pre>
              <h4>Quarantined Events ({quarantine.length})</h4>
              {quarantine.length === 0 ? (
                <div style={{ fontSize: 13, color: "var(--muted)" }}>No quarantined events.</div>
              ) : (
                <pre className="mono" style={{ background: "#fef2f2", padding: 10, borderRadius: 8, overflowX: "auto" }}>
                  {JSON.stringify(quarantine.slice(0, 5), null, 2)}
                </pre>
              )}
            </div>
            <div className="card">
              <h3 style={{ marginTop: 0 }}>Append-Only Audit Trail (Latest 25)</h3>
              <table>
                <thead><tr><th>Action</th><th>Entity</th><th>Outcome</th><th>Time</th></tr></thead>
                <tbody>
                  {auditLogs.slice(0, 25).map((a) => (
                    <tr key={a.audit_id}>
                      <td className="mono">{a.action}</td>
                      <td className="mono">{a.entity_type}:{a.entity_id}</td>
                      <td>{a.outcome ?? "—"}</td>
                      <td className="mono">{a.timestamp}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
