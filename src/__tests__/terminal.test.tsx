import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import App from "../App";

function openAssistant() {
  render(<MemoryRouter initialEntries={["/assistant"]}><App /></MemoryRouter>);
}

afterEach(() => vi.unstubAllGlobals());

describe("DL-1 assistant", () => {
  it("prefills a decision without sending it or replacing a typed message", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn(async () => Response.json({ configured: true }));
    vi.stubGlobal("fetch", fetchMock);
    openAssistant();
    const example = await screen.findByRole("button", { name: "Choose a laptop" });
    await user.click(example);
    const input = screen.getByRole("textbox", { name: "Message" });
    expect(input).toHaveFocus();
    expect((input as HTMLTextAreaElement).value).toContain("laptop");
    expect(screen.queryByRole("group", { name: "Example decisions" })).not.toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalledWith("/api/chat", expect.anything());
    await user.clear(input);
    expect(screen.getByRole("button", { name: "Compare colleges" })).toBeVisible();
    await user.click(screen.getByRole("link", { name: "Workspace" }));
    await user.click(screen.getByRole("button", { name: "Load example" }));
    await user.click(screen.getByRole("link", { name: "Assistant" }));
    expect(await screen.findByRole("group", { name: "Workspace prompts" })).toBeVisible();
  });

  it("keeps shortcuts, multiline input, mode selection and the session meter in sync", async () => {
    const user = userEvent.setup();
    const usage = { messages_used: 3, daily_limit: 12, messages_remaining: 9, ai_available: true };
    const submit = vi.fn();
    vi.stubGlobal("fetch", async (path: string, init?: RequestInit) => {
      if (path === "/api/chat/status") return Response.json({ configured: true });
      if (path.startsWith("/api/chat/usage")) return Response.json(usage);
      if (path === "/api/chat") {
        submit(JSON.parse(String(init?.body)));
        return Response.json({
          ok: true, reply: "Checked your inputs.",
          usage: { ...usage, messages_used: 4, messages_remaining: 8 },
        });
      }
      throw new Error("Unexpected request");
    });

    openAssistant();
    const input = await screen.findByRole("textbox", { name: "Message" });
    expect(screen.getByRole("link", { name: "Assistant" })).toHaveAttribute("aria-current", "page");
    expect(await screen.findByText("Harness configured")).toBeInTheDocument();
    expect(screen.queryByText("Harness connected")).not.toBeInTheDocument();
    expect(screen.getByText("9 remaining today")).toBeInTheDocument();
    const dial = screen.getByRole("slider", { name: "Model" });
    dial.focus();
    await user.keyboard("{Home}");
    expect(dial).toHaveAttribute("aria-valuetext", "Check");
    await user.keyboard("{F2}");
    expect(input).toHaveFocus();
    expect(input).toHaveValue("Check inputs");
    await user.keyboard("{Shift>}{Enter}{/Shift}Compare options");
    expect(submit).not.toHaveBeenCalled();
    await user.keyboard("{Enter}");
    expect(await screen.findByText("Checked your inputs.")).toBeInTheDocument();
    expect(submit).toHaveBeenCalledWith(expect.objectContaining({
      message: "Check inputs\nCompare options",
      decision_context: expect.objectContaining({ mode: "Check" }),
    }));
    expect(screen.getByText("Harness connected")).toBeInTheDocument();
    expect(screen.getByText("8 remaining today")).toBeInTheDocument();
  });

  it("keeps the MCP instructions available when service checks fail", async () => {
    const user = userEvent.setup();
    vi.stubGlobal("fetch", async () => Response.json({}, { status: 404 }));
    openAssistant();
    expect(await screen.findByText("API offline")).toBeInTheDocument();
    expect(await screen.findByText("Usage unavailable")).toBeInTheDocument();
    expect(screen.queryByText("Harness connected")).not.toBeInTheDocument();
    await user.click(screen.getByText("Connect via MCP"));
    await user.click(screen.getByRole("button", { name: "Copy MCP config" }));
    await waitFor(() => expect(screen.getByText("Copied config")).toBeVisible());
    expect(await navigator.clipboard.readText()).toContain("backend.server.mcp_server");
    await user.keyboard("{Control>}k{/Control}");
    expect(screen.getByRole("textbox", { name: "Message" })).toHaveFocus();
  });
});
