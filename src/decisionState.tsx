import React, { createContext, useCallback, useContext, useEffect, useReducer, useRef, useState } from "react";

export type Criterion = {
  name: string;
  direction: "higher_is_better" | "lower_is_better";
};

export type Draft = {
  decision_id: string;
  title: string;
  description: string;
  options: string[];
  criteria: Criterion[];
  values: Record<string, Record<string, number | string>>;
  weights: Record<string, number>;
};

export type ScoreRow = {
  option: string;
  rank: number;
  total: number;
  normalized: Record<string, number>;
};

export type FlipPoint = {
  criterion: string;
  direction: "increase" | "decrease" | "none";
  current_weight: number;
  new_weight: number | null;
  change: number | null;
  old_winners: string[];
  new_winners: string[];
};

export type ScoreResult = {
  ok: boolean;
  revision?: string;
  ranking: ScoreRow[];
  ties: string[][];
};

export type DecisionProposal = {
  proposal_id: string;
  source_revision?: string | null;
  options: string[];
  criteria: Criterion[];
  values: Record<string, Record<string, number>>;
  suggested_weights: Record<string, number>;
  missing: string[];
  provenance: {
    user_provided: string[];
    ai_suggested: string[];
    missing: string[];
  };
  awaiting_approval: boolean;
};

export type SavedSnapshot = {
  decision_id: string;
  revision: string;
  created_at: string | null;
  updated_at: string | null;
  saved_at: string | null;
  historicalResult: ScoreResult | null;
};

export type SharedDecisionState = {
  draft: Draft;
  savedSnapshot: SavedSnapshot | null;
  scoreResult: ScoreResult | null;
  scoreRevision: string | null;
  flipPoints: FlipPoint[];
  approvedRevision: string | null;
  isHistorical: boolean;
};

export function createDecisionId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `decision-${crypto.randomUUID().slice(0, 8)}`;
  }
  return `decision-${Date.now()}`;
}

export function createEmptyDraft(): Draft {
  return {
    decision_id: createDecisionId(),
    title: "",
    description: "",
    options: ["", ""],
    criteria: [{ name: "", direction: "higher_is_better" }],
    values: {},
    weights: {},
  };
}

export const EXAMPLE_DRAFT: Draft = {
  decision_id: "laptop-example",
  title: "Choose a work laptop",
  description: "Balance travel weight, performance and battery life.",
  options: ["Atlas", "Meridian", "Northstar"],
  criteria: [
    { name: "Price", direction: "lower_is_better" },
    { name: "Performance", direction: "higher_is_better" },
    { name: "Battery", direction: "higher_is_better" },
  ],
  values: {
    Atlas: { Price: 1200, Performance: 85, Battery: 10 },
    Meridian: { Price: 1450, Performance: 95, Battery: 8 },
    Northstar: { Price: 980, Performance: 70, Battery: 14 },
  },
  weights: { Price: 4, Performance: 5, Battery: 3 },
};

/**
 * Deterministic scoring fingerprint matching backend _scoring_revision().
 * Excludes cosmetic title/description so title edits do not invalidate results.
 */
export function computeScoringKey(draft: Draft): string {
  const options = draft.options.map((o) => o.trim());
  const criteria = draft.criteria.map((c) => ({
    name: c.name.trim(),
    direction: c.direction,
  }));
  const values: Record<string, Record<string, number>> = {};
  for (const opt of Object.keys(draft.values).sort()) {
    const row = draft.values[opt] || {};
    const normRow: Record<string, number> = {};
    for (const k of Object.keys(row).sort()) {
      const v = row[k];
      if (v !== undefined && v !== "") {
        const n = Number(v);
        if (Number.isFinite(n)) {
          normRow[k.trim()] = Math.round(n * 1e9) / 1e9;
        }
      }
    }
    values[opt.trim()] = normRow;
  }
  const weights: Record<string, number> = {};
  for (const k of Object.keys(draft.weights).sort()) {
    const v = draft.weights[k];
    if (v !== undefined && Number.isFinite(Number(v))) {
      weights[k.trim()] = Math.round(Number(v) * 1e9) / 1e9;
    }
  }
  return JSON.stringify({ options, criteria, values, weights });
}

export function buildCleanPayload(draft: Draft): Draft {
  const options = draft.options.map((o) => o.trim()).filter(Boolean);
  const criteria = draft.criteria
    .filter((c) => c.name.trim())
    .map((c) => ({ ...c, name: c.name.trim() }));
  const values: Draft["values"] = {};
  for (const opt of options) {
    const row: Record<string, number | string> = {};
    for (const crit of criteria) {
      const val = draft.values[opt]?.[crit.name];
      if (val !== undefined && val !== "") {
        row[crit.name] = Number(val);
      }
    }
    values[opt] = row;
  }
  const weights: Record<string, number> = {};
  for (const crit of criteria) {
    if (draft.weights[crit.name] !== undefined) {
      weights[crit.name] = Number(draft.weights[crit.name]);
    }
  }
  return {
    ...draft,
    options,
    criteria,
    values,
    weights,
  };
}

export function isDraftNonEmpty(draft: Draft): boolean {
  return (
    Boolean(draft.title.trim()) ||
    draft.options.some((o) => Boolean(o.trim())) ||
    draft.criteria.some((c) => Boolean(c.name.trim())) ||
    Object.values(draft.values).some((row) =>
      Object.values(row).some((v) => v !== undefined && v !== ""),
    )
  );
}

type Action =
  | { type: "SET_DRAFT"; updater: Draft | ((current: Draft) => Draft) }
  | { type: "LOAD_EXAMPLE" }
  | { type: "RESET_DRAFT" }
  | { type: "APPLY_TEMPLATE"; draft: Draft }
  | {
      type: "APPLY_PROPOSAL";
      proposal: DecisionProposal;
      mode: "replace" | "merge";
    }
  | {
      type: "LOAD_SAVED";
      payload: {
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
      };
    }
  | { type: "SET_APPROVED"; revision: string }
  | {
      type: "SET_RESULTS";
      scoreResult: ScoreResult;
      flipPoints: FlipPoint[];
      revision: string;
    }
  | {
      type: "MARK_SAVED";
      decision_id: string;
      revision: string;
      created_at: string;
      updated_at: string;
    };

const STORAGE_KEY = "decisionlab.state.v2";
const LEGACY_DRAFT_STORAGE_KEY = "decisionlab.draft.v1";
const DRAFTS_STORAGE_KEY = "decisionlab.drafts.v2";
const DRAFT_SCHEMA_VERSION = 2;
const AUTOSAVE_DEBOUNCE_MS = 450;

export type DraftStatus = "idle" | "saving" | "saved" | "unsaved" | "error" | "recovered";

export type PersistedDraftEnvelope = {
  schema_version: number;
  draft_id: string;
  saved_at: string;
  updated_epoch: number;
  draft: Draft;
  saved_snapshot: SavedSnapshot | null;
};

type PersistedDraftMap = {
  schema_version: number;
  drafts: Record<string, PersistedDraftEnvelope>;
};

function isValidDraftEnvelope(value: unknown): value is PersistedDraftEnvelope {
  if (!value || typeof value !== "object") return false;
  const parsed = value as Partial<PersistedDraftEnvelope>;
  return Boolean(
    typeof parsed.saved_at === "string" &&
      parsed.draft &&
      typeof parsed.draft.decision_id === "string" &&
      parsed.draft.decision_id.trim().length > 0 &&
      Array.isArray(parsed.draft.options) &&
      Array.isArray(parsed.draft.criteria) &&
      isDraftNonEmpty(parsed.draft),
  );
}

function readDraftMap(): Record<string, PersistedDraftEnvelope> {
  const result: Record<string, PersistedDraftEnvelope> = {};
  try {
    // 1. Read v2 multi-draft map
    const rawV2 = localStorage.getItem(DRAFTS_STORAGE_KEY);
    if (rawV2) {
      const parsed = JSON.parse(rawV2) as Partial<PersistedDraftMap>;
      if (parsed.schema_version === DRAFT_SCHEMA_VERSION && parsed.drafts && typeof parsed.drafts === "object") {
        for (const [id, entry] of Object.entries(parsed.drafts)) {
          if (isValidDraftEnvelope(entry) && entry.schema_version === DRAFT_SCHEMA_VERSION) {
            result[id] = entry;
          }
        }
      }
    }
    // 2. Migrate legacy v1 single draft if present without overwriting newer v2 entries
    const rawV1 = localStorage.getItem(LEGACY_DRAFT_STORAGE_KEY);
    if (rawV1) {
      const legacy = JSON.parse(rawV1) as Partial<PersistedDraftEnvelope>;
      if (isValidDraftEnvelope(legacy)) {
        const id = legacy.draft.decision_id;
        if (!result[id]) {
          result[id] = {
            schema_version: DRAFT_SCHEMA_VERSION,
            draft_id: id,
            saved_at: legacy.saved_at,
            updated_epoch: Date.parse(legacy.saved_at) || Date.now(),
            draft: legacy.draft,
            saved_snapshot: legacy.saved_snapshot ?? null,
          };
          const migrated: PersistedDraftMap = { schema_version: DRAFT_SCHEMA_VERSION, drafts: result };
          localStorage.setItem(DRAFTS_STORAGE_KEY, JSON.stringify(migrated));
        }
      }
      localStorage.removeItem(LEGACY_DRAFT_STORAGE_KEY);
    }
  } catch {
    return result;
  }
  return result;
}

function listPersistedDrafts(): PersistedDraftEnvelope[] {
  return Object.values(readDraftMap()).sort((a, b) => b.updated_epoch - a.updated_epoch);
}

function writePersistedDraft(
  draft: Draft,
  savedSnapshot: SavedSnapshot | null,
  expectedEpoch?: number | null,
): { ok: true; savedAt: string; updatedEpoch: number } | { ok: false; error: string; conflict?: boolean } {
  const savedAt = new Date().toISOString();
  const updatedEpoch = Date.now();
  const draftId = draft.decision_id;
  try {
    const map = readDraftMap();
    const existing = map[draftId];
    if (
      existing &&
      typeof expectedEpoch === "number" &&
      existing.updated_epoch > expectedEpoch
    ) {
      return {
        ok: false,
        conflict: true,
        error: "Another tab updated this draft more recently. Reload or discard before overwriting.",
      };
    }
    if (!isDraftNonEmpty(draft)) {
      if (draftId in map) {
        delete map[draftId];
        const next: PersistedDraftMap = { schema_version: DRAFT_SCHEMA_VERSION, drafts: map };
        localStorage.setItem(DRAFTS_STORAGE_KEY, JSON.stringify(next));
      }
      return { ok: true, savedAt, updatedEpoch };
    }
    map[draftId] = {
      schema_version: DRAFT_SCHEMA_VERSION,
      draft_id: draftId,
      saved_at: savedAt,
      updated_epoch: updatedEpoch,
      draft,
      saved_snapshot: savedSnapshot,
    };
    const next: PersistedDraftMap = { schema_version: DRAFT_SCHEMA_VERSION, drafts: map };
    localStorage.setItem(DRAFTS_STORAGE_KEY, JSON.stringify(next));
    return { ok: true, savedAt, updatedEpoch };
  } catch (err) {
    const message =
      err instanceof DOMException && err.name === "QuotaExceededError"
        ? "Browser storage is full. Export or clear old drafts."
        : "Browser storage is unavailable. Draft edits stay in memory only.";
    return { ok: false, error: message };
  }
}

function clearPersistedDraft(draftId: string): void {
  try {
    const map = readDraftMap();
    if (!(draftId in map)) return;
    delete map[draftId];
    if (Object.keys(map).length === 0) {
      localStorage.removeItem(DRAFTS_STORAGE_KEY);
    } else {
      const next: PersistedDraftMap = { schema_version: DRAFT_SCHEMA_VERSION, drafts: map };
      localStorage.setItem(DRAFTS_STORAGE_KEY, JSON.stringify(next));
    }
  } catch {
    // Ignore storage errors.
  }
}

function loadInitialState(): SharedDecisionState {
  const empty: SharedDecisionState = {
    draft: createEmptyDraft(),
    savedSnapshot: null,
    scoreResult: null,
    scoreRevision: null,
    flipPoints: [],
    approvedRevision: null,
    isHistorical: false,
  };
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY);
    if (!raw) return empty;
    const parsed = JSON.parse(raw) as Partial<SharedDecisionState>;
    if (!parsed.draft || !Array.isArray(parsed.draft.options)) return empty;
    return {
      ...empty,
      ...parsed,
      // Never restore active approval from browser storage without backend verification.
      approvedRevision: null,
      isHistorical: Boolean(parsed.scoreResult),
    };
  } catch {
    return empty;
  }
}

function decisionReducer(state: SharedDecisionState, action: Action): SharedDecisionState {
  switch (action.type) {
    case "SET_DRAFT": {
      const nextDraft =
        typeof action.updater === "function" ? action.updater(state.draft) : action.updater;
      const prevKey = computeScoringKey(state.draft);
      const nextKey = computeScoringKey(nextDraft);
      const scoringChanged = prevKey !== nextKey;
      if (!scoringChanged) {
        return { ...state, draft: nextDraft };
      }
      return {
        ...state,
        draft: nextDraft,
        approvedRevision: null,
        scoreResult: state.scoreResult,
        scoreRevision: state.scoreRevision,
        flipPoints: state.flipPoints,
        isHistorical: state.isHistorical,
      };
    }
    case "LOAD_EXAMPLE":
      return {
        draft: { ...EXAMPLE_DRAFT, decision_id: createDecisionId() },
        savedSnapshot: null,
        scoreResult: null,
        scoreRevision: null,
        flipPoints: [],
        approvedRevision: null,
        isHistorical: false,
      };
    case "RESET_DRAFT":
      return {
        draft: createEmptyDraft(),
        savedSnapshot: null,
        scoreResult: null,
        scoreRevision: null,
        flipPoints: [],
        approvedRevision: null,
        isHistorical: false,
      };
    case "APPLY_TEMPLATE":
      return {
        draft: {
          ...action.draft,
          options: [...action.draft.options],
          criteria: action.draft.criteria.map((c) => ({ ...c })),
          values: {},
          weights: { ...action.draft.weights },
        },
        savedSnapshot: null,
        scoreResult: null,
        scoreRevision: null,
        flipPoints: [],
        // Suggested template weights are never auto-approved.
        approvedRevision: null,
        isHistorical: false,
      };
    case "APPLY_PROPOSAL": {
      const p = action.proposal;
      const base = action.mode === "replace" ? createEmptyDraft() : state.draft;
      const options =
        p.options.length > 0 ? [...p.options] : base.options;
      const criteria =
        p.criteria.length > 0 ? p.criteria.map((c) => ({ ...c })) : base.criteria;
      const values: Draft["values"] = action.mode === "merge" ? { ...base.values } : {};
      for (const opt of Object.keys(p.values || {})) {
        values[opt] = { ...(values[opt] || {}), ...p.values[opt] };
      }
      const weights: Record<string, number> =
        action.mode === "merge"
          ? { ...base.weights, ...p.suggested_weights }
          : { ...p.suggested_weights };
      return {
        ...state,
        draft: {
          ...base,
          decision_id: action.mode === "replace" ? createDecisionId() : base.decision_id,
          options,
          criteria,
          values,
          weights,
        },
        // Applying an AI proposal NEVER auto-approves weights
        approvedRevision: null,
        scoreResult: null,
        scoreRevision: null,
        flipPoints: [],
        isHistorical: false,
      };
    }
    case "LOAD_SAVED": {
      const p = action.payload;
      return {
        draft: {
          decision_id: p.decision_id,
          title: p.title,
          description: p.description,
          options: p.options.length > 0 ? [...p.options] : ["", ""],
          criteria:
            p.criteria.length > 0
              ? p.criteria.map((c) => ({ ...c }))
              : [{ name: "", direction: "higher_is_better" }],
          values: { ...p.values },
          weights: { ...p.weights },
        },
        savedSnapshot: {
          decision_id: p.decision_id,
          revision: p.revision,
          created_at: p.created_at,
          updated_at: p.updated_at,
          saved_at: p.saved_at,
          historicalResult: p.historicalResult,
        },
        scoreResult: p.historicalResult,
        scoreRevision: p.historicalResult ? computeScoringKey({
          decision_id: p.decision_id,
          title: p.title,
          description: p.description,
          options: p.options,
          criteria: p.criteria,
          values: p.values,
          weights: p.weights,
        }) : null,
        flipPoints: [],
        // Never restore active approval from a saved decision record
        approvedRevision: null,
        isHistorical: Boolean(p.historicalResult),
      };
    }
    case "SET_APPROVED":
      return {
        ...state,
        approvedRevision: action.revision,
      };
    case "SET_RESULTS":
      return {
        ...state,
        scoreResult: action.scoreResult,
        scoreRevision: action.revision,
        flipPoints: action.flipPoints,
        isHistorical: false,
      };
    case "MARK_SAVED":
      return {
        ...state,
        draft: { ...state.draft, decision_id: action.decision_id },
        savedSnapshot: {
          decision_id: action.decision_id,
          revision: action.revision,
          created_at: action.created_at,
          updated_at: action.updated_at,
          saved_at: action.updated_at,
          historicalResult: state.scoreResult,
        },
      };
    default:
      return state;
  }
}

type DecisionContextValue = {
  state: SharedDecisionState;
  dispatch: React.Dispatch<Action>;
  scoringKey: string;
  isApproved: boolean;
  isResultsOutdated: boolean;
  isDirty: boolean;
  draftStatus: DraftStatus;
  lastSavedAt: string | null;
  draftError: string | null;
  availableDrafts: PersistedDraftEnvelope[];
  pendingRecovery: PersistedDraftEnvelope | null;
  restoreRecoveredDraft: (draftId?: string) => void;
  discardRecoveredDraft: (draftId?: string) => void;
  continueWithSavedVersion: () => void;
};

const DecisionContext = createContext<DecisionContextValue | null>(null);

export function DecisionProvider({ children }: { children: React.ReactNode }) {
  const [state, dispatch] = useReducer(decisionReducer, undefined, loadInitialState);
  const [draftStatus, setDraftStatus] = useState<DraftStatus>("idle");
  const [lastSavedAt, setLastSavedAt] = useState<string | null>(null);
  const [draftError, setDraftError] = useState<string | null>(null);
  const [availableDrafts, setAvailableDrafts] = useState<PersistedDraftEnvelope[]>(() =>
    listPersistedDrafts(),
  );
  const [pendingRecovery, setPendingRecovery] = useState<PersistedDraftEnvelope | null>(() => {
    const all = listPersistedDrafts();
    if (all.length === 0) return null;
    try {
      const currentRaw = sessionStorage.getItem(STORAGE_KEY);
      if (currentRaw) {
        const parsed = JSON.parse(currentRaw) as Partial<SharedDecisionState>;
        if (parsed.draft && isDraftNonEmpty(parsed.draft)) {
          return null;
        }
      }
    } catch {
      // Ignore sessionStorage read issues.
    }
    return all[0];
  });

  const latestRef = useRef(state);
  latestRef.current = state;
  const didMountRef = useRef(false);
  const suppressNextAutosaveRef = useRef(false);
  const lastWrittenEpochRef = useRef<Record<string, number>>({});
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const flushAutosave = useCallback(() => {
    if (debounceRef.current) {
      clearTimeout(debounceRef.current);
      debounceRef.current = null;
    }
    const current = latestRef.current;
    if (!isDraftNonEmpty(current.draft)) {
      return;
    }
    const draftId = current.draft.decision_id;
    const expectedEpoch = lastWrittenEpochRef.current[draftId] ?? null;
    const result = writePersistedDraft(current.draft, current.savedSnapshot, expectedEpoch);
    if (result.ok) {
      lastWrittenEpochRef.current[draftId] = result.updatedEpoch;
      setDraftStatus("saved");
      setLastSavedAt(result.savedAt);
      setDraftError(null);
      setAvailableDrafts(listPersistedDrafts());
    } else {
      setDraftStatus("error");
      setDraftError(result.error);
    }
  }, []);

  useEffect(() => {
    try {
      sessionStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({
          ...state,
          // Never persist active approval flags into browser storage.
          approvedRevision: null,
        }),
      );
    } catch {
      // Ignore sessionStorage quota / private mode errors.
    }
  }, [state]);

  useEffect(() => {
    if (!didMountRef.current) {
      didMountRef.current = true;
      return;
    }
    if (pendingRecovery) {
      return;
    }
    if (suppressNextAutosaveRef.current) {
      suppressNextAutosaveRef.current = false;
      return;
    }
    if (!isDraftNonEmpty(state.draft)) {
      clearPersistedDraft(state.draft.decision_id);
      setAvailableDrafts(listPersistedDrafts());
      setDraftStatus("idle");
      setDraftError(null);
      return;
    }
    setDraftStatus("unsaved");
    if (debounceRef.current) {
      clearTimeout(debounceRef.current);
    }
    debounceRef.current = setTimeout(() => {
      setDraftStatus("saving");
      flushAutosave();
    }, AUTOSAVE_DEBOUNCE_MS);
  }, [state.draft, state.savedSnapshot, pendingRecovery, flushAutosave]);

  useEffect(() => {
    const onUnload = () => flushAutosave();
    const onVisibility = () => {
      if (document.visibilityState === "hidden") {
        flushAutosave();
      }
    };
    const onStorage = (event: StorageEvent) => {
      if (event.key === DRAFTS_STORAGE_KEY || event.key === LEGACY_DRAFT_STORAGE_KEY) {
        setAvailableDrafts(listPersistedDrafts());
      }
    };
    window.addEventListener("beforeunload", onUnload);
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("storage", onStorage);
    return () => {
      window.removeEventListener("beforeunload", onUnload);
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("storage", onStorage);
      if (debounceRef.current) {
        clearTimeout(debounceRef.current);
      }
    };
  }, [flushAutosave]);

  const restoreRecoveredDraft = useCallback(
    (draftId?: string) => {
      const target =
        (draftId ? availableDrafts.find((d) => d.draft_id === draftId) : null) ||
        pendingRecovery;
      if (!target) return;
      lastWrittenEpochRef.current[target.draft_id] = target.updated_epoch;
      suppressNextAutosaveRef.current = true;
      dispatch({
        type: "SET_DRAFT",
        updater: target.draft,
      });
      setDraftStatus("recovered");
      setLastSavedAt(target.saved_at);
      setPendingRecovery(null);
    },
    [availableDrafts, pendingRecovery],
  );

  const discardRecoveredDraft = useCallback(
    (draftId?: string) => {
      const targetId = draftId || pendingRecovery?.draft_id;
      if (!targetId) return;
      clearPersistedDraft(targetId);
      delete lastWrittenEpochRef.current[targetId];
      const remaining = listPersistedDrafts();
      setAvailableDrafts(remaining);
      if (pendingRecovery?.draft_id === targetId) {
        setPendingRecovery(remaining[0] ?? null);
      }
      setDraftStatus("idle");
      setDraftError(null);
    },
    [pendingRecovery],
  );

  const continueWithSavedVersion = useCallback(() => {
    if (pendingRecovery) {
      clearPersistedDraft(pendingRecovery.draft_id);
      delete lastWrittenEpochRef.current[pendingRecovery.draft_id];
      setAvailableDrafts(listPersistedDrafts());
    }
    setPendingRecovery(null);
    setDraftStatus("idle");
  }, [pendingRecovery]);

  const scoringKey = computeScoringKey(state.draft);
  const isApproved = state.approvedRevision !== null && state.approvedRevision === scoringKey;
  const isResultsOutdated =
    state.scoreResult !== null &&
    state.scoreRevision !== null &&
    state.scoreRevision !== scoringKey;
  const isDirty = state.savedSnapshot
    ? state.scoreRevision !== scoringKey ||
      state.draft.decision_id !== state.savedSnapshot.decision_id
    : isDraftNonEmpty(state.draft);

  return (
    <DecisionContext.Provider
      value={{
        state,
        dispatch,
        scoringKey,
        isApproved,
        isResultsOutdated,
        isDirty,
        draftStatus,
        lastSavedAt,
        draftError,
        availableDrafts,
        pendingRecovery,
        restoreRecoveredDraft,
        discardRecoveredDraft,
        continueWithSavedVersion,
      }}
    >
      {children}
    </DecisionContext.Provider>
  );
}

export function useDecisionState(): DecisionContextValue {
  const ctx = useContext(DecisionContext);
  if (!ctx) {
    throw new Error("useDecisionState must be used within DecisionProvider");
  }
  return ctx;
}
