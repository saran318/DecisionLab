import React, { lazy, Suspense, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ArrowRight, Check } from "lucide-react";
import { ApiError, apiRequest } from "../api";
import { ErrorBoundary } from "../components/ErrorBoundary";
import { WhatIfPlayground } from "../components/WhatIfPlayground";
import { buildCleanPayload, type Draft, type FlipPoint, type ScoreResult } from "../decisionState";

const ScoreChart = lazy(() => import("../ScoreChart"));

export function ResultsPage({
  draft,
  scoreResult,
  flipPoints,
  isHistorical,
  isResultsOutdated,
  isApproved,
  savedSnapshot,
  onSaved,
}: {
  draft: Draft;
  scoreResult: ScoreResult | null;
  flipPoints: FlipPoint[];
  isHistorical: boolean;
  isResultsOutdated: boolean;
  isApproved: boolean;
  savedSnapshot: { decision_id: string; revision: string; created_at: string | null; updated_at: string | null; saved_at: string | null } | null;
  onSaved: (decision_id: string, revision: string, created_at: string, updated_at: string) => void;
}) {
  const navigate = useNavigate();
  const [saveMsg, setSaveMsg] = useState("");
  const [saveErr, setSaveErr] = useState("");
  const [hasConflict, setHasConflict] = useState(false);
  const [saving, setSaving] = useState(false);
  const [showPlayground, setShowPlayground] = useState(false);

  if (!scoreResult) {
    return (
      <div className="results-empty">
        <p className="eyebrow">Results</p>
        <h1>No verified outcome.</h1>
        <p>Resolve a decision through the workspace to generate a result.</p>
        <button className="continue-control" onClick={() => navigate("/workspace")}>
          Open workspace <ArrowRight size={16} />
        </button>
      </div>
    );
  }

  const saveAction = async (mode: "save" | "save-as-new") => {
    setSaveMsg("");
    setSaveErr("");
    setHasConflict(false);
    setSaving(true);
    try {
      const payload = buildCleanPayload(draft);
      const endpoint = mode === "save-as-new" ? "/api/decisions/save-as-new" : "/api/decisions/save";
      const body =
        mode === "save" && savedSnapshot && savedSnapshot.decision_id === payload.decision_id
          ? { ...payload, expected_revision: savedSnapshot.revision }
          : payload;
      const saved = await apiRequest<{ decision_id: string; revision: string; created_at: string; updated_at: string }>(
        endpoint,
        { method: "POST", body: JSON.stringify(body) },
      );
      onSaved(saved.decision_id, saved.revision, saved.created_at, saved.updated_at);
      setSaveMsg(
        mode === "save-as-new"
          ? `Saved as new decision (${saved.decision_id}).`
          : `Changes saved (${saved.decision_id}).`,
      );
    } catch (err) {
      if (err instanceof ApiError && err.code === "revision_conflict") {
        setHasConflict(true);
      }
      setSaveErr(err instanceof Error ? err.message : "Could not save decision.");
    } finally {
      setSaving(false);
    }
  };

  const winners = scoreResult.ranking.filter((row) => row.rank === 1);
  const chartData = scoreResult.ranking.map((row) => ({ name: row.option, score: row.total }));
  return (
    <div className="results-page">
      <header className="results-header">
        <div>
          <p className="eyebrow">
            {isHistorical ? "Historical saved result" : isResultsOutdated ? "Outdated result" : "Python engine result"}
          </p>
          <h1>{winners.length > 1 ? "Decision resolved — tie" : "Decision resolved"}</h1>
        </div>
        <div className="workspace-header-actions">
          <button type="button" className="workspace-utility-btn" onClick={() => navigate("/workspace")}>
            Edit in Workspace
          </button>
          {!isResultsOutdated && (
            <button
              type="button"
              className={`workspace-utility-btn ${showPlayground ? "is-active-sim" : ""}`}
              onClick={() => setShowPlayground((prev) => !prev)}
            >
              WHAT-IF PLAYGROUND
            </button>
          )}
          {isApproved && !isResultsOutdated && (
            <>
              <button type="button" className="workspace-utility-btn" disabled={saving} onClick={() => void saveAction("save")}>
                Save Changes
              </button>
              <button type="button" className="workspace-utility-btn" disabled={saving} onClick={() => void saveAction("save-as-new")}>
                Save as New
              </button>
            </>
          )}
          <div className="verified-pill">
            <Check size={14} />{" "}
            {isHistorical
              ? "Historical saved result"
              : isResultsOutdated
                ? "Recalculation required"
                : "Current results verified"}
          </div>
        </div>
      </header>

      {isResultsOutdated && (
        <div className="status-banner is-warn" role="status">
          Decision modified — previous results are outdated. Return to Workspace to re-approve weights and recalculate.
        </div>
      )}
      {isHistorical && !isResultsOutdated && (
        <div className="status-banner is-info" role="status">
          Viewing stored historical result{savedSnapshot?.saved_at ? ` from ${savedSnapshot.saved_at}` : ""}. Active weight approval is not restored from history.
        </div>
      )}
      {saveMsg && <div className="status-banner is-ok">{saveMsg}</div>}
      {showPlayground && !isResultsOutdated && (
        <WhatIfPlayground
          originalDraft={draft}
          originalResult={scoreResult}
          originalRevision={scoreResult.revision ?? savedSnapshot?.revision ?? null}
          onClose={() => setShowPlayground(false)}
        />
      )}
      {saveErr && (
        <div className="error-line" role="alert">
          <div>{saveErr}</div>
          {hasConflict && (
            <div className="conflict-actions">
              <button type="button" className="workspace-utility-btn" onClick={() => navigate("/history")}>
                Reload Latest Version
              </button>
              <button type="button" className="workspace-utility-btn" onClick={() => { setHasConflict(false); setSaveErr(""); }}>
                Keep Editing
              </button>
              <button type="button" className="continue-control" disabled={saving} onClick={() => void saveAction("save-as-new")}>
                Save as New
              </button>
            </div>
          )}
        </div>
      )}

      <section className="reveal-grid">
        <article className="winner-panel">
          <div className="winner-meta">
            <span>{winners.length > 1 ? "Tied lead" : "Primary outcome"}</span>
            <span>Rank 01</span>
          </div>
          <div className="winner-name">{winners.map((row) => row.option).join(" / ")}</div>
          {winners.map((row) => (
            <div className="winner-score" key={row.option}>
              <strong>{row.total.toFixed(2)}</strong>
              <span>weighted score from Python</span>
            </div>
          ))}
        </article>
        <article className="result-method">
          <p className="eyebrow">Calculation record</p>
          <h2>Backend result</h2>
          <dl>
            <div><dt>Ranked alternatives</dt><dd>{scoreResult.ranking.length}</dd></div>
            <div><dt>Winner set</dt><dd>{winners.map((row) => row.option).join(", ")}</dd></div>
            <div><dt>Weight boundaries</dt><dd>{flipPoints.length} criteria</dd></div>
          </dl>
        </article>
      </section>

      <section className="analysis-grid">
        <article className="data-panel ranking-panel">
          <header><p>Ranked outcomes</p><span>Weighted totals</span></header>
          <div className="result-ranking">
            {scoreResult.ranking.map((row) => (
              <div key={row.option}>
                <span className="result-rank">{String(row.rank).padStart(2, "0")}</span>
                <strong>{row.option}</strong>
                <div className="result-meter" aria-hidden="true">
                  <span style={{ transform: `scaleX(${row.total / 100})` }} />
                </div>
                <b>{row.total.toFixed(2)}</b>
              </div>
            ))}
          </div>
        </article>
        <article className="data-panel chart-panel">
          <header><p>Score comparison</p><span>0–100</span></header>
          <div className="chart-wrap">
            <ErrorBoundary
              fallbackTitle="Chart unavailable"
              fallbackMessage="The score chart could not render, but the verified numeric ranking table above is accurate."
            >
              <Suspense fallback={<div className="chart-loading">Loading score comparison…</div>}>
                <ScoreChart data={chartData} />
              </Suspense>
            </ErrorBoundary>
          </div>
        </article>
      </section>

      <section className="criterion-analysis">
        <header><p>Criterion matrix</p><span>Normalized × 100</span></header>
        <div className="value-grid">
          <table>
            <thead>
              <tr>
                <th>Alternative</th>
                {scoreResult.ranking[0] &&
                  Object.keys(scoreResult.ranking[0].normalized).map((name) => <th key={name}>{name}</th>)}
                <th>Total</th>
              </tr>
            </thead>
            <tbody>
              {scoreResult.ranking.map((row) => (
                <tr key={row.option}>
                  <th>{row.option}</th>
                  {Object.entries(row.normalized).map(([name, value]) => (
                    <td key={name}>{(value * 100).toFixed(1)}</td>
                  ))}
                  <td><strong>{row.total.toFixed(2)}</strong></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {flipPoints.length > 0 && (
        <section className="flip-section">
          <header><p>Weight boundary analysis</p><span>{flipPoints.length} criteria</span></header>
          <div className="flip-grid">
            {flipPoints.map((point) => (
              <article key={point.criterion}>
                <div className={`flip-direction ${point.direction}`}>{point.direction}</div>
                <h3>{point.criterion}</h3>
                {point.direction === "none" ? (
                  <p>No weight in 0–10 changes the winner set.</p>
                ) : (
                  <p>
                    {point.current_weight.toFixed(1)} → {point.new_weight?.toFixed(2)}.
                    {" "}Winner set: {point.old_winners.join(", ")} → {point.new_winners.join(", ")}.
                  </p>
                )}
              </article>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

