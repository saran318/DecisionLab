import React, { useEffect, useMemo, useRef, useState } from "react";
import { RotateCcw } from "lucide-react";
import { ApiError, apiRequest } from "../api";
import { type Draft, type ScoreResult, type ScoreRow } from "../decisionState";

type SimulationResponse = {
  ok: boolean;
  simulated: true;
  authoritative: false;
  decision_id: string;
  original_revision: string | null;
  simulated_revision: string;
  effective_shares: Record<string, number>;
  ranking: ScoreRow[];
  ties: string[][];
};

type WhatIfPlaygroundProps = {
  originalDraft: Draft;
  originalResult: ScoreResult;
  originalRevision: string | null;
  onClose: () => void;
};

function cloneWeights(weights: Record<string, number>): Record<string, number> {
  return Object.fromEntries(Object.entries(weights).map(([k, v]) => [k, Number(v)]));
}

function cloneValues(
  values: Record<string, Record<string, number | string>>,
  options: string[],
  criteriaNames: string[],
): Record<string, Record<string, string>> {
  const copy: Record<string, Record<string, string>> = {};
  for (const opt of options) {
    copy[opt] = {};
    for (const crit of criteriaNames) {
      const raw = values[opt]?.[crit];
      copy[opt][crit] = raw === undefined || raw === null ? "" : String(raw);
    }
  }
  return copy;
}

function computeShares(weights: Record<string, number>): Record<string, number> {
  const total = Object.values(weights).reduce((acc, v) => acc + Math.max(0, Number(v) || 0), 0);
  if (total <= 0) {
    return Object.fromEntries(Object.keys(weights).map((k) => [k, 0]));
  }
  return Object.fromEntries(
    Object.entries(weights).map(([k, v]) => [
      k,
      Math.round(((Math.max(0, Number(v) || 0) / total) * 100) * 10) / 10,
    ]),
  );
}

const DEBOUNCE_MS = 180;

export function WhatIfPlayground({
  originalDraft,
  originalResult,
  originalRevision,
  onClose,
}: WhatIfPlaygroundProps) {
  // Independent immutable snapshot captured when opened or when original revision changes.
  const snapshot = useMemo(() => {
    const options = originalDraft.options.map((o) => o.trim()).filter(Boolean);
    const criteria = originalDraft.criteria
      .filter((c) => c.name.trim())
      .map((c) => ({ ...c, name: c.name.trim() }));
    const criteriaNames = criteria.map((c) => c.name);
    const weights: Record<string, number> = {};
    for (const c of criteria) {
      weights[c.name] = Number(originalDraft.weights[c.name] ?? 0);
    }
    const values = cloneValues(originalDraft.values, options, criteriaNames);
    const ranking = originalResult.ranking.map((r) => ({ ...r, normalized: { ...r.normalized } }));
    const ties = originalResult.ties.map((t) => [...t]);
    return {
      decision_id: originalDraft.decision_id,
      revision: originalRevision,
      options,
      criteria,
      weights,
      values,
      ranking,
      ties,
    };
  }, [originalDraft.decision_id, originalRevision]);

  const [simWeights, setSimWeights] = useState<Record<string, number>>(() => cloneWeights(snapshot.weights));
  const [simValues, setSimValues] = useState<Record<string, Record<string, string>>>(() =>
    cloneValues(snapshot.values, snapshot.options, snapshot.criteria.map((c) => c.name)),
  );
  const [simRanking, setSimRanking] = useState<ScoreRow[]>(snapshot.ranking);
  const [simTies, setSimTies] = useState<string[][]>(snapshot.ties);
  const [calculating, setCalculating] = useState(false);
  const [validationError, setValidationError] = useState("");
  const [apiError, setApiError] = useState("");

  const requestSeqRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const firstRenderRef = useRef(true);

  const cancelPending = () => {
    if (debounceRef.current) {
      clearTimeout(debounceRef.current);
      debounceRef.current = null;
    }
    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
    }
    requestSeqRef.current += 1;
    setCalculating(false);
  };

  // Re-initialize cleanly if the underlying verified original decision changes.
  useEffect(() => {
    cancelPending();
    setSimWeights(cloneWeights(snapshot.weights));
    setSimValues(cloneValues(snapshot.values, snapshot.options, snapshot.criteria.map((c) => c.name)));
    setSimRanking(snapshot.ranking);
    setSimTies(snapshot.ties);
    setValidationError("");
    setApiError("");
    firstRenderRef.current = true;
    return () => cancelPending();
  }, [snapshot]);

  const hasChanges = useMemo(() => {
    for (const c of snapshot.criteria) {
      if (Math.abs((simWeights[c.name] ?? 0) - (snapshot.weights[c.name] ?? 0)) > 1e-9) {
        return true;
      }
    }
    for (const opt of snapshot.options) {
      for (const c of snapshot.criteria) {
        if ((simValues[opt]?.[c.name] ?? "") !== (snapshot.values[opt]?.[c.name] ?? "")) {
          return true;
        }
      }
    }
    return false;
  }, [simWeights, simValues, snapshot]);

  const effectiveShares = useMemo(() => computeShares(simWeights), [simWeights]);

  // Debounced read-only simulation request
  useEffect(() => {
    if (firstRenderRef.current) {
      firstRenderRef.current = false;
      return;
    }

    const totalWeight = Object.values(simWeights).reduce((acc, v) => acc + Math.max(0, Number(v) || 0), 0);
    for (const c of snapshot.criteria) {
      const w = Number(simWeights[c.name]);
      if (!Number.isFinite(w) || w < 0 || w > 10) {
        cancelPending();
        setValidationError(`Weight for ${c.name} must be between 0 and 10.`);
        return;
      }
    }
    if (totalWeight <= 0) {
      cancelPending();
      setValidationError("At least one criterion weight must be greater than zero to simulate.");
      return;
    }

    const numericValues: Record<string, Record<string, number>> = {};
    for (const opt of snapshot.options) {
      numericValues[opt] = {};
      for (const c of snapshot.criteria) {
        const raw = (simValues[opt]?.[c.name] ?? "").trim();
        if (raw === "") {
          cancelPending();
          setValidationError(`Enter a positive value for ${opt} / ${c.name}.`);
          return;
        }
        const n = Number(raw);
        if (!Number.isFinite(n) || n <= 0) {
          cancelPending();
          setValidationError(`Value for ${opt} / ${c.name} must be a positive number.`);
          return;
        }
        numericValues[opt][c.name] = n;
      }
    }

    setValidationError("");
    setApiError("");
    cancelPending();

    const seq = requestSeqRef.current;
    debounceRef.current = setTimeout(() => {
      const controller = new AbortController();
      abortRef.current = controller;
      setCalculating(true);

      apiRequest<SimulationResponse>("/api/decisions/simulate", {
        method: "POST",
        signal: controller.signal,
        body: JSON.stringify({
          decision_id: snapshot.decision_id,
          original_revision: snapshot.revision,
          options: snapshot.options,
          criteria: snapshot.criteria,
          values: numericValues,
          weights: simWeights,
        }),
      })
        .then((res) => {
          if (seq !== requestSeqRef.current) return;
          setSimRanking(res.ranking);
          setSimTies(res.ties);
          setApiError("");
        })
        .catch((err) => {
          if (seq !== requestSeqRef.current) return;
          if (err instanceof ApiError && err.code === "aborted") return;
          setApiError(err instanceof Error ? err.message : "Simulation failed.");
        })
        .finally(() => {
          if (seq === requestSeqRef.current) {
            setCalculating(false);
          }
        });
    }, DEBOUNCE_MS);
  }, [simWeights, simValues, snapshot]);

  const handleReset = () => {
    cancelPending();
    firstRenderRef.current = true;
    setSimWeights(cloneWeights(snapshot.weights));
    setSimValues(cloneValues(snapshot.values, snapshot.options, snapshot.criteria.map((c) => c.name)));
    setSimRanking(snapshot.ranking);
    setSimTies(snapshot.ties);
    setValidationError("");
    setApiError("");
  };

  const originalByOption = useMemo(
    () => Object.fromEntries(snapshot.ranking.map((r) => [r.option, r])),
    [snapshot.ranking],
  );
  const originalWinners = useMemo(
    () => snapshot.ranking.filter((r) => r.rank === 1).map((r) => r.option),
    [snapshot.ranking],
  );
  const simWinners = useMemo(
    () => simRanking.filter((r) => r.rank === 1).map((r) => r.option),
    [simRanking],
  );
  const winnerChanged =
    originalWinners.join(",") !== simWinners.join(",");

  return (
    <section className="playground-panel" aria-label="What-If Playground">
      <div className="playground-head">
        <div>
          <span className="playground-mode-badge">SIMULATION MODE</span>
          <h2>What-If Playground</h2>
          <p className="playground-sub">
            Experiment safely without modifying your approved decision, saved records, or history.
          </p>
        </div>
        <div className="playground-head-actions">
          <button
            type="button"
            className="workspace-utility-btn"
            disabled={!hasChanges && !validationError && !apiError}
            onClick={handleReset}
          >
            <RotateCcw size={14} /> RESET TO ORIGINAL
          </button>
          <button type="button" className="workspace-utility-btn" onClick={onClose}>
            Close
          </button>
        </div>
      </div>

      {validationError && (
        <div className="status-banner is-warn" role="alert">
          {validationError}
        </div>
      )}
      {apiError && (
        <div className="error-line" role="alert">
          {apiError}
        </div>
      )}

      <div className="playground-grid">
        <div className="playground-card">
          <header className="playground-card-head">
            <p>Simulated weights (0–10)</p>
            <span>{calculating ? "Calculating…" : "Live"}</span>
          </header>
          <div className="playground-sliders">
            {snapshot.criteria.map((c) => {
              const origW = snapshot.weights[c.name] ?? 0;
              const curW = simWeights[c.name] ?? 0;
              const share = effectiveShares[c.name] ?? 0;
              const modified = Math.abs(curW - origW) > 1e-9;
              return (
                <div className={`playground-slider-row ${modified ? "is-modified" : ""}`} key={c.name}>
                  <div className="playground-slider-meta">
                    <strong>{c.name}</strong>
                    <span>
                      Orig: {origW.toFixed(1)} · Share: <b>{share.toFixed(1)}%</b>
                    </span>
                  </div>
                  <div className="playground-slider-controls">
                    <div className="fader" style={{ "--original": `${origW * 10}%` } as React.CSSProperties}>
                      <input
                        type="range"
                        aria-label={`${c.name} weight slider`}
                        min={0}
                        max={10}
                        step={0.1}
                        value={Number.isFinite(curW) ? curW : 0}
                        onChange={(e) => {
                          const next = Number(e.target.value);
                          setSimWeights((prev) => ({ ...prev, [c.name]: next }));
                        }}
                      />
                    </div>
                    <input
                      type="number"
                      aria-label={`${c.name} weight input`}
                      min={0}
                      max={10}
                      step={0.1}
                      value={Number.isFinite(curW) ? curW : ""}
                      onChange={(e) => {
                        const raw = e.target.value;
                        setSimWeights((prev) => ({
                          ...prev,
                          [c.name]: raw === "" ? NaN : Number(raw),
                        }));
                      }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        <div className="playground-card">
          <header className="playground-card-head">
            <p>Simulated ranking</p>
            <span>{simTies.length > 0 ? "Tie" : winnerChanged ? "Winner changed" : "Matches original"}</span>
          </header>
          <div className={`playground-winner ${winnerChanged ? "is-changed" : ""}`}>
            <small>
              {winnerChanged
                ? `Simulated winner (was ${originalWinners.join(" / ")})`
                : simWinners.length > 1
                  ? "Simulated tied lead"
                  : "Simulated winner"}
            </small>
            <strong>{simWinners.join(" / ")}</strong>
          </div>
          <div className="result-ranking playground-ranking">
            {simRanking.map((row) => {
              const orig = originalByOption[row.option];
              const deltaScore = orig ? row.total - orig.total : 0;
              const deltaRank = orig ? orig.rank - row.rank : 0;
              return (
                <div key={row.option}>
                  <span className="result-rank">{String(row.rank).padStart(2, "0")}</span>
                  <strong>
                    {row.option}
                    {deltaRank !== 0 && (
                      <small className={`rank-delta ${deltaRank > 0 ? "is-up" : "is-down"}`}>
                        {deltaRank > 0 ? `↑${deltaRank}` : `↓${Math.abs(deltaRank)}`}
                      </small>
                    )}
                  </strong>
                  <div className="result-meter" aria-hidden="true">
                    <span style={{ transform: `scaleX(${row.total / 100})` }} />
                  </div>
                  <b className="sim-score-cell">
                    {row.total.toFixed(2)}
                    {Math.abs(deltaScore) >= 0.01 && (
                      <small className={deltaScore > 0 ? "is-up" : "is-down"}>
                        {deltaScore > 0 ? `+${deltaScore.toFixed(2)}` : deltaScore.toFixed(2)}
                      </small>
                    )}
                  </b>
                </div>
              );
            })}
          </div>
        </div>
      </div>

      <div className="playground-card playground-matrix-card">
        <header className="playground-card-head">
          <p>Temporary evaluation matrix</p>
          <span>Modified cells highlighted</span>
        </header>
        <div className="value-grid">
          <table>
            <thead>
              <tr>
                <th>Alternative</th>
                {snapshot.criteria.map((c) => (
                  <th key={c.name}>
                    {c.name}
                    <small>{c.direction === "higher_is_better" ? "↑ higher" : "↓ lower"}</small>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {snapshot.options.map((opt) => (
                <tr key={opt}>
                  <th>{opt}</th>
                  {snapshot.criteria.map((c) => {
                    const origVal = snapshot.values[opt]?.[c.name] ?? "";
                    const curVal = simValues[opt]?.[c.name] ?? "";
                    const modified = curVal !== origVal;
                    return (
                      <td key={c.name} className={modified ? "is-sim-modified" : ""}>
                        <input
                          type="number"
                          min="0"
                          step="any"
                          aria-label={`Simulate ${opt} ${c.name}`}
                          value={curVal}
                          onChange={(e) => {
                            const val = e.target.value;
                            setSimValues((prev) => ({
                              ...prev,
                              [opt]: { ...prev[opt], [c.name]: val },
                            }));
                          }}
                        />
                        {modified && <small className="sim-orig-hint">Orig: {origVal}</small>}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
}
