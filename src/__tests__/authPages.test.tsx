import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import App from "../App";
import { AUTH_TAGLINES, RotatingTagline } from "../components/auth/RotatingTagline";

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("DL-1 Access Terminal — Authentication UI routes", () => {
  it("renders Welcome back login enclosure with DL monogram, Google, password toggle, and no main app nav", async () => {
    const user = userEvent.setup();
    renderAt("/login");
    expect(screen.getByText("ACCESS TERMINAL")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Welcome back" })).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "DL" })).toBeInTheDocument();
    expect(screen.queryByRole("navigation", { name: "Primary navigation" })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Email address")).toBeInTheDocument();
    const pw = screen.getByLabelText("Password");
    expect(pw).toHaveAttribute("type", "password");
    await user.click(screen.getByRole("button", { name: /show password/i }));
    expect(pw).toHaveAttribute("type", "text");
    expect(screen.getByRole("button", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Continue with Google" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Forgot password?" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Create account" })).toBeInTheDocument();
  });

  it("validates password matching on registration page", async () => {
    const user = userEvent.setup();
    renderAt("/register");
    expect(screen.getByRole("heading", { name: "Create account" })).toBeInTheDocument();
    await user.type(screen.getByLabelText("Full name (optional)"), "Ada Lovelace");
    await user.type(screen.getByLabelText("Email address"), "test@example.com");
    await user.type(screen.getByLabelText("Password"), "password123");
    await user.type(screen.getByLabelText("Confirm password"), "mismatch123");
    await user.click(screen.getByRole("button", { name: "Create account" }));
    expect(screen.getByRole("alert")).toHaveTextContent(/do not match/i);
  });

  it("renders verify-email page with accessible code input and resend button", () => {
    renderAt("/verify-email");
    expect(screen.getByText("VERIFY ACCOUNT")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Verify email" })).toBeInTheDocument();
    expect(screen.getByLabelText("Verification code")).toHaveAttribute("autoComplete", "one-time-code");
    expect(screen.getByRole("button", { name: "Verify code" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Resend code" })).toBeInTheDocument();
  });

  it("submits password recovery without disclosing account existence", async () => {
    const user = userEvent.setup();
    renderAt("/forgot-password");
    expect(screen.getByRole("heading", { name: "Reset password" })).toBeInTheDocument();
    await user.type(screen.getByLabelText("Email address"), "user@example.com");
    await user.click(screen.getByRole("button", { name: "Send reset code" }));
    expect(screen.getByText(/if an account exists/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Have a reset code?" })).toBeInTheDocument();
  });

  it("validates password match on reset-password page", async () => {
    const user = userEvent.setup();
    renderAt("/reset-password");
    await user.type(screen.getByLabelText("Email address"), "user@example.com");
    await user.type(screen.getByLabelText("Reset code"), "123456");
    await user.type(screen.getByLabelText("New password"), "NewPass123!");
    await user.type(screen.getByLabelText("Confirm new password"), "OtherPass123!");
    await user.click(screen.getByRole("button", { name: "Update password" }));
    expect(screen.getByRole("alert")).toHaveTextContent(/do not match/i);
  });

  it("rejects invalid OAuth callback state safely", async () => {
    renderAt("/auth/callback?code=fake&state=wrong-state");
    expect(await screen.findByRole("alert")).toHaveTextContent(/invalid or expired sign-in state/i);
    expect(screen.getByRole("link", { name: "Return to sign in" })).toBeInTheDocument();
  });

  it("handles OAuth cancellation error cleanly", async () => {
    renderAt("/auth/callback?error=access_denied&error_description=User%20cancelled%20sign-in");
    expect(await screen.findByRole("alert")).toHaveTextContent(/cancelled/i);
  });

  it("renders account settings panel", () => {
    renderAt("/account");
    expect(screen.getByText("ACCOUNT PANEL")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to Workspace" })).toBeInTheDocument();
  });
});

describe("RotatingTagline CRT component", () => {
  it("synchronizes indicators, allows manual selection, and supports pause", async () => {
    const user = userEvent.setup();
    render(<RotatingTagline />);
    const seg2 = screen.getByRole("button", { name: `Show tagline 2: ${AUTH_TAGLINES[1]}` });
    await user.click(seg2);
    expect(seg2).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText(AUTH_TAGLINES[1])).toBeInTheDocument();

    const pauseBtn = screen.getByRole("button", { name: /pause tagline rotation/i });
    await user.click(pauseBtn);
    expect(pauseBtn).toHaveAttribute("aria-pressed", "true");
  });

  it("respects prefers-reduced-motion with static text and cleans up timers", () => {
    vi.useFakeTimers();
    vi.stubGlobal(
      "matchMedia",
      vi.fn().mockImplementation((query: string) => ({
        matches: query.includes("prefers-reduced-motion"),
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      })),
    );
    const { unmount } = render(<RotatingTagline />);
    expect(screen.getAllByText(AUTH_TAGLINES[0]).length).toBe(2);
    expect(document.querySelector(".dl1-tagline-text")?.textContent).toBe(AUTH_TAGLINES[0]);
    expect(screen.queryByRole("button", { name: /pause tagline rotation/i })).not.toBeInTheDocument();
    act(() => {
      vi.advanceTimersByTime(5000);
    });
    expect(document.querySelector(".dl1-tagline-text")?.textContent).toBe(AUTH_TAGLINES[0]);
    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });
});
