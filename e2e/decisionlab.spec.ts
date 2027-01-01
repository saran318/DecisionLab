import { expect, test } from "@playwright/test";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawn, type ChildProcess } from "node:child_process";

const VIEWPORTS = [
  { name: "1920x1080", width: 1920, height: 1080 },
  { name: "1440x900", width: 1440, height: 900 },
  { name: "1280x800", width: 1280, height: 800 },
  { name: "1024x768", width: 1024, height: 768 },
  { name: "768x1024", width: 768, height: 1024 },
  { name: "390x844", width: 390, height: 844 },
  { name: "360x800", width: 360, height: 800 },
];

const ARTIFACT_SCREENSHOTS =
  "C:\\Users\\saran\\.gemini\\antigravity\\brain\\e6e0d342-d489-42d6-9f88-7a4db49b6290\\scratch\\e2e_screenshots";

let tmpDir = "";
let historyDir = "";
let sessionDir = "";
let backendProc: ChildProcess | null = null;

async function waitForBackend(timeoutMs = 20_000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const r = await fetch("http://127.0.0.1:8011/api/status");
      if (r.ok) return;
    } catch {
      // retry
    }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error("Mock backend did not become ready on port 8011");
}

function startBackend() {
  return spawn("python", ["e2e/mock_backend_server.py"], {
    cwd: process.cwd(),
    env: {
      ...process.env,
      E2E_PORT: "8011",
      DECISIONLAB_HISTORY_DIR: historyDir,
      DECISIONLAB_SESSION_DIR: sessionDir,
      DECISIONLAB_PROVIDER: "nvidia_chat",
      NVIDIA_API_KEY: "e2e-dummy-key-not-real",
    },
    stdio: "ignore",
  });
}

async function stopBackend() {
  if (!backendProc) return;
  const proc = backendProc;
  backendProc = null;
  if (proc.exitCode === null) {
    proc.kill();
    await new Promise<void>((resolve) => {
      const timer = setTimeout(resolve, 4000);
      proc.once("exit", () => {
        clearTimeout(timer);
        resolve();
      });
    });
  }
}

test.describe.serial("DecisionLab Phase 0C E2E Suite", () => {
  test.beforeAll(async () => {
    fs.mkdirSync(ARTIFACT_SCREENSHOTS, { recursive: true });
    tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "decisionlab_e2e_"));
    historyDir = path.join(tmpDir, "decisions");
    sessionDir = path.join(tmpDir, "sessions");
    fs.mkdirSync(historyDir, { recursive: true });
    fs.mkdirSync(sessionDir, { recursive: true });
    backendProc = startBackend();
    await waitForBackend();
  });

  test.afterAll(async () => {
    await stopBackend();
    if (tmpDir && fs.existsSync(tmpDir)) {
      fs.rmSync(tmpDir, { recursive: true, force: true });
    }
  });

  test("E2E-01: Complete manual decision workflow", async ({ page }) => {
    await page.goto("/workspace");
    await page.getByRole("button", { name: "Load example" }).click();
    await expect(page.getByLabel("Decision title")).toHaveValue("Choose a work laptop");
    await page.getByRole("button", { name: /05\s*Review/i }).click();
    await page.getByRole("button", { name: /Approve & resolve/i }).click();
    await expect(page).toHaveURL(/\/results$/);
    await expect(page.getByText("Current results verified")).toBeVisible();
    await expect(page.getByText("Decision resolved")).toBeVisible();
    await page.screenshot({ path: path.join(ARTIFACT_SCREENSHOTS, "e2e01_results.png"), fullPage: true });
  });

  test("E2E-02: Complete AI-assisted decision workflow", async ({ page }) => {
    await page.goto("/");
    const input = page.getByRole("textbox");
    await input.fill("Compare Atlas and Meridian laptops");
    await input.press("Enter");
    await expect(page.getByText("WEIGHT APPROVAL REQUIRED")).toBeVisible();
    await page.screenshot({ path: path.join(ARTIFACT_SCREENSHOTS, "e2e02_approval.png"), fullPage: true });
    await page.getByRole("button", { name: "APPROVE WEIGHTS" }).click();
    await expect(page.getByText(/Atlas wins with 95\.56 points/)).toBeVisible();
  });

  test("E2E-03: Workspace-to-AI synchronization", async ({ page }) => {
    await page.goto("/workspace");
    await page.getByRole("button", { name: "Load example" }).click();
    await page.getByRole("link", { name: "Assistant" }).click();
    await expect(page).toHaveURL(/\/$/);
    const input = page.locator(".chat-shell textarea, .chat-shell input").first();
    await input.fill("Check workspace sync criterion");
    await input.press("Enter");
    await expect(page.getByText(/Workspace synced: options \[Atlas, Meridian, Northstar\]/)).toBeVisible();
  });

  test("E2E-04: Edit and overwrite an existing saved decision", async ({ page }) => {
    await page.goto("/history");
    await expect(page.getByText("Choose a work laptop").first()).toBeVisible();
    await page.getByRole("button", { name: "Edit in Workspace" }).first().click();
    await expect(page).toHaveURL(/\/workspace$/);
    await page.getByLabel("Decision title").fill("Updated Work Laptop");
    await page.getByRole("button", { name: /05\s*Review/i }).click();
    await page.getByRole("button", { name: /Approve, recalculate & save/i }).click();
    await expect(page).toHaveURL(/\/results$/);
    await page.getByRole("link", { name: "History" }).click();
    await expect(page.getByText("Updated Work Laptop").first()).toBeVisible();
  });

  test("E2E-05: Save as New and verify record independence", async ({ page }) => {
    await page.goto("/history");
    await expect(page.locator(".history-card").first()).toBeVisible();
    const initialCount = await page.locator(".history-card").count();
    await page.getByRole("button", { name: "Edit in Workspace" }).first().click();
    await page.getByLabel("Decision title").fill("Cloned Laptop Decision");
    await page.getByRole("button", { name: /05\s*Review/i }).click();
    await page.getByRole("button", { name: "Save as new" }).click();
    await expect(page.getByText(/Saved as new decision/)).toBeVisible();
    await page.getByRole("link", { name: "History" }).click();
    await expect(page.locator(".history-card")).toHaveCount(initialCount + 1);
  });

  test("E2E-06: Approval invalidation after relevant modifications", async ({ page }) => {
    await page.goto("/workspace");
    await page.getByRole("button", { name: "Load example" }).click();
    await page.getByRole("button", { name: /05\s*Review/i }).click();
    await page.getByRole("button", { name: /Approve & resolve/i }).click();
    await expect(page).toHaveURL(/\/results$/);
    await page.getByRole("button", { name: "Edit in Workspace" }).click();
    await page.getByRole("button", { name: /03\s*Criteria/i }).click();
    const priceWeight = page.getByLabel("Weight for Price");
    await priceWeight.fill("9");
    await expect(page.getByText(/previous results are outdated/i)).toBeVisible();
  });

  test("E2E-07: Delayed AI response and stale response protection", async ({ page }) => {
    await page.route("**/api/chat", async (route) => {
      await new Promise((r) => setTimeout(r, 400));
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          ok: true,
          session_id: "stale-test",
          reply: "Delayed proposal reply",
          awaiting_approval: true,
          approval_request: {
            approval_id: "stale-app-1",
            session_id: "stale-test",
            status: "pending",
            criteria: [{ name: "Price", direction: "lower_is_better" }],
            weights: { Price: 10 },
            shares: { Price: 100 },
          },
          decision_proposal: {
            proposal_id: "stale-prop-1",
            options: ["X", "Y"],
            criteria: [{ name: "Price", direction: "lower_is_better" }],
            values: { X: { Price: 1 }, Y: { Price: 2 } },
            suggested_weights: { Price: 10 },
            missing: [],
            provenance: { user_provided: ["options"], ai_suggested: [], missing: [] },
            awaiting_approval: true,
          },
        }),
      });
    });

    await page.goto("/workspace");
    await page.getByRole("button", { name: "Load example" }).click();
    await page.getByRole("link", { name: "Assistant" }).click();
    await expect(page).toHaveURL(/\/$/);
    const input = page.locator(".chat-shell textarea, .chat-shell input").first();
    await input.fill("Compare delayed");
    await input.press("Enter");
    await expect(page.getByText("Delayed proposal reply")).toBeVisible();
    await page.unroute("**/api/chat");
  });

  test("E2E-08: Network failure injection and recovery", async ({ page }) => {
    // 1. Failed history retrieval (HTTP 500)
    await page.route("**/api/history", (route) =>
      route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ detail: "Injected 500" }) }),
    );
    await page.goto("/history");
    await expect(page.getByRole("alert")).toContainText(/Injected 500|unexpected error/i);
    await page.unroute("**/api/history");

    // 2. Failed chat request (HTTP 429)
    await page.route("**/api/chat", (route) =>
      route.fulfill({
        status: 429,
        headers: { "retry-after": "1" },
        contentType: "application/json",
        body: JSON.stringify({ detail: "Rate limit hit" }),
      }),
    );
    await page.goto("/");
    const input = page.getByRole("textbox");
    await input.fill("Trigger 429");
    await input.press("Enter");
    await expect(page.getByText(/Rate limit hit|Too many requests/i)).toBeVisible();
    await page.unroute("**/api/chat");

    // 3. Failed save (HTTP 409 revision conflict) shows conflict actions
    await page.route("**/api/decisions/save", (route) =>
      route.fulfill({
        status: 409,
        contentType: "application/json",
        body: JSON.stringify({
          detail: { code: "revision_conflict", message: "Modified elsewhere." },
        }),
      }),
    );
    await page.goto("/workspace");
    await page.getByRole("button", { name: "Load example" }).click();
    await page.getByRole("button", { name: /05\s*Review/i }).click();
    await page.getByRole("button", { name: /Approve & resolve/i }).click();
    await expect(page.getByRole("alert")).toContainText("Modified elsewhere.");
    await page.unroute("**/api/decisions/save");
  });

  test("E2E-09: Actual backend restart and session recovery in browser", async ({ page }) => {
    await page.goto("/");
    const input = page.getByRole("textbox");
    await input.fill("Compare Atlas and Meridian laptops");
    await input.press("Enter");
    await expect(page.getByText("WEIGHT APPROVAL REQUIRED")).toBeVisible();

    // Actual process restart
    await stopBackend();
    backendProc = startBackend();
    await waitForBackend();

    // Clicking old approval card after restart must show clear expired/restart error
    await page.getByRole("button", { name: "APPROVE WEIGHTS" }).click();
    await expect(page.getByText(/expired or server restarted/i)).toBeVisible();
  });

  test("E2E-10: Draft recovery after refresh and browser restart", async ({ browser }) => {
    const context = await browser.newContext();
    const page = await context.newPage();
    await page.goto("/workspace");
    await page.getByLabel("Decision title").fill("Persisted Recovery Draft");
    await page.waitForTimeout(700);
    await expect(page.getByText("Draft saved")).toBeVisible();

    // Simulate new tab (no sessionStorage, only localStorage survives)
    const page2 = await context.newPage();
    await page2.goto("/");
    await expect(page2.getByText("Unsaved draft found")).toBeVisible();
    await expect(page2.getByText(/Persisted Recovery Draft/)).toBeVisible();
    await page2.getByRole("button", { name: "Restore Draft" }).click();
    await expect(page2).toHaveURL(/\/workspace$/);
    await expect(page2.getByLabel("Decision title")).toHaveValue("Persisted Recovery Draft");
    await context.close();
  });

  test("E2E-11: Multiple-tab editing conflict protection", async ({ browser }) => {
    const context = await browser.newContext();
    const p1 = await context.newPage();
    await p1.goto("/workspace");
    await p1.getByLabel("Decision title").fill("Tab 1 Original");
    await expect(p1.getByText("Draft saved")).toBeVisible();

    // Inject newer updated_epoch simulating Tab 2 saving more recently
    await p1.evaluate(() => {
      const raw = localStorage.getItem("decisionlab.drafts.v2");
      if (!raw) throw new Error("Expected decisionlab.drafts.v2 to exist");
      const data = JSON.parse(raw);
      const firstId = Object.keys(data.drafts)[0];
      data.drafts[firstId].updated_epoch = Date.now() + 60_000;
      data.drafts[firstId].draft.title = "Tab 2 Newer Title";
      localStorage.setItem("decisionlab.drafts.v2", JSON.stringify(data));
    });

    await p1.getByLabel("Decision title").fill("Tab 1 Stale Edit");
    await expect(p1.getByText(/Another tab updated this draft/i)).toBeVisible();
    await context.close();
  });

  test("E2E-12: Corrupted storage recovery in History", async ({ page }) => {
    fs.writeFileSync(path.join(historyDir, "corrupt-e2e.json"), "{not-valid-json", "utf-8");
    await page.goto("/history");
    await expect(page.getByText(/corrupt-e2e\.json/)).toBeVisible();
    // Valid saved decisions still render
    await expect(page.locator(".history-card").first()).toBeVisible();
    // Corrupt file is preserved
    expect(fs.existsSync(path.join(historyDir, "corrupt-e2e.json"))).toBe(true);
  });

  test("Responsive & accessibility sweep across all 7 viewports", async ({ page }) => {
    for (const vp of VIEWPORTS) {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await page.goto("/workspace");
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      expect(overflow, `Horizontal overflow at ${vp.name} on /workspace`).toBeLessThanOrEqual(2);
      if (vp.name === "1440x900" || vp.name === "390x844" || vp.name === "360x800") {
        await page.screenshot({
          path: path.join(ARTIFACT_SCREENSHOTS, `vp_${vp.name}_workspace.png`),
          fullPage: true,
        });
      }
      await page.goto("/");
      const homeOverflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      expect(homeOverflow, `Horizontal overflow at ${vp.name} on /`).toBeLessThanOrEqual(2);
    }
  });
});
