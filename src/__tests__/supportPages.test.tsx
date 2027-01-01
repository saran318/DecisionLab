import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import App from "../App";

function renderRoute(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
}

describe("DL-1 Supporting Pages & Footer", () => {
  const routes: Array<[string, string, RegExp]> = [
    ["/about", "About DecisionLab", /About Us · DecisionLab/],
    ["/how-it-works", "How It Works", /How It Works · DecisionLab/],
    ["/faq", "Frequently Asked Questions", /FAQ · DecisionLab/],
    ["/privacy", "Privacy Policy", /Privacy Policy · DecisionLab/],
    ["/terms", "Terms of Service", /Terms of Service · DecisionLab/],
    ["/contact", "Contact Us", /Contact Us · DecisionLab/],
    ["/ai-usage-policy", "AI Usage Policy", /AI Usage Policy · DecisionLab/],
    ["/error", "Something went wrong", /Unexpected Error · DecisionLab/],
    ["/does-not-exist", "Page not found", /Page Not Found · DecisionLab/],
  ];

  it.each(routes)("renders %s (%s) with metadata and footer links", (path, heading, titleRe) => {
    renderRoute(path);
    expect(screen.getByRole("heading", { level: 1, name: heading })).toBeInTheDocument();
    expect(document.title).toMatch(titleRe);
    // Persistent single-line footer links present.
    expect(screen.getByRole("contentinfo", { name: "Site footer" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Privacy" })).toHaveAttribute("href", "/privacy");
    expect(screen.getByRole("link", { name: "Terms" })).toHaveAttribute("href", "/terms");
    expect(screen.getByRole("link", { name: "AI Usage" })).toHaveAttribute("href", "/ai-usage-policy");
    // Four main nav tabs preserved.
    expect(screen.getByRole("navigation", { name: "Primary navigation" })).toBeInTheDocument();
  });

  it("flags owner-review notices on Privacy, Terms, and Contact pages", () => {
    const { unmount } = renderRoute("/privacy");
    expect(screen.getByRole("note")).toHaveTextContent(/Owner review required/i);
    unmount();

    const r2 = renderRoute("/terms");
    expect(screen.getByRole("note")).toHaveTextContent(/Owner review required/i);
    r2.unmount();

    renderRoute("/contact");
    expect(screen.getByRole("note")).toHaveTextContent(/Owner review required/i);
  });
});
