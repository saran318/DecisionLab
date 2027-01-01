import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AdaptiveThinkingIndicator } from "./AdaptiveThinkingIndicator";
import {
  detectThinkingCategory,
  getNextThinkingIndex,
  getThinkingWords,
  THINKING_WORDS,
} from "../utils/adaptiveThinking";

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("adaptiveThinking utility", () => {
  it("detects each supported decision category and falls back to general", () => {
    expect(detectThinkingCategory({ prompt: "Help me budget monthly rent and savings" })).toBe("financial");
    expect(detectThinkingCategory({ prompt: "Compare two job offers and career growth" })).toBe("career");
    expect(detectThinkingCategory({ prompt: "Choose between React, Vue, and Angular for our API stack" })).toBe("technology");
    expect(detectThinkingCategory({ prompt: "Which laptop battery and camera should I buy?" })).toBe("shopping");
    expect(detectThinkingCategory({ prompt: "Plan a vacation flight and hotel itinerary" })).toBe("travel");
    expect(detectThinkingCategory({ prompt: "Reflect on personal family happiness and sleep habits" })).toBe("personal");
    expect(detectThinkingCategory({ prompt: "Option A vs Option B" })).toBe("general");
    expect(detectThinkingCategory({})).toBe("general");
  });

  it("reuses built-in decision template titles and criteria", () => {
    expect(detectThinkingCategory({ title: "Choose a technology stack" })).toBe("technology");
    expect(detectThinkingCategory({ title: "Compare job offers" })).toBe("career");
    expect(
      detectThinkingCategory({
        criteria: ["Price", "Performance", "Battery Life", "Portability"],
      }),
    ).toBe("shopping");
  });

  it("never repeats consecutive words when advancing", () => {
    for (const words of Object.values(THINKING_WORDS)) {
      for (let i = 0; i < words.length; i += 1) {
        const next = getNextThinkingIndex(i, words);
        expect(words[next]).not.toBe(words[i]);
      }
    }
    expect(getThinkingWords({ prompt: "trip flight" }).words).toEqual([...THINKING_WORDS.travel]);
  });
});

describe("AdaptiveThinkingIndicator", () => {
  it("renders nothing when inactive", () => {
    render(<AdaptiveThinkingIndicator active={false} context={{ prompt: "budget" }} />);
    expect(screen.queryByTestId("adaptive-thinking-indicator")).not.toBeInTheDocument();
  });

  it("types, holds, erases, and rotates words with a stable aria-label", () => {
    vi.useFakeTimers();
    render(
      <AdaptiveThinkingIndicator
        active
        context={{ prompt: "budget savings expense" }}
      />,
    );

    const el = screen.getByTestId("adaptive-thinking-indicator");
    expect(el).toHaveAttribute("role", "status");
    expect(el).toHaveAttribute("aria-label", "Assistant is thinking");
    expect(el).toHaveAttribute("data-thinking-category", "financial");
    expect(el).toHaveAttribute("data-word-index", "0");

    // Complete typing first word ("BUDGETING...")
    act(() => {
      vi.advanceTimersByTime(650);
    });
    expect(el.textContent).toContain("BUDGETING...");

    // Hold + erase + switch to second word ("ESTIMATING...")
    act(() => {
      vi.advanceTimersByTime(2500);
    });
    expect(el).toHaveAttribute("data-word-index", "1");

    // Unmounting clears all pending timers cleanly without errors
    const pendingCount = vi.getTimerCount();
    expect(pendingCount).toBeGreaterThan(0);
  });

  it("cleans up timers on unmount and immediately hides when active becomes false", () => {
    vi.useFakeTimers();
    const { rerender, unmount } = render(
      <AdaptiveThinkingIndicator active context={{ prompt: "react typescript stack" }} />,
    );
    expect(screen.getByTestId("adaptive-thinking-indicator")).toBeInTheDocument();

    rerender(<AdaptiveThinkingIndicator active={false} context={{ prompt: "react typescript stack" }} />);
    expect(screen.queryByTestId("adaptive-thinking-indicator")).not.toBeInTheDocument();
    expect(vi.getTimerCount()).toBe(0);

    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("renders a static contextual word when prefers-reduced-motion is enabled", () => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn().mockImplementation((query: string) => ({
        matches: query.includes("prefers-reduced-motion"),
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      })),
    );
    render(<AdaptiveThinkingIndicator active context={{ prompt: "flight hotel vacation" }} />);
    const el = screen.getByTestId("adaptive-thinking-indicator");
    expect(el.textContent).toContain("PLANNING...");
    expect(el.querySelector(".adaptive-thinking-cursor")).toHaveClass("is-static");
  });
});
