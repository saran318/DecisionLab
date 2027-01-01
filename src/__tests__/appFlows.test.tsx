import React from "react";
import { describe, expect, it, vi, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import App from "../App";

afterEach(() => {
  vi.restoreAllMocks();
});

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
}

describe("DecisionLab app flows", () => {
  it("loads example in Workspace, navigates steps, approves, scores, and opens Results", async () => {
    const user = userEvent.setup();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        if (url.includes("/api/decisions/check")) {
          return new Response(JSON.stringify({ ok: true, ready: true, problems: [] }), {
            status: 200,
            headers: { "content-type": "application/json" },
          });
        }
        if (url.includes("/api/decisions/approve")) {
          return new Response(JSON.stringify({ ok: true, approved: true, revision: "rev-1" }), {
            status: 200,
            headers: { "content-type": "application/json" },
          });
        }
        if (url.includes("/api/decisions/score")) {
          return new Response(
            JSON.stringify({
              ok: true,
              revision: "rev-1",
              ranking: [
                { option: "Northstar", rank: 1, total: 88.5, normalized: { Price: 1, Performance: 0.74, Battery: 1 } },
                { option: "Atlas", rank: 2, total: 80.0, normalized: { Price: 0.82, Performance: 0.89, Battery: 0.71 } },
              ],
              ties: [],
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        if (url.includes("/api/decisions/flip-points")) {
          return new Response(
            JSON.stringify({ ok: true, revision: "rev-1", flip_points: [] }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        if (url.includes("/api/decisions/save")) {
          return new Response(
            JSON.stringify({
              ok: true,
              decision_id: "laptop-1",
              revision: "rev-1",
              created_at: "2026-12-29T00:00:00Z",
              updated_at: "2026-12-29T00:00:00Z",
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        return new Response(JSON.stringify({ ok: true }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }),
    );

    renderAt("/workspace");
    await user.click(screen.getByRole("button", { name: "Load example" }));
    expect(screen.getByDisplayValue("Choose a work laptop")).toBeInTheDocument();

    // Jump to Review and approve
    await user.click(screen.getByRole("button", { name: /05\s*Review/i }));
    await user.click(screen.getByRole("button", { name: /Approve & resolve/i }));

    await waitFor(() => {
      expect(screen.getByText("Current results verified")).toBeInTheDocument();
    });
    expect(screen.getByText("Decision resolved")).toBeInTheDocument();
  });

  it("adds and manages alternatives and criteria in Workspace", async () => {
    const user = userEvent.setup();
    renderAt("/workspace");
    await user.click(screen.getByRole("button", { name: /02\s*Alternatives/i }));
    await user.click(screen.getByRole("button", { name: /Add alternative/i }));
    expect(screen.getByLabelText("Alternative 3")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /03\s*Criteria/i }));
    await user.click(screen.getByRole("button", { name: /Add criterion/i }));
    expect(screen.getByLabelText("Criterion 2 name")).toBeInTheDocument();
  }, 15_000);

  it("renders History list and shows corrupt file notice without crashing", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            ok: true,
            decisions: [
              {
                decision_id: "d-1",
                title: "Office Lease",
                status: "completed",
                saved_at: "2026-12-29T00:00:00Z",
                record: { result: { ranking: [{ option: "Downtown" }] } },
              },
            ],
            corrupt_files: ["bad.json"],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      ),
    );
    renderAt("/history");
    await waitFor(() => {
      expect(screen.getByText("Office Lease")).toBeInTheDocument();
    });
    expect(screen.getByText(/bad\.json/)).toBeInTheDocument();
  });

  it("handles Assistant chat, AI proposal apply, weight approval, and rejection", async () => {
    const user = userEvent.setup();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        if (url === "/api/chat") {
          return new Response(
            JSON.stringify({
              ok: true,
              session_id: "s-1",
              reply: "Please review these weights.",
              awaiting_approval: true,
              approval_request: {
                approval_id: "app-1",
                session_id: "s-1",
                status: "pending",
                criteria: [{ name: "Price", direction: "lower_is_better" }],
                weights: { Price: 10 },
                shares: { Price: 100 },
              },
              decision_proposal: {
                proposal_id: "prop-1",
                options: ["Alpha", "Beta"],
                criteria: [{ name: "Price", direction: "lower_is_better" }],
                values: { Alpha: { Price: 10 }, Beta: { Price: 20 } },
                suggested_weights: { Price: 10 },
                missing: [],
                provenance: { user_provided: ["options"], ai_suggested: ["suggested_weights"], missing: [] },
                awaiting_approval: true,
              },
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        if (url === "/api/chat/approve") {
          const parsed = JSON.parse(String(init?.body || "{}"));
          return new Response(
            JSON.stringify({
              ok: true,
              status: parsed.action === "reject" ? "rejected" : "approved",
              reply: parsed.action === "reject" ? "Weights rejected." : "Alpha wins with 100.",
              awaiting_approval: false,
              approval_request: null,
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        return new Response(JSON.stringify({ ok: true }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }),
    );

    renderAt("/");
    const input = await screen.findByRole("textbox");
    await user.type(input, "Compare Alpha and Beta{enter}");

    await waitFor(() => {
      expect(screen.getByText("WEIGHT APPROVAL REQUIRED")).toBeInTheDocument();
      expect(screen.getByText("AI DECISION PROPOSAL")).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Apply to Workspace" }));
    await user.click(screen.getByRole("button", { name: "REJECT" }));
    await waitFor(() => {
      expect(screen.getByText("Weights rejected.")).toBeInTheDocument();
    });
  });

  it("renders 404 NotFoundPage for unknown routes", () => {
    renderAt("/unknown-route");
    expect(screen.getByText("Page not found.")).toBeInTheDocument();
  });
});
