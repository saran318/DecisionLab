import React, { lazy, Suspense, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Check, Copy, ChevronDown } from "lucide-react";
import { apiRequest, ApiError } from "../api";
import { useAuth } from "../auth";
import { AdaptiveThinkingIndicator } from "../components/AdaptiveThinkingIndicator";
import {
  buildCleanPayload,
  createDecisionId,
  isDraftNonEmpty,
  type DecisionProposal,
  type Draft,
  type ScoreResult,
} from "../decisionState";

const RetroAiChat = lazy(() => import("../components/RetroAiChat"));

function getChatSessionId(userId?: string | null): string {
  const scope = userId && userId.trim() ? userId.trim() : "anonymous";
  const key =
    scope === "anonymous"
      ? "decisionlab.chatSessionId"
      : `decisionlab.chatSessionId.${scope}`;
  try {
    const existing = sessionStorage.getItem(key);
    if (existing) return existing;
    const created = createDecisionId();
    sessionStorage.setItem(key, created);
    return created;
  } catch {
    return "default";
  }
}

type ChatApprovalRequest = {
  approval_id: string;
  session_id: string;
  status: "pending" | "approved" | "rejected" | "superseded" | "expired";
  criteria: { name: string; direction: string }[];
  weights: Record<string, number>;
  shares: Record<string, number>;
};

type ChatEntry = {
  role: "user" | "assistant";
  text: string;
  approvalRequest?: ChatApprovalRequest;
  approvalState?: "pending" | "approved" | "rejected" | "superseded" | "expired";
  approvalError?: string;
  decisionProposal?: DecisionProposal;
  proposalState?: "pending" | "applied" | "dismissed" | "stale";
};

export function AssistantPage({
  service,
  onServiceChange,
  draft,
  scoreResult,
  scoringKey,
  isApproved,
  isResultsOutdated,
  onApplyProposal,
}: {
  onServiceChange: (next: "configured" | "offline") => void;
  service: "local" | "checking" | "configured" | "offline" | "unconfigured";
  draft: Draft;
  scoreResult: ScoreResult | null;
  scoringKey: string;
  isApproved: boolean;
  isResultsOutdated: boolean;
  onApplyProposal: (proposal: DecisionProposal, mode: "replace" | "merge") => void;
}) {
  const navigate = useNavigate();
  const [chatState, setChatState] = useState<"idle" | "connected" | "error">("idle");
  const [sessionOpen, setSessionOpen] = useState(false);
  const [usagePending, setUsagePending] = useState(true);
  const [messages, setMessages] = useState<ChatEntry[]>([]);
  const [copiedMcp, setCopiedMcp] = useState(false);
  const [submittingApprovalId, setSubmittingApprovalId] = useState<string | null>(null);
  const [thinkingState, setThinkingState] = useState<{
    id: number;
    prompt: string;
  } | null>(null);
  const thinkingSeqRef = useRef(0);
  const activeAbortRef = useRef<AbortController | null>(null);
  const mountedRef = useRef(true);
  const scoringKeyRef = React.useRef(scoringKey);
  scoringKeyRef.current = scoringKey;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      activeAbortRef.current?.abort();
      activeAbortRef.current = null;
    };
  }, []);

  const { user } = useAuth();
  const [sessionId] = useState<string>(() => getChatSessionId(user?.user_id));
  const [usage, setUsage] = useState<{
    daily_limit: number;
    messages_used: number;
    messages_remaining: number;
    reset_at: string;
    max_message_chars: number;
    ai_available: boolean;
  } | null>(null);

  useEffect(() => {
    let active = true;
    apiRequest<{
      daily_limit: number;
      messages_used: number;
      messages_remaining: number;
      reset_at: string;
      max_message_chars: number;
      ai_available: boolean;
    }>(`/api/chat/usage?session_id=${encodeURIComponent(sessionId)}`)
      .then((data) => {
        if (active && typeof data?.daily_limit === "number") {
          setUsage(data);
        }
      })
      .catch(() => { /* Usage can be unavailable while the workspace is usable. */ })
      .finally(() => { if (active) setUsagePending(false); });
    return () => {
      active = false;
    };
  }, [sessionId]);

  const activeOptions = draft.options.map((o) => o.trim()).filter(Boolean);
  const activeCriteria = draft.criteria.map((c) => c.name.trim()).filter(Boolean);
  const subject = draft.title.trim() || "this decision";
  const topWinner = scoreResult?.ranking.find((r) => r.rank === 1)?.option;

  const placeholder = activeOptions.length >= 2
    ? `Compare ${activeOptions.slice(0, 3).join(", ")} on ${activeCriteria.slice(0, 2).join(" and ") || "my criteria"}`
    : "Type your decision";

  const suggestions = [
    topWinner ? `Why ${topWinner} won` : "Pick weights",
    "Check inputs",
    "Flip points",
    "Trade-offs",
  ];

  const mcpConfigSnippet = JSON.stringify(
    {
      mcpServers: {
        decisionlab: {
          command: "python",
          args: ["-m", "backend.server.mcp_server"],
        },
      },
    },
    null,
    2,
  );

  const copyMcpConfig = async () => {
    try {
      await navigator.clipboard.writeText(mcpConfigSnippet);
      setCopiedMcp(true);
      setTimeout(() => setCopiedMcp(false), 2000);
    } catch {
      // Ignore clipboard errors in restricted contexts.
    }
  };

  const handleRetroSubmit = async (text: string, info: { model: string }) => {
    const clean = buildCleanPayload(draft);
    const requestKey = scoringKeyRef.current;
    const decisionContext = {
      decision_id: clean.decision_id,
      title: clean.title,
      description: clean.description,
      revision: requestKey.slice(0, 32),
      mode: info.model,
      options: clean.options,
      criteria: clean.criteria,
      values: clean.values,
      weights: clean.weights,
      validation_status:
        clean.options.length > 0 && clean.criteria.length > 0 ? "partial_or_ready" : "incomplete",
      approval_status: isApproved ? "approved" : "none",
      has_current_score: Boolean(scoreResult && !isResultsOutdated),
    };
    setMessages((current) => [...current, { role: "user", text }]);
    activeAbortRef.current?.abort();
    const controller = new AbortController();
    activeAbortRef.current = controller;
    thinkingSeqRef.current += 1;
    const reqId = thinkingSeqRef.current;
    setThinkingState({ id: reqId, prompt: text });
    try {
      const response = await apiRequest<{
        ok: boolean;
        reply: string;
        awaiting_approval?: boolean;
        approval_request?: ChatApprovalRequest | null;
        decision_proposal?: DecisionProposal | null;
        usage?: {
          daily_limit: number;
          messages_used: number;
          messages_remaining: number;
          reset_at: string;
          max_message_chars: number;
          ai_available: boolean;
        };
      }>("/api/chat", {
        method: "POST",
        signal: controller.signal,
        body: JSON.stringify({
          message: text,
          session_id: sessionId,
          decision_context: decisionContext,
        }),
      });
      if (!mountedRef.current) return;
      onServiceChange("configured");
      setChatState("connected");
      if (response.usage && typeof response.usage.daily_limit === "number") {
        setUsage(response.usage);
      }
      const isStaleResponse = scoringKeyRef.current !== requestKey;
      setMessages((current) => {
        const updated = current.map((entry) =>
          entry.approvalState === "pending"
            ? { ...entry, approvalState: "superseded" as const }
            : entry,
        );
        return [
          ...updated,
          {
            role: "assistant",
            text: response.reply,
            approvalRequest:
              !isStaleResponse && response.awaiting_approval && response.approval_request
                ? response.approval_request
                : undefined,
            approvalState:
              !isStaleResponse && response.awaiting_approval && response.approval_request
                ? "pending"
                : undefined,
            decisionProposal: response.decision_proposal || undefined,
            proposalState: response.decision_proposal
              ? isStaleResponse
                ? "stale"
                : "pending"
              : undefined,
          },
        ];
      });
    } catch (err) {
      if (!mountedRef.current) return;
      if (err instanceof ApiError && err.code === "aborted") {
        return;
      }
      if (err instanceof ApiError && err.status === null) onServiceChange("offline");
      setChatState("error");
      setMessages((current) => [
        ...current,
        { role: "assistant", text: err instanceof Error ? err.message : "The assistant is unavailable." },
      ]);
    } finally {
      if (mountedRef.current && thinkingSeqRef.current === reqId) {
        setThinkingState(null);
      }
      if (activeAbortRef.current === controller) {
        activeAbortRef.current = null;
      }
    }
  };

  const applyProposal = (messageIndex: number, proposal: DecisionProposal, goToWorkspace: boolean) => {
    const hasExisting = isDraftNonEmpty(draft);
    let mode: "replace" | "merge" = "replace";
    if (hasExisting) {
      const confirmed = window.confirm(
        "Workspace already contains decision data. Click OK to replace it with this AI proposal (weights will NOT be auto-approved), or Cancel to keep your current draft.",
      );
      if (!confirmed) return;
      mode = "replace";
    }
    onApplyProposal(proposal, mode);
    setMessages((current) =>
      current.map((entry, idx) =>
        idx === messageIndex ? { ...entry, proposalState: "applied" } : entry,
      ),
    );
    if (goToWorkspace) {
      navigate("/workspace");
    }
  };

  const dismissProposal = (messageIndex: number) => {
    setMessages((current) =>
      current.map((entry, idx) =>
        idx === messageIndex ? { ...entry, proposalState: "dismissed" } : entry,
      ),
    );
  };

  const handleApprovalAction = async (
    messageIndex: number,
    approvalId: string,
    action: "approve" | "reject",
  ) => {
    if (submittingApprovalId) return;
    setSubmittingApprovalId(approvalId);
    activeAbortRef.current?.abort();
    const controller = new AbortController();
    activeAbortRef.current = controller;
    thinkingSeqRef.current += 1;
    const reqId = thinkingSeqRef.current;
    setThinkingState({
      id: reqId,
      prompt: action === "approve" ? "approve weights score options" : "reject weights",
    });
    setMessages((current) =>
      current.map((entry, idx) => (idx === messageIndex ? { ...entry, approvalError: undefined } : entry)),
    );
    try {
      const response = await apiRequest<{
        ok: boolean;
        status: "approved" | "rejected";
        reply: string;
        awaiting_approval?: boolean;
        approval_request?: ChatApprovalRequest | null;
      }>("/api/chat/approve", {
        method: "POST",
        signal: controller.signal,
        body: JSON.stringify({ session_id: sessionId, approval_id: approvalId, action }),
      });
      if (!mountedRef.current) return;
      setMessages((current) => {
        const updated = current.map((entry, idx) =>
          idx === messageIndex
            ? { ...entry, approvalState: response.status, approvalError: undefined }
            : entry,
        );
        return [
          ...updated,
          {
            role: "assistant",
            text: response.reply,
            approvalRequest: response.awaiting_approval && response.approval_request ? response.approval_request : undefined,
            approvalState: response.awaiting_approval && response.approval_request ? "pending" : undefined,
          },
        ];
      });
    } catch (err) {
      if (!mountedRef.current) return;
      if (err instanceof ApiError && err.code === "aborted") {
        return;
      }
      const messageText = err instanceof Error ? err.message : "Could not process approval.";
      const isExpired = /expired/i.test(messageText);
      const isStale = /already|stale|not found|superseded/i.test(messageText);
      setMessages((current) =>
        current.map((entry, idx) =>
          idx === messageIndex
            ? {
                ...entry,
                approvalState: isExpired ? "expired" : isStale ? "superseded" : entry.approvalState,
                approvalError: messageText,
              }
            : entry,
        ),
      );
    } finally {
      if (mountedRef.current) {
        setSubmittingApprovalId(null);
        if (thinkingSeqRef.current === reqId) {
          setThinkingState(null);
        }
      }
      if (activeAbortRef.current === controller) {
        activeAbortRef.current = null;
      }
    }
  };

  const harness = service === "offline" ? "Service unavailable"
    : service === "unconfigured" ? "AI not configured"
    : chatState === "error" ? "Chat request failed"
    : chatState === "connected" ? "Harness connected"
    : service === "configured" ? "Harness configured"
    : "Checking service";
  const ready = service === "configured" && chatState !== "error";
  const usagePercent = usage && usage.daily_limit > 0
    ? Math.min(100, Math.max(0, (usage.messages_used / usage.daily_limit) * 100)) : 0;

  return (
    <div className="assistant-page">
      <div className="conversation">
        <section className="chat-shell" aria-label="Decision assistant">
          <Suspense fallback={<div className="chart-loading">Loading terminal…</div>}>
            <RetroAiChat
              context={activeOptions.length ? `Active model: ${subject} (${activeOptions.join(", ")})` : ""}
              placeholder={placeholder}
              suggestions={suggestions}
              models={["Check", "Score", "Flip"]}
              busy={Boolean(thinkingState)}
              onSubmit={handleRetroSubmit}
            >
              {(messages.length > 0 || thinkingState) && (
                <div className="chat-history">
                  {messages.map((item, index) => {
                    const req = item.approvalRequest;
                    const state = item.approvalState || "pending";
                    const isPending = state === "pending";
                    const isBusy = req ? submittingApprovalId === req.approval_id : false;
                    const shareEntries = req ? Object.entries(req.weights) : [];
                    const totalShare = req
                      ? shareEntries.reduce((acc, [name]) => acc + Number(req.shares?.[name] ?? 0), 0)
                      : 0;

                    return (
                      <div className={`chat-line ${item.role}`} key={index}>
                        <div className="transcript-line">
                          <span>{item.role === "user" ? "YOU" : "DL-1"}</span>
                          <span aria-hidden="true">&gt;</span><div>{item.text}</div>
                        </div>
                        {item.decisionProposal && (
                          <div
                            className={`chat-proposal-card is-${item.proposalState || "pending"}`}
                            role="region"
                            aria-label="Structured decision proposal"
                          >
                            <div className="chat-approval-head">
                              <span>AI DECISION PROPOSAL</span>
                              <span className="chat-approval-badge">
                                {(item.proposalState || "pending").toUpperCase()}
                              </span>
                            </div>
                            <div className="chat-proposal-body">
                              <p>
                                <strong>Options:</strong>{" "}
                                {item.decisionProposal.options.join(", ") || "None yet"}
                              </p>
                              <p>
                                <strong>Criteria:</strong>{" "}
                                {item.decisionProposal.criteria
                                  .map((c) => `${c.name} (${c.direction === "lower_is_better" ? "↓" : "↑"})`)
                                  .join(", ") || "None yet"}
                              </p>
                              {Object.keys(item.decisionProposal.suggested_weights || {}).length > 0 && (
                                <p>
                                  <strong>AI-suggested weights:</strong>{" "}
                                  {Object.entries(item.decisionProposal.suggested_weights)
                                    .map(([k, v]) => `${k}: ${v}`)
                                    .join(", ")}
                                </p>
                              )}
                              {item.decisionProposal.missing.length > 0 && (
                                <p className="chat-proposal-missing">
                                  <strong>Missing:</strong> {item.decisionProposal.missing.slice(0, 5).join(", ")}
                                </p>
                              )}
                            </div>
                            <div className="chat-approval-actions">
                              <button
                                type="button"
                                className="continue-control chat-approve-btn"
                                disabled={item.proposalState !== "pending"}
                                onClick={() => applyProposal(index, item.decisionProposal!, false)}
                              >
                                Apply to Workspace
                              </button>
                              <button
                                type="button"
                                className="workspace-utility-btn chat-reject-btn"
                                disabled={item.proposalState !== "pending"}
                                onClick={() => applyProposal(index, item.decisionProposal!, true)}
                              >
                                Review in Workspace
                              </button>
                              <button
                                type="button"
                                className="workspace-utility-btn chat-reject-btn"
                                disabled={item.proposalState !== "pending"}
                                onClick={() => dismissProposal(index)}
                              >
                                Dismiss
                              </button>
                            </div>
                          </div>
                        )}
                        {req && (
                          <div
                            className={`chat-approval-card is-${state}`}
                            role="region"
                            aria-label="Weight approval required"
                          >
                            <div className="chat-approval-head">
                              <span>WEIGHT APPROVAL REQUIRED</span>
                              <span className="chat-approval-badge">{state.toUpperCase()}</span>
                            </div>
                            <div className="chat-approval-rows">
                              {shareEntries.map(([name, weight]) => {
                                const share = Number(req.shares?.[name] ?? 0).toFixed(1);
                                return (
                                  <div className="chat-approval-row" key={name}>
                                    <span className="chat-approval-name">{name}</span>
                                    <span className="chat-approval-raw">{Number(weight).toFixed(1)} / 10</span>
                                    <strong className="chat-approval-pct">{share}%</strong>
                                  </div>
                                );
                              })}
                              <div className="chat-approval-row is-total">
                                <span className="chat-approval-name">Total</span>
                                <span className="chat-approval-raw" />
                                <strong className="chat-approval-pct">{totalShare.toFixed(1)}%</strong>
                              </div>
                            </div>
                            {item.approvalError && (
                              <div className="chat-approval-error" role="alert">
                                {item.approvalError}
                              </div>
                            )}
                            <div className="chat-approval-actions">
                              <button
                                type="button"
                                className="continue-control chat-approve-btn"
                                disabled={!isPending || isBusy}
                                onClick={() => void handleApprovalAction(index, req.approval_id, "approve")}
                              >
                                {isBusy ? "Submitting…" : "APPROVE WEIGHTS"}
                              </button>
                              <button
                                type="button"
                                className="workspace-utility-btn chat-reject-btn"
                                disabled={!isPending || isBusy}
                                onClick={() => void handleApprovalAction(index, req.approval_id, "reject")}
                              >
                                REJECT
                              </button>
                            </div>
                          </div>
                        )}
                      </div>
                    );
                  })}
                  {thinkingState && (
                    <div className="chat-line assistant adaptive-thinking-slot" key={`thinking-${thinkingState.id}`}>
                      <AdaptiveThinkingIndicator
                        active
                        context={{
                          prompt: thinkingState.prompt,
                          title: draft.title,
                          description: draft.description,
                          options: activeOptions,
                          criteria: activeCriteria,
                        }}
                      />
                    </div>
                  )}
                </div>
              )}
            </RetroAiChat>
          </Suspense>
        </section>
        <aside className="conversation-context" aria-label="Session status">
          <h2>Session status</h2>
          <button type="button" className="session-toggle" aria-label="Session status" aria-expanded={sessionOpen}
            aria-controls="session-details" onClick={() => setSessionOpen((open) => !open)}>
            <span className={`indicator ${ready ? "" : "is-warning"}`}>Session status</span>
            <small>{ready && usage ? `${usage.messages_remaining} left` : !ready ? harness : ""}</small>
            <ChevronDown size={17} aria-hidden="true" />
          </button>
          <div id="session-details" className="session-details">
            <div className="session-lights">
              <span className={`indicator ${ready ? "" : "is-warning"}`}>{harness}</span>
              <span className="indicator">Approval enforced</span>
            </div>
            <section className="ai-usage-panel crt" aria-label="AI usage status">
              <h3>AI usage</h3>
              {usage ? (
                <>
                  <strong>{usage.messages_used} / {usage.daily_limit}</strong>
                  <div className="result-meter" aria-hidden="true"><span style={{ width: `${usagePercent}%` }} /></div>
                  <small>
                    {usage.messages_remaining} remaining today
                    {!usage.ai_available && usage.reset_at
                      ? ` · resets ${new Date(usage.reset_at).toLocaleTimeString()}` : ""}
                  </small>
                </>
              ) : <small>{usagePending ? "Checking usage…" : "Usage unavailable"}</small>}
            </section>
            <details className="mcp-guide">
              <summary>Connect via MCP</summary>
              <p className="mcp-guide-desc">
                Use DecisionLab’s calculator inside Claude Desktop, Cursor, or Antigravity:
              </p>
              <ol className="mcp-rules">
                <li>Add this server to your AI client’s MCP config (run from the DecisionLab folder):</li>
              </ol>
              <pre className="mcp-code">{mcpConfigSnippet}</pre>
              <button type="button" className="workspace-utility-btn mcp-copy-btn" onClick={copyMcpConfig}>
                {copiedMcp ? <Check size={14} /> : <Copy size={14} />}
                {copiedMcp ? "Copied config" : "Copy MCP config"}
              </button>
              <ol className="mcp-rules" start={2}>
                <li>Restart or reload your AI client so it discovers <code>check_inputs</code>, <code>score_options</code>, and <code>find_flip_points</code>.</li>
                <li>Rules: every value must be <code>&gt; 0</code>, weights stay in <code>0–10</code> (at least one <code>&gt; 0</code>), and always review weights before scoring.</li>
              </ol>
            </details>
            <div className="grille" aria-hidden="true" />
          </div>
        </aside>
      </div>
    </div>
  );
}

