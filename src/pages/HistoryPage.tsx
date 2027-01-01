import React, { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ArrowRight, Archive } from "lucide-react";
import { ApiError, apiRequest } from "../api";
import { type Criterion, type ScoreResult } from "../decisionState";

function formatSavedDate(raw: string | null | undefined): string {
  if (!raw) return "";
  const parsed = new Date(raw);
  if (Number.isNaN(parsed.getTime())) return raw;
  return new Intl.DateTimeFormat(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
  }).format(parsed);
}

export function HistoryPage({
  isDirty,
  onLoadSaved,
}: {
  isDirty: boolean;
  onLoadSaved: (payload: {
    decision_id: string;
    title: string;
    description: string;
    options: string[];
    criteria: Criterion[];
    values: Record<string, Record<string, number | string>>;
    weights: Record<string, number>;
    revision: string;
    created_at: string | null;
    updated_at: string | null;
    saved_at: string | null;
    historicalResult: ScoreResult | null;
  }) => void;
}) {
  const navigate = useNavigate();
  const [decisions, setDecisions] = useState<any[]>([]);
  const [corruptFiles, setCorruptFiles] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [openingId, setOpeningId] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    apiRequest<{ decisions: any[]; corrupt_files?: string[] }>("/api/history", { signal: controller.signal })
      .then((result) => {
        setDecisions(result.decisions);
        setCorruptFiles(result.corrupt_files || []);
      })
      .catch((err) => {
        if (err instanceof ApiError && err.code === "aborted") return;
        setError(err instanceof Error ? err.message : "Could not load decision history.");
      })
      .finally(() => setLoading(false));
    return () => controller.abort();
  }, []);

  const openSaved = async (decisionId: string, destination: "/workspace" | "/results") => {
    if (isDirty) {
      const ok = window.confirm(
        "Your Workspace has unsaved changes. Opening this saved decision will replace the current draft. Continue?",
      );
      if (!ok) return;
    }
    setError("");
    setOpeningId(decisionId);
    try {
      const data = await apiRequest<{
        decision_id: string;
        title: string;
        description: string;
        saved_at: string | null;
        created_at: string | null;
        updated_at: string | null;
        revision: string;
        decision: {
          options: string[];
          criteria: Criterion[];
          values: Record<string, Record<string, number | string>>;
          weights: Record<string, number>;
        };
        historical_result: ScoreResult | null;
      }>(`/api/decisions/${encodeURIComponent(decisionId)}`);
      onLoadSaved({
        decision_id: data.decision_id,
        title: data.title,
        description: data.description,
        options: data.decision.options || [],
        criteria: data.decision.criteria || [],
        values: data.decision.values || {},
        weights: data.decision.weights || {},
        revision: data.revision,
        created_at: data.created_at,
        updated_at: data.updated_at,
        saved_at: data.saved_at,
        historicalResult: data.historical_result,
      });
      navigate(destination);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not open saved decision.");
    } finally {
      setOpeningId(null);
    }
  };

  return (
    <div className="history-page">
      <header className="workspace-header">
        <div>
          <p className="eyebrow">Archive</p>
          <h1>Decision history</h1>
        </div>
      </header>
      {error && <div className="error-line" role="alert">{error}</div>}
      {corruptFiles.length > 0 && (
        <div className="status-banner is-warn" role="status">
          {corruptFiles.length} saved file{corruptFiles.length === 1 ? "" : "s"} could not be read and{" "}
          {corruptFiles.length === 1 ? "was" : "were"} skipped ({corruptFiles.join(", ")}). Valid decisions are shown below.
        </div>
      )}
      {loading ? (
        <div className="empty-state-line">Scanning local decision archive…</div>
      ) : decisions.length === 0 ? (
        <div className="history-empty">
          <Archive size={36} />
          <h2>No saved decisions</h2>
          <p>Completed, approved decisions will appear here.</p>
          <Link className="continue-control" to="/workspace">Create a decision <ArrowRight size={16} /></Link>
        </div>
      ) : (
        <div className="history-list">
          {decisions.map((item, index) => {
            const leader = item.record?.result?.ranking?.[0];
            const hasResult = Boolean(item.record?.result?.ranking?.length);
            const busy = openingId === item.decision_id;
            return (
              <article key={item.decision_id} className="history-card">
                <div className="cartridge-label">
                  <span className="archive-index" aria-hidden="true">{String(index + 1).padStart(2, "0")}</span>
                  <p>
                    {item.status ? item.status.charAt(0).toUpperCase() + item.status.slice(1) : ""}
                    {item.updated_at
                      ? ` · ${formatSavedDate(item.updated_at)}`
                      : item.saved_at
                        ? ` · ${formatSavedDate(item.saved_at)}`
                        : ""}
                  </p>
                  <h2>{item.title}</h2>
                </div>
                <span className="history-winner crt">
                  {leader?.option || "No result"}
                  {typeof leader?.total === "number" && <b>{leader.total.toFixed(2)}</b>}
                </span>
                <div className="history-actions">
                  {hasResult && (
                    <button
                      type="button"
                      className="workspace-utility-btn"
                      disabled={busy}
                      onClick={() => void openSaved(item.decision_id, "/results")}
                    >
                      View results
                    </button>
                  )}
                  <button
                    type="button"
                    className="workspace-utility-btn"
                    disabled={busy}
                    onClick={() => void openSaved(item.decision_id, "/workspace")}
                  >
                    {busy ? "Opening…" : "Edit in Workspace"}
                  </button>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}

