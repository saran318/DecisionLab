import React, { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  ArrowLeft,
  ArrowRight,
  BriefcaseBusiness,
  Check,
  CircleHelp,
  Code2,
  GraduationCap,
  Laptop,
  Plus,
  Smartphone,
  Trash2,
  X,
} from "lucide-react";
import { apiRequest } from "../api";
import {
  buildCleanPayload,
  isDraftNonEmpty,
  type Criterion,
  type Draft,
  type FlipPoint,
  type ScoreResult,
} from "../decisionState";
import {
  DECISION_TEMPLATES,
  instantiateTemplateDraft,
  type DecisionTemplate,
} from "../data/decisionTemplates";

function TemplateIcon({ icon }: { icon: DecisionTemplate["icon"] }) {
  switch (icon) {
    case "Laptop":
      return <Laptop size={18} aria-hidden="true" />;
    case "GraduationCap":
      return <GraduationCap size={18} aria-hidden="true" />;
    case "Code2":
      return <Code2 size={18} aria-hidden="true" />;
    case "BriefcaseBusiness":
      return <BriefcaseBusiness size={18} aria-hidden="true" />;
    case "Smartphone":
      return <Smartphone size={18} aria-hidden="true" />;
  }
}

export function WorkspacePage({
  draft,
  setDraft,
  scoringKey,
  isApproved,
  isResultsOutdated,
  isDirty,
  savedSnapshot,
  onApproved,
  onResults,
  onSaved,
  onLoadExample,
  onResetDraft,
  onApplyTemplate,
}: {
  draft: Draft;
  setDraft: React.Dispatch<React.SetStateAction<Draft>>;
  scoringKey: string;
  isApproved: boolean;
  isResultsOutdated: boolean;
  isDirty: boolean;
  savedSnapshot: { decision_id: string; revision: string; created_at: string | null; updated_at: string | null } | null;
  onApproved: (revision: string) => void;
  onResults: (result: ScoreResult, flipPoints: FlipPoint[], revision: string) => void;
  onSaved: (decision_id: string, revision: string, created_at: string, updated_at: string) => void;
  onLoadExample: () => void;
  onResetDraft: () => void;
  onApplyTemplate: (draft: Draft) => void;
}) {
  const [step, setStep] = useState(0);
  const [showTemplates, setShowTemplates] = useState(false);
  const [previewTemplateId, setPreviewTemplateId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [saveNotice, setSaveNotice] = useState("");
  const [loading, setLoading] = useState(false);
  const errorRef = React.useRef<HTMLDivElement>(null);
  const navigate = useNavigate();
  const steps = ["Decision", "Alternatives", "Criteria", "Values", "Review"];
  const approved = isApproved;
  const setApproved = (_val: boolean) => {};

  useEffect(() => {
    if (error) {
      errorRef.current?.focus();
    }
  }, [error]);

  const updateDraft = (patch: Partial<Draft>) => {
    setDraft((current) => ({ ...current, ...patch }));
    setApproved(false);
  };

  const addOption = () =>
    setDraft((current) => ({ ...current, options: [...current.options, ""] }));

  const removeOption = (index: number) => {
    setDraft((current) => {
      const name = current.options[index];
      const values = { ...current.values };
      delete values[name];
      return { ...current, options: current.options.filter((_, i) => i !== index), values };
    });
    setApproved(false);
  };

  const addCriterion = () =>
    setDraft((current) => ({
      ...current,
      criteria: [...current.criteria, { name: "", direction: "higher_is_better" }],
    }));

  const removeCriterion = (index: number) => {
    setDraft((current) => {
      const name = current.criteria[index]?.name;
      const weights = { ...current.weights };
      delete weights[name];
      const values = Object.fromEntries(
        Object.entries(current.values).map(([option, row]) => {
          const next = { ...row };
          delete next[name];
          return [option, next];
        }),
      );
      return {
        ...current,
        criteria: current.criteria.filter((_, i) => i !== index),
        weights,
        values,
      };
    });
    setApproved(false);
  };

  const advance = async () => {
    setError("");
    if (step === 0 && !draft.title.trim()) {
      setError("Name this decision before continuing.");
      return;
    }
    if (step === 1 && draft.options.some((option) => !option.trim())) {
      setError("Name every alternative.");
      return;
    }
    if (step === 2) {
      if (draft.criteria.some((criterion) => !criterion.name.trim())) {
        setError("Name every criterion.");
        return;
      }
      if (draft.criteria.some((criterion) => draft.weights[criterion.name] === undefined)) {
        setError("Assign a weight to every criterion.");
        return;
      }
    }
    if (step === 3) {
      setLoading(true);
      try {
        const result = await apiRequest<{ ready: boolean; problems: string[] }>("/api/decisions/check", {
          method: "POST",
          body: JSON.stringify(buildCleanPayload(draft)),
        });
        if (!result.ready) {
          setError(result.problems.join(" • "));
          return;
        }
        setStep(4);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Validation failed.");
      } finally {
        setLoading(false);
      }
      return;
    }
    setStep((current) => Math.min(current + 1, 4));
  };

  const approveAndScore = async () => {
    setError("");
    setSaveNotice("");
    setLoading(true);
    const payload = buildCleanPayload(draft);
    try {
      await apiRequest<{ ok: boolean; revision: string }>("/api/decisions/approve", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      onApproved(scoringKey);
      const result = await apiRequest<ScoreResult>("/api/decisions/score", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      const flipResult = await apiRequest<{ flip_points: FlipPoint[] }>("/api/decisions/flip-points", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      onResults(result, flipResult.flip_points, scoringKey);
      const saved = await apiRequest<{
        decision_id: string;
        revision: string;
        created_at: string;
        updated_at: string;
      }>("/api/decisions/save", {
        method: "POST",
        body: JSON.stringify({
          ...payload,
          expected_revision:
            savedSnapshot && savedSnapshot.decision_id === payload.decision_id
              ? savedSnapshot.revision
              : undefined,
        }),
      });
      onSaved(saved.decision_id, saved.revision, saved.created_at, saved.updated_at);
      navigate("/results");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Scoring failed.");
    } finally {
      setLoading(false);
    }
  };

  const handleSaveAsNew = async () => {
    setError("");
    setSaveNotice("");
    setLoading(true);
    const payload = buildCleanPayload(draft);
    try {
      await apiRequest("/api/decisions/approve", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      onApproved(scoringKey);
      const result = await apiRequest<ScoreResult>("/api/decisions/score", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      const flipResult = await apiRequest<{ flip_points: FlipPoint[] }>("/api/decisions/flip-points", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      onResults(result, flipResult.flip_points, scoringKey);
      const saved = await apiRequest<{
        decision_id: string;
        revision: string;
        created_at: string;
        updated_at: string;
      }>("/api/decisions/save-as-new", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      onSaved(saved.decision_id, saved.revision, saved.created_at, saved.updated_at);
      setSaveNotice(`Saved as new decision (${saved.decision_id}).`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save as new.");
    } finally {
      setLoading(false);
    }
  };

  const hasTitle = Boolean(draft.title.trim());
  const hasOptions = draft.options.length > 0 && draft.options.every((o) => Boolean(o.trim()));
  const hasCriteria =
    draft.criteria.length > 0 &&
    draft.criteria.every((c) => Boolean(c.name.trim()) && draft.weights[c.name] !== undefined);
  const hasValues =
    hasOptions &&
    hasCriteria &&
    draft.options.every((opt) =>
      draft.criteria.every((crit) => {
        const val = draft.values[opt]?.[crit.name];
        return val !== undefined && val !== "" && Number(val) > 0;
      }),
    );

  const totalWeight = draft.criteria.reduce(
    (sum, criterion) => sum + Math.max(0, Number(draft.weights[criterion.name] ?? 0)),
    0,
  );
  const namedOptions = draft.options.filter((item) => item.trim());
  const namedCriteria = draft.criteria.filter((item) => item.name.trim());
  const totalCells = namedOptions.length * namedCriteria.length;
  const filledCells = namedOptions.reduce(
    (count, opt) =>
      count +
      namedCriteria.filter((crit) => {
        const val = draft.values[opt]?.[crit.name];
        return val !== undefined && val !== "" && Number(val) > 0;
      }).length,
    0,
  );

  const completed = [hasTitle, hasOptions, hasCriteria, hasValues, approved];

  return (
    <div className="workspace-page">
      <header className="workspace-header">
        <div>
          <p className="eyebrow">{`Decision workbench · Step 0${step + 1} of 05`}</p>
          <h1>{draft.title || "Untitled decision"}</h1>
        </div>
        <div className="workspace-header-actions">
          <button
            type="button"
            className="workspace-utility-btn"
            onClick={() => {
              onLoadExample();
              setApproved(false);
              setError("");
            }}
          >
            Load example
          </button>
          <button
            type="button"
            className="workspace-utility-btn"
            onClick={() => {
              onResetDraft();
              setApproved(false);
              setError("");
              setStep(0);
            }}
          >
            New decision
          </button>
          <div className={`decision-state ${approved ? "approved" : "draft"}`}>
            <span />
            {approved ? "Approved" : "Proposed"}
          </div>
        </div>
      </header>

      <div className="workspace-grid">
        <aside className="step-rail" aria-label="Decision creation steps">
          {steps.map((label, index) => (
            <button
              type="button"
              key={label}
              aria-current={index === step ? "step" : undefined}
              className={index === step ? "active" : completed[index] ? "complete" : ""}
              aria-label={`0${index + 1} ${label}${completed[index] ? ", complete" : ""}`}
              onClick={() => {
                setError("");
                setStep(index);
              }}
            >
              <span>{`0${index + 1}`}</span>
              <span className="step-label">{label}</span>
              <i aria-hidden="true">{completed[index] && <Check size={13} />}</i>
            </button>
          ))}
        </aside>

        <section className="workspace-stage">
          {error && (
            <div ref={errorRef} tabIndex={-1} className="error-line" role="alert">
              {error}
            </div>
          )}
          {saveNotice && <div className="status-banner is-ok">{saveNotice}</div>}
          {isResultsOutdated && (
            <div className="status-banner is-warn" role="status">
              Decision modified — previous results are outdated. Recalculation and fresh weight approval are required.
            </div>
          )}
          {!isResultsOutdated && isDirty && savedSnapshot && (
            <div className="status-banner is-info" role="status">
              Unsaved changes to saved decision ({savedSnapshot.decision_id}).
            </div>
          )}

          {step === 0 && (
            <div className="stage-form">
              <div className="stage-heading">
                <p>01 / Define</p>
                <h2>Decision details</h2>
              </div>
              <div className="start-mode-row" role="group" aria-label="Starting options">
                <button
                  type="button"
                  className={`workspace-utility-btn start-mode-btn ${!showTemplates ? "is-selected" : ""}`}
                  aria-pressed={!showTemplates}
                  onClick={() => setShowTemplates(false)}
                >
                  Start Blank
                </button>
                <button
                  type="button"
                  className={`workspace-utility-btn start-mode-btn ${showTemplates ? "is-selected" : ""}`}
                  aria-pressed={showTemplates}
                  onClick={() => setShowTemplates(true)}
                >
                  Use Template
                </button>
              </div>
              {showTemplates && (
                <div className="template-picker" role="region" aria-label="Decision templates">
                  <p className="template-note">
                    Templates provide editable starting criteria and suggested weights (unapproved). Alternatives and values stay empty.
                  </p>
                  <div className="template-grid">
                    {DECISION_TEMPLATES.map((tpl) => {
                      const isExpanded = previewTemplateId === tpl.id;
                      return (
                        <article className="template-card" key={tpl.id}>
                          <div className="template-card-head">
                            <span className="template-icon"><TemplateIcon icon={tpl.icon} /></span>
                            <div>
                              <h3>{tpl.name}</h3>
                              <small>{tpl.criteria.length} criteria</small>
                            </div>
                          </div>
                          <p>{tpl.description}</p>
                          {isExpanded && (
                            <ul className="template-preview-list">
                              {tpl.criteria.map((c) => (
                                <li key={c.name}>
                                  <span>
                                    {c.name} ({c.direction === "lower_is_better" ? "↓" : "↑"})
                                  </span>
                                  <b>wt {c.suggestedWeight}</b>
                                </li>
                              ))}
                            </ul>
                          )}
                          <div className="template-card-actions">
                            <button
                              type="button"
                              className="workspace-utility-btn"
                              aria-expanded={isExpanded}
                              onClick={() =>
                                setPreviewTemplateId(isExpanded ? null : tpl.id)
                              }
                            >
                              {isExpanded ? "Hide criteria" : "Preview"}
                            </button>
                            <button
                              type="button"
                              className="continue-control template-apply-btn"
                              onClick={() => {
                                if (isDraftNonEmpty(draft)) {
                                  const ok = window.confirm(
                                    "Replace your current draft with this template? Existing saved decisions and unrelated drafts stay safe. Suggested weights will NOT be auto-approved.",
                                  );
                                  if (!ok) return;
                                }
                                onApplyTemplate(instantiateTemplateDraft(tpl));
                                setShowTemplates(false);
                                setPreviewTemplateId(null);
                                setError("");
                                setSaveNotice(`Applied template: ${tpl.name}. Add your alternatives and values, then approve weights before scoring.`);
                              }}
                            >
                              Use Template
                            </button>
                          </div>
                        </article>
                      );
                    })}
                  </div>
                </div>
              )}
              <label>
                Decision title
                <input
                  value={draft.title}
                  onChange={(event) => updateDraft({ title: event.target.value })}
                  placeholder="Choose a replacement laptop"
                />
              </label>
              <label>
                Context and objective
                <textarea
                  rows={5}
                  value={draft.description}
                  onChange={(event) => updateDraft({ description: event.target.value })}
                  placeholder="Describe the constraints, use case and outcome you want."
                />
              </label>
            </div>
          )}

          {step === 1 && (
            <div className="stage-form">
              <div className="stage-heading">
                <p>02 / Alternatives</p>
                <h2>Alternative names</h2>
              </div>
              <div className="node-editor">
                {draft.options.map((option, index) => (
                  <div className="node-row" key={index}>
                    <span className="node-orbit">{`A${index + 1}`}</span>
                    <input
                      aria-label={`Alternative ${index + 1}`}
                      value={option}
                      onChange={(event) => {
                        const oldName = draft.options[index];
                        const nextName = event.target.value;
                        setDraft((current) => {
                          const options = [...current.options];
                          options[index] = nextName;
                          const values = { ...current.values };
                          if (oldName && oldName !== nextName) {
                            values[nextName] = values[oldName] || {};
                            delete values[oldName];
                          }
                          return { ...current, options, values };
                        });
                        setApproved(false);
                      }}
                      placeholder={`Alternative ${index + 1}`}
                    />
                    <button
                      type="button"
                      className="icon-control"
                      aria-label={`Remove alternative ${index + 1}`}
                      onClick={() => removeOption(index)}
                      disabled={draft.options.length === 1}
                    >
                      <Trash2 size={15} />
                    </button>
                  </div>
                ))}
              </div>
              <button type="button" className="add-control" onClick={addOption}>
                <Plus size={15} /> Add alternative
              </button>
            </div>
          )}

          {step === 2 && (
            <div className="stage-form wide-stage">
              <div className="stage-heading">
                <p>03 / Criteria</p>
                <h2>Criteria and weights</h2>
              </div>
              <div className="criterion-editor">
                {draft.criteria.map((criterion, index) => (
                  <div className="criterion-row" key={index}>
                    <input
                      aria-label={`Criterion ${index + 1} name`}
                      value={criterion.name}
                      onChange={(event) => {
                        const oldName = criterion.name;
                        const nextName = event.target.value;
                        setDraft((current) => {
                          const criteria = current.criteria.map((item, i) =>
                            i === index ? { ...item, name: nextName } : item,
                          );
                          const weights = { ...current.weights };
                          if (oldName) {
                            const previous = weights[oldName];
                            delete weights[oldName];
                            weights[nextName] = previous ?? 5;
                          } else {
                            weights[nextName] = 5;
                          }
                          const values: Draft["values"] = {};
                          for (const [opt, row] of Object.entries(current.values)) {
                            const nextRow = { ...row };
                            if (oldName && oldName !== nextName && oldName in nextRow) {
                              nextRow[nextName] = nextRow[oldName];
                              delete nextRow[oldName];
                            }
                            values[opt] = nextRow;
                          }
                          return { ...current, criteria, weights, values };
                        });
                        setApproved(false);
                      }}
                      placeholder="Criterion name"
                    />
                    <select
                      aria-label={`Direction for criterion ${index + 1}`}
                      value={criterion.direction}
                      onChange={(event) => {
                        setDraft((current) => ({
                          ...current,
                          criteria: current.criteria.map((item, i) =>
                            i === index
                              ? { ...item, direction: event.target.value as Criterion["direction"] }
                              : item,
                          ),
                        }));
                        setApproved(false);
                      }}
                    >
                      <option value="higher_is_better">Higher is better</option>
                      <option value="lower_is_better">Lower is better</option>
                    </select>
                    <div className="weight-control">
                      <input
                        aria-label={`Weight for ${criterion.name || `criterion ${index + 1}`}`}
                        type="number"
                        min="0"
                        max="10"
                        step="0.5"
                        value={draft.weights[criterion.name] ?? ""}
                        onChange={(event) => {
                          setDraft((current) => ({
                            ...current,
                            weights: {
                              ...current.weights,
                              [criterion.name]: Number(event.target.value),
                            },
                          }));
                          setApproved(false);
                        }}
                      />
                      <span>/10</span>
                      <div
                        className="weight-meter"
                        style={{ "--weight": `${Math.max(0, Math.min(10, draft.weights[criterion.name] || 0)) * 10}%` } as React.CSSProperties}
                      />
                    </div>
                    <button
                      type="button"
                      className="icon-control"
                      aria-label={`Remove criterion ${index + 1}`}
                      onClick={() => removeCriterion(index)}
                      disabled={draft.criteria.length === 1}
                    >
                      <X size={15} />
                    </button>
                  </div>
                ))}
              </div>
              <button type="button" className="add-control" onClick={addCriterion}>
                <Plus size={15} /> Add criterion
              </button>
            </div>
          )}

          {step === 3 && (
            <div className="stage-form wide-stage">
              <div className="stage-heading">
                <p>04 / Values</p>
                <h2>Enter every measured value.</h2>
              </div>
              {hasOptions && hasCriteria ? (
                <div className="value-grid">
                  <table>
                    <thead>
                      <tr>
                        <th>Alternative</th>
                        {draft.criteria.map((criterion, cIndex) => (
                          <th key={`${criterion.name}-${cIndex}`}>
                            {criterion.name}
                            <small>{criterion.direction === "higher_is_better" ? "↑ higher" : "↓ lower"}</small>
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {draft.options.map((option, oIndex) => (
                        <tr key={`${option}-${oIndex}`}>
                          <th>{option}</th>
                          {draft.criteria.map((criterion, cIndex) => (
                            <td key={`${criterion.name}-${cIndex}`}>
                              <input
                                aria-label={`${option} ${criterion.name}`}
                                type="number"
                                min="0"
                                step="any"
                                value={draft.values[option]?.[criterion.name] ?? ""}
                                onChange={(event) => {
                                  setDraft((current) => ({
                                    ...current,
                                    values: {
                                      ...current.values,
                                      [option]: {
                                        ...current.values[option],
                                        [criterion.name]: event.target.value,
                                      },
                                    },
                                  }));
                                  setApproved(false);
                                }}
                              />
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="empty-state-line">
                  <p>
                    {!hasOptions
                      ? "Name every alternative before entering values."
                      : "Complete every criterion name and weight first."}
                  </p>
                  <button
                    type="button"
                    className="workspace-utility-btn"
                    onClick={() => setStep(!hasOptions ? 1 : 2)}
                  >
                    Go to {!hasOptions ? "Alternatives" : "Criteria"}
                  </button>
                </div>
              )}
            </div>
          )}

          {step === 4 && (
            <div className="stage-form wide-stage">
              <div className="stage-heading">
                <p>05 / Review and approve</p>
                <h2>Review the decision model.</h2>
              </div>
              <div className="review-layout">
                <article>
                  <p className="review-kicker">Alternatives</p>
                  <div className="review-chips">
                    {draft.options.map((option) => <span key={option}>{option}</span>)}
                  </div>
                </article>
                <article>
                  <p className="review-kicker">Weight signal</p>
                  {draft.criteria.map((criterion) => (
                    <div className="review-weight" key={criterion.name}>
                      <span>{criterion.name}</span>
                      <strong>{draft.weights[criterion.name] ?? 0}</strong>
                    </div>
                  ))}
                </article>
              </div>
              <div className="value-grid">
                <table>
                  <caption>Measured values</caption>
                  <thead><tr><th>Alternative</th>{draft.criteria.map((c, i) => (
                    <th key={i}>{c.name}<small>{c.direction === "higher_is_better" ? "↑ higher" : "↓ lower"}</small></th>
                  ))}</tr></thead>
                  <tbody>{draft.options.map((option, i) => (
                    <tr key={i}><th>{option}</th>{draft.criteria.map((c, j) => (
                      <td key={j}>{draft.values[option]?.[c.name] === "" ? "—" : draft.values[option]?.[c.name] ?? "—"}</td>
                    ))}</tr>
                  ))}</tbody>
                </table>
              </div>
              <div className="approval-line">
                <CircleHelp size={18} />
                <p>
                  Approval authorizes this exact data and weight set. Changing any weight or
                  observed value will require renewed approval.
                </p>
              </div>
            </div>
          )}

          <footer className="stage-footer">
            <button
              type="button"
              className="back-control"
              disabled={step === 0}
              onClick={() => setStep((current) => Math.max(current - 1, 0))}
            >
              <ArrowLeft size={16} /> Back
            </button>
            {step < 4 ? (
              <button type="button" className="continue-control" onClick={advance} disabled={loading}>
                {loading ? "Checking model…" : "Continue"} <ArrowRight size={16} />
              </button>
            ) : (
              <div className="stage-save-actions">
                {savedSnapshot && (
                  <button type="button" className="workspace-utility-btn" onClick={handleSaveAsNew} disabled={loading}>
                    Save as new
                  </button>
                )}
                <button type="button" className="continue-control" onClick={approveAndScore} disabled={loading}>
                  {loading ? "Running engine…" : savedSnapshot ? "Approve, recalculate & save" : "Approve & resolve"} <Check size={16} />
                </button>
              </div>
            )}
          </footer>
        </section>

        <aside className="workspace-context">
          <div className="context-heading">
            <p>Model inspector</p>
            <span className={`context-status ${approved ? "is-approved" : ""}`}>
              {approved ? "Approved" : "Draft"}
            </span>
          </div>
          <div className={`gate-box ${approved ? "is-approved" : ""}`}>
            {approved
              ? "Approved — scoring is unlocked for this exact model."
              : "Scoring is blocked until you explicitly approve this model on Step 05."}
          </div>
          <div className="context-group">
            <h3>Readiness</h3>
            <div className="readiness-list">
              {[
                { label: "Decision title", badge: hasTitle ? "READY" : "MISSING", ready: hasTitle, targetStep: 0 },
                {
                  label: `${namedOptions.length} Alternative${namedOptions.length === 1 ? "" : "s"}`,
                  badge: hasOptions ? "READY" : "MISSING",
                  ready: hasOptions,
                  targetStep: 1,
                },
                {
                  label: `${namedCriteria.length} Criteria & weights`,
                  badge: hasCriteria ? "READY" : "MISSING",
                  ready: hasCriteria,
                  targetStep: 2,
                },
                {
                  label: `${filledCells}/${totalCells} Measured values`,
                  badge: hasValues ? "READY" : "MISSING",
                  ready: hasValues,
                  targetStep: 3,
                },
              ].map((item) => (
                <button
                  type="button"
                  key={item.label}
                  className={`readiness-item ${item.ready ? "is-ready" : ""}`}
                  onClick={() => {
                    setError("");
                    setStep(item.targetStep);
                  }}
                >
                  <span>{item.label}</span>
                  <b className="readiness-badge">{item.badge}</b>
                </button>
              ))}
            </div>
          </div>
          <div className="context-group">
            <h3>Effective weight share</h3>
            {namedCriteria.length > 0 ? (
              namedCriteria.map((criterion) => {
                const weight = Math.max(0, Number(draft.weights[criterion.name] ?? 0));
                const share = totalWeight > 0 ? ((weight / totalWeight) * 100).toFixed(1) : "0.0";
                return (
                  <p className="context-item" key={criterion.name}>
                    <span>{criterion.name}</span>
                    <span className="result-meter" aria-hidden="true"><span style={{ width: `${share}%` }} /></span>
                    <b>{share}%</b>
                  </p>
                );
              })
            ) : (
              <p className="context-empty">Add criteria to see weight share.</p>
            )}
          </div>
        </aside>
      </div>
    </div>
  );
}

