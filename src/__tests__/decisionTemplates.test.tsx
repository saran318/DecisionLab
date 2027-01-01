import React from "react";
import { describe, expect, it, vi, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import App from "../App";
import {
  DECISION_TEMPLATES,
  instantiateTemplateDraft,
} from "../data/decisionTemplates";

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

describe("Phase 3A — Built-in decision templates", () => {
  it("defines exactly five templates with unique ids, valid criteria, directions, and weights", () => {
    expect(DECISION_TEMPLATES).toHaveLength(5);
    const ids = DECISION_TEMPLATES.map((t) => t.id);
    expect(new Set(ids).size).toBe(5);
    for (const tpl of DECISION_TEMPLATES) {
      expect(tpl.criteria.length).toBeGreaterThanOrEqual(4);
      for (const c of tpl.criteria) {
        expect(["higher_is_better", "lower_is_better"]).toContain(c.direction);
        expect(c.suggestedWeight).toBeGreaterThanOrEqual(0);
        expect(c.suggestedWeight).toBeLessThanOrEqual(10);
      }
      expect(tpl.criteria.some((c) => c.suggestedWeight > 0)).toBe(true);
    }
  });

  it("creates independent drafts with empty alternatives/values and never mutates defaults", () => {
    const laptop = DECISION_TEMPLATES[0];
    const d1 = instantiateTemplateDraft(laptop);
    const d2 = instantiateTemplateDraft(laptop);
    expect(d1.decision_id).not.toBe(d2.decision_id);
    expect(d1.title).toBe("Choose the best laptop");
    expect(d1.options).toEqual(["", ""]);
    expect(d1.values).toEqual({});

    d1.criteria[0].name = "Mutated";
    d1.weights.Price = 10;
    const d3 = instantiateTemplateDraft(laptop);
    expect(d3.criteria[0].name).toBe("Price");
    expect(d3.weights.Price).toBe(3);
  });

  it("opens template picker, previews criteria, applies template without AI calls, and respects confirmation", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);

    renderAt("/workspace");
    await user.click(screen.getByRole("button", { name: "Use Template" }));
    expect(screen.getAllByRole("button", { name: "Use Template" }).length).toBe(6); // toggle + 5 cards

    // Preview first template
    await user.click(screen.getAllByRole("button", { name: "Preview" })[0]);
    expect(screen.getByText(/Price \(↓\)/)).toBeInTheDocument();

    // Apply Laptop Comparison on empty draft (no confirm needed)
    await user.click(screen.getAllByRole("button", { name: "Use Template" })[1]);
    expect(screen.getByLabelText("Decision title")).toHaveValue("Choose the best laptop");
    expect(fetchMock).not.toHaveBeenCalled();

    // Non-empty draft: declining confirmation preserves current title
    await user.click(screen.getByRole("button", { name: "Use Template" }));
    await user.click(screen.getAllByRole("button", { name: "Use Template" })[2]);
    expect(confirmSpy).toHaveBeenCalled();
    expect(screen.getByLabelText("Decision title")).toHaveValue("Choose the best laptop");

    // Accepting confirmation switches to College Selection
    confirmSpy.mockReturnValue(true);
    await user.click(screen.getAllByRole("button", { name: "Use Template" })[2]);
    expect(screen.getByLabelText("Decision title")).toHaveValue("Choose the best college");
    expect(screen.getByText("Draft")).toBeInTheDocument();
  }, 15_000);
});
