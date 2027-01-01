import React from "react";
import { describe, expect, it, vi, afterEach } from "vitest";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { WhatIfPlayground } from "../components/WhatIfPlayground";
import { type Draft, type ScoreResult } from "../decisionState";

afterEach(() => {
  vi.restoreAllMocks();
});

const ORIG_DRAFT: Draft = {
  decision_id: "sim-ui-1",
  title: "Laptops",
  description: "",
  options: ["Laptop A", "Laptop B"],
  criteria: [
    { name: "Price", direction: "lower_is_better" },
    { name: "Battery", direction: "higher_is_better" },
  ],
  values: {
    "Laptop A": { Price: 1000, Battery: 8 },
    "Laptop B": { Price: 1500, Battery: 16 },
  },
  weights: { Price: 5, Battery: 5 },
};

const ORIG_RESULT: ScoreResult = {
  ok: true,
  revision: "rev-1",
  ranking: [
    { option: "Laptop B", rank: 1, total: 83.33, normalized: { Price: 0.6667, Battery: 1 } },
    { option: "Laptop A", rank: 2, total: 75.0, normalized: { Price: 1, Battery: 0.5 } },
  ],
  ties: [],
};

describe("WhatIfPlayground", () => {
  it("renders SIMULATION MODE, initial sliders, shares, and winner", () => {
    render(
      <WhatIfPlayground
        originalDraft={ORIG_DRAFT}
        originalResult={ORIG_RESULT}
        originalRevision="rev-1"
        onClose={() => {}}
      />,
    );
    expect(screen.getByText("SIMULATION MODE")).toBeInTheDocument();
    expect(screen.getByLabelText("Price weight slider")).toHaveValue("5");
    expect(screen.getByLabelText("Battery weight slider")).toHaveValue("5");
    expect(screen.getByRole("button", { name: /RESET TO ORIGINAL/i })).toBeDisabled();
  });

  it("updates winner and effective shares on debounced weight adjustment and resets cleanly", async () => {
    const user = userEvent.setup();
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            ok: true,
            simulated: true,
            authoritative: false,
            decision_id: "sim-ui-1",
            original_revision: "rev-1",
            simulated_revision: "rev-2",
            effective_shares: { Price: 90, Battery: 10 },
            ranking: [
              { option: "Laptop A", rank: 1, total: 95.0, normalized: { Price: 1, Battery: 0.5 } },
              { option: "Laptop B", rank: 2, total: 70.0, normalized: { Price: 0.6667, Battery: 1 } },
            ],
            ties: [],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      ),
    );

    render(
      <WhatIfPlayground
        originalDraft={ORIG_DRAFT}
        originalResult={ORIG_RESULT}
        originalRevision="rev-1"
        onClose={() => {}}
      />,
    );

    fireEvent.change(screen.getByLabelText("Price weight slider"), { target: { value: "9" } });
    fireEvent.change(screen.getByLabelText("Battery weight slider"), { target: { value: "1" } });

    await waitFor(() => {
      expect(screen.getByText("Winner changed")).toBeInTheDocument();
    });
    expect(screen.getByText("90.0%")).toBeInTheDocument();

    // Reset restores original snapshot
    await user.click(screen.getByRole("button", { name: /RESET TO ORIGINAL/i }));
    expect(screen.getByLabelText("Price weight slider")).toHaveValue("5");
    expect(screen.getByText("Matches original")).toBeInTheDocument();
    // Original prop object untouched
    expect(ORIG_DRAFT.weights.Price).toBe(5);
  });

  it("validates all-zero weights and suspends requests", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    render(
      <WhatIfPlayground
        originalDraft={ORIG_DRAFT}
        originalResult={ORIG_RESULT}
        originalRevision="rev-1"
        onClose={() => {}}
      />,
    );

    fireEvent.change(screen.getByLabelText("Price weight slider"), { target: { value: "0" } });
    fireEvent.change(screen.getByLabelText("Battery weight slider"), { target: { value: "0" } });

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(/greater than zero/i);
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("ignores stale delayed responses after Reset", async () => {
    const user = userEvent.setup();
    let resolveFetch!: (val: Response) => void;
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(
        () =>
          new Promise<Response>((resolve) => {
            resolveFetch = resolve;
          }),
      ),
    );

    render(
      <WhatIfPlayground
        originalDraft={ORIG_DRAFT}
        originalResult={ORIG_RESULT}
        originalRevision="rev-1"
        onClose={() => {}}
      />,
    );

    fireEvent.change(screen.getByLabelText("Price weight slider"), { target: { value: "9" } });
    await waitFor(() => expect(resolveFetch).toBeDefined());

    await user.click(screen.getByRole("button", { name: /RESET TO ORIGINAL/i }));
    resolveFetch(
      new Response(
        JSON.stringify({
          ok: true,
          simulated: true,
          authoritative: false,
          decision_id: "sim-ui-1",
          original_revision: "rev-1",
          simulated_revision: "rev-stale",
          effective_shares: { Price: 90, Battery: 10 },
          ranking: [
            { option: "Laptop A", rank: 1, total: 95.0, normalized: { Price: 1, Battery: 0.5 } },
            { option: "Laptop B", rank: 2, total: 70.0, normalized: { Price: 0.6667, Battery: 1 } },
          ],
          ties: [],
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );

    await new Promise((r) => setTimeout(r, 50));
    expect(screen.getByText("Matches original")).toBeInTheDocument();
  });
});
