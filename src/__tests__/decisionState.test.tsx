import React from "react";
import { describe, expect, it, vi } from "vitest";
import { render, screen, act } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  buildCleanPayload,
  computeScoringKey,
  createEmptyDraft,
  DecisionProvider,
  useDecisionState,
} from "../decisionState";

function Probe() {
  const {
    state,
    dispatch,
    isApproved,
    draftStatus,
    draftError,
    availableDrafts,
    pendingRecovery,
    restoreRecoveredDraft,
    discardRecoveredDraft,
  } = useDecisionState();
  return (
    <div>
      <span data-testid="id">{state.draft.decision_id}</span>
      <span data-testid="title">{state.draft.title}</span>
      <span data-testid="status">{draftStatus}</span>
      <span data-testid="error">{draftError || ""}</span>
      <span data-testid="approved">{String(isApproved)}</span>
      <span data-testid="count">{availableDrafts.length}</span>
      <span data-testid="ids">{availableDrafts.map((d) => d.draft_id).join(",")}</span>
      <span data-testid="recovery">{pendingRecovery ? pendingRecovery.draft.title : "none"}</span>
      <button
        type="button"
        onClick={() =>
          dispatch({
            type: "SET_DRAFT",
            updater: (d) => ({ ...d, decision_id: "dec-alpha", title: "Alpha Choice" }),
          })
        }
      >
        Set Alpha
      </button>
      <button
        type="button"
        onClick={() =>
          dispatch({
            type: "SET_DRAFT",
            updater: (d) => ({ ...d, decision_id: "dec-beta", title: "Beta Choice" }),
          })
        }
      >
        Set Beta
      </button>
      <button type="button" onClick={() => restoreRecoveredDraft()}>
        Restore
      </button>
      <button type="button" onClick={() => discardRecoveredDraft("dec-alpha")}>
        Discard Alpha
      </button>
      <button type="button" onClick={() => discardRecoveredDraft()}>
        Discard Pending
      </button>
    </div>
  );
}

describe("decisionState helpers & multi-draft provider", () => {
  it("excludes cosmetic title changes from computeScoringKey", () => {
    const base = {
      ...createEmptyDraft(),
      options: ["A", "B"],
      criteria: [{ name: "Price", direction: "lower_is_better" as const }],
      values: { A: { Price: 10 }, B: { Price: 20 } },
      weights: { Price: 5 },
    };
    expect(computeScoringKey({ ...base, title: "Title 1" })).toBe(
      computeScoringKey({ ...base, title: "Title 2" }),
    );
  });

  it("preserves numeric zero in buildCleanPayload and omits empty strings", () => {
    const cleaned = buildCleanPayload({
      decision_id: "d1",
      title: "Zero test",
      description: "",
      options: ["A", "B", ""],
      criteria: [
        { name: "Price", direction: "lower_is_better" },
        { name: "Speed", direction: "higher_is_better" },
      ],
      values: {
        A: { Price: 0, Speed: "" },
        B: { Price: 10, Speed: 8 },
      },
      weights: { Price: 0, Speed: 5 },
    });
    expect(cleaned.options).toEqual(["A", "B"]);
    expect(cleaned.values.A.Price).toBe(0);
    expect("Speed" in cleaned.values.A).toBe(false);
    expect(cleaned.weights.Price).toBe(0);
  });

  it("migrates legacy v1 draft into v2 multi-draft map safely", async () => {
    const user = userEvent.setup();
    localStorage.setItem(
      "decisionlab.draft.v1",
      JSON.stringify({
        schema_version: 1,
        saved_at: "2026-12-29T00:00:00Z",
        draft: {
          ...createEmptyDraft(),
          decision_id: "legacy-1",
          title: "Recovered Laptop",
          options: ["Atlas", "Meridian"],
          criteria: [{ name: "Price", direction: "lower_is_better" }],
          values: {},
          weights: { Price: 5 },
        },
        saved_snapshot: null,
      }),
    );

    render(
      <DecisionProvider>
        <Probe />
      </DecisionProvider>,
    );

    expect(screen.getByTestId("recovery").textContent).toBe("Recovered Laptop");
    expect(screen.getByTestId("approved").textContent).toBe("false");
    expect(localStorage.getItem("decisionlab.draft.v1")).toBeNull();
    expect(localStorage.getItem("decisionlab.drafts.v2")).toContain("legacy-1");

    await user.click(screen.getByText("Restore"));
    expect(screen.getByTestId("title").textContent).toBe("Recovered Laptop");
    expect(screen.getByTestId("status").textContent).toBe("recovered");
    expect(screen.getByTestId("approved").textContent).toBe("false");
  });

  it("stores independent drafts and discards only the selected draft", async () => {
    const user = userEvent.setup();
    localStorage.setItem(
      "decisionlab.drafts.v2",
      JSON.stringify({
        schema_version: 2,
        drafts: {
          "dec-alpha": {
            schema_version: 2,
            draft_id: "dec-alpha",
            saved_at: "2026-12-29T01:00:00Z",
            updated_epoch: 2000,
            draft: { ...createEmptyDraft(), decision_id: "dec-alpha", title: "Alpha" },
            saved_snapshot: null,
          },
          "dec-beta": {
            schema_version: 2,
            draft_id: "dec-beta",
            saved_at: "2026-12-29T00:00:00Z",
            updated_epoch: 1000,
            draft: { ...createEmptyDraft(), decision_id: "dec-beta", title: "Beta" },
            saved_snapshot: null,
          },
        },
      }),
    );
    render(
      <DecisionProvider>
        <Probe />
      </DecisionProvider>,
    );
    expect(screen.getByTestId("count").textContent).toBe("2");
    await user.click(screen.getByText("Discard Alpha"));
    expect(screen.getByTestId("count").textContent).toBe("1");
    expect(screen.getByTestId("ids").textContent).toBe("dec-beta");
    expect(screen.getByTestId("recovery").textContent).toBe("Beta");
  });

  it("blocks stale cross-tab writes when another tab saved a newer epoch", async () => {
    vi.useFakeTimers();
    render(
      <DecisionProvider>
        <Probe />
      </DecisionProvider>,
    );

    await act(async () => {
      screen.getByText("Set Alpha").click();
    });
    await act(async () => {
      vi.advanceTimersByTime(600);
    });
    expect(screen.getByTestId("status").textContent).toBe("saved");

    // Simulate another tab writing a much newer revision of dec-alpha.
    const current = JSON.parse(localStorage.getItem("decisionlab.drafts.v2")!);
    current.drafts["dec-alpha"].updated_epoch = Date.now() + 60_000;
    current.drafts["dec-alpha"].draft.title = "Newer Tab Alpha";
    localStorage.setItem("decisionlab.drafts.v2", JSON.stringify(current));

    await act(async () => {
      screen.getByText("Set Alpha").click();
    });
    await act(async () => {
      vi.advanceTimersByTime(600);
    });
    expect(screen.getByTestId("status").textContent).toBe("error");
    expect(screen.getByTestId("error").textContent).toMatch(/another tab/i);

    const preserved = JSON.parse(localStorage.getItem("decisionlab.drafts.v2")!);
    expect(preserved.drafts["dec-alpha"].draft.title).toBe("Newer Tab Alpha");
    vi.useRealTimers();
  });

  it("handles debounced autosave and localStorage quota errors gracefully", async () => {
    vi.useFakeTimers();
    const setItemSpy = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("Quota exceeded", "QuotaExceededError");
    });
    render(
      <DecisionProvider>
        <Probe />
      </DecisionProvider>,
    );
    await act(async () => {
      screen.getByText("Set Beta").click();
    });
    await act(async () => {
      vi.advanceTimersByTime(600);
    });
    expect(screen.getByTestId("status").textContent).toBe("error");
    setItemSpy.mockRestore();
    vi.useRealTimers();
  });
});
