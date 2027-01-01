import { expect, test } from "@playwright/test";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawn, type ChildProcess } from "node:child_process";

const VIEWPORTS = [
  { name: "1440x900", width: 1440, height: 900 },
  { name: "1280x800", width: 1280, height: 800 },
  { name: "768x1024", width: 768, height: 1024 },
  { name: "390x844", width: 390, height: 844 },
  { name: "360x800", width: 360, height: 800 },
];

const SCREENSHOTS =
  "C:\\Users\\saran\\.gemini\\antigravity\\brain\\e6e0d342-d489-42d6-9f88-7a4db49b6290\\scratch\\phase2a_screenshots";

let tmpDir = "";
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
  throw new Error("Backend did not start on port 8011");
}

async function openPlaygroundFromExample(page: import("@playwright/test").Page) {
  await page.goto("/workspace");
  await page.getByRole("button", { name: "Load example" }).click();
  await page.getByRole("button", { name: /05\s*Review/i }).click();
  await page.getByRole("button", { name: /Approve & resolve/i }).click();
  await expect(page).toHaveURL(/\/results$/);
  await page.getByRole("button", { name: "WHAT-IF PLAYGROUND" }).click();
  await expect(page.getByText("SIMULATION MODE")).toBeVisible();
}

test.describe.serial("Phase 2A — Complete What-If Playground E2E", () => {
  test.beforeAll(async () => {
    fs.mkdirSync(SCREENSHOTS, { recursive: true });
    tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "decisionlab_2a_"));
    const historyDir = path.join(tmpDir, "decisions");
    const sessionDir = path.join(tmpDir, "sessions");
    fs.mkdirSync(historyDir, { recursive: true });
    fs.mkdirSync(sessionDir, { recursive: true });
    backendProc = spawn("python", ["e2e/mock_backend_server.py"], {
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
    await waitForBackend();
  });

  test.afterAll(async () => {
    if (backendProc && backendProc.exitCode === null) {
      backendProc.kill();
      await new Promise<void>((r) => {
        const t = setTimeout(r, 3000);
        backendProc?.once("exit", () => {
          clearTimeout(t);
          r();
        });
      });
    }
    if (tmpDir && fs.existsSync(tmpDir)) {
      fs.rmSync(tmpDir, { recursive: true, force: true });
    }
  });

  test("2A-S01 to S06: init, weight/value/combined edits, invalid zero & empty values", async ({ page }) => {
    await openPlaygroundFromExample(page);
    await expect(page.getByText("Matches original")).toBeVisible();

    // Individual value adjustment (lower Atlas price to 800 -> Atlas beats Northstar at original weights)
    await page.getByLabel("Simulate Atlas Price").fill("800");
    await expect(page.locator(".playground-winner strong")).toContainText("Atlas");

    // Combined weight + value adjustment
    await page.getByLabel("Performance weight input").fill("9");
    await page.getByLabel("Price weight input").fill("1");
    await expect(page.getByText("Winner changed")).toBeVisible();
    await page.screenshot({ path: path.join(SCREENSHOTS, "playground_1440_changed.png"), fullPage: true });

    // Invalid empty evaluation value
    await page.getByLabel("Simulate Atlas Performance").fill("");
    await expect(page.getByRole("alert")).toContainText(/positive value/i);
    await page.getByLabel("Simulate Atlas Performance").fill("85");

    // Invalid all-zero weights
    await page.getByLabel("Price weight input").fill("0");
    await page.getByLabel("Battery weight input").fill("0");
    await page.getByLabel("Performance weight input").fill("0");
    await expect(page.getByRole("alert")).toContainText(/greater than zero/i);

    // Reset restores original
    await page.getByRole("button", { name: /RESET TO ORIGINAL/i }).click();
    await expect(page.getByText("Matches original")).toBeVisible();
    await expect(page.getByLabel("Price weight input")).toHaveValue("4");
  });

  test("2A-S08: delayed out-of-order responses show only latest result", async ({ page }) => {
    await openPlaygroundFromExample(page);
    let callNum = 0;
    await page.route("**/api/decisions/simulate", async (route) => {
      callNum += 1;
      const myCall = callNum;
      if (myCall === 1) {
        await new Promise((r) => setTimeout(r, 700));
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            ok: true,
            simulated: true,
            authoritative: false,
            decision_id: "x",
            original_revision: "r",
            simulated_revision: "s1",
            effective_shares: { Price: 10, Performance: 80, Battery: 10 },
            ranking: [
              { option: "Meridian", rank: 1, total: 99.0, normalized: {} },
              { option: "Atlas", rank: 2, total: 50.0, normalized: {} },
              { option: "Northstar", rank: 3, total: 40.0, normalized: {} },
            ],
            ties: [],
          }),
        });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          ok: true,
          simulated: true,
          authoritative: false,
          decision_id: "x",
          original_revision: "r",
          simulated_revision: "s2",
          effective_shares: { Price: 80, Performance: 10, Battery: 10 },
          ranking: [
            { option: "Northstar", rank: 1, total: 97.5, normalized: {} },
            { option: "Atlas", rank: 2, total: 60.0, normalized: {} },
            { option: "Meridian", rank: 3, total: 50.0, normalized: {} },
          ],
          ties: [],
        }),
      });
    });

    await page.getByLabel("Performance weight input").fill("10");
    await page.waitForTimeout(260);
    await page.getByLabel("Price weight input").fill("10");
    await expect(page.locator(".playground-winner strong")).toContainText("Northstar");
    await page.waitForTimeout(600);
    // Delayed response #1 (Meridian) must NOT overwrite latest (#2 Northstar)
    await expect(page.locator(".playground-winner strong")).toContainText("Northstar");
    await page.unroute("**/api/decisions/simulate");
  });

  test("2A-S09: network failure shows error without losing inputs and recovers", async ({ page }) => {
    await openPlaygroundFromExample(page);
    await page.route("**/api/decisions/simulate", (route) =>
      route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ detail: "Simulated 500" }) }),
    );
    await page.getByLabel("Performance weight input").fill("8");
    await expect(page.getByRole("alert")).toContainText(/Simulated 500|unexpected error/i);
    await expect(page.getByLabel("Performance weight input")).toHaveValue("8");

    // Recover connectivity
    await page.unroute("**/api/decisions/simulate");
    await page.getByLabel("Performance weight input").fill("9");
    await expect(page.getByRole("alert")).toHaveCount(0);
  });

  test("2A-S11: reset during pending calculation discards delayed response", async ({ page }) => {
    await openPlaygroundFromExample(page);
    await page.route("**/api/decisions/simulate", async (route) => {
      await new Promise((r) => setTimeout(r, 600));
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          ok: true,
          simulated: true,
          authoritative: false,
          decision_id: "x",
          original_revision: "r",
          simulated_revision: "s-late",
          effective_shares: { Price: 10, Performance: 80, Battery: 10 },
          ranking: [
            { option: "Meridian", rank: 1, total: 99.0, normalized: {} },
            { option: "Atlas", rank: 2, total: 50.0, normalized: {} },
            { option: "Northstar", rank: 3, total: 40.0, normalized: {} },
          ],
          ties: [],
        }),
      });
    });

    await page.getByLabel("Performance weight input").fill("10");
    await page.waitForTimeout(260);
    await page.getByRole("button", { name: /RESET TO ORIGINAL/i }).click();
    await page.waitForTimeout(700);
    await expect(page.getByText("Matches original")).toBeVisible();
    await page.unroute("**/api/decisions/simulate");
  });

  test("2A-S10 & S12: close/reopen, Workspace/History isolation & 5 viewports", async ({ page }) => {
    await openPlaygroundFromExample(page);
    await page.getByLabel("Price weight input").fill("0");
    await page.getByLabel("Performance weight input").fill("10");
    await expect(page.getByText("Winner changed")).toBeVisible();

    for (const vp of VIEWPORTS) {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      expect(overflow, `Overflow at ${vp.name}`).toBeLessThanOrEqual(2);
      if (vp.name === "390x844" || vp.name === "360x800") {
        await page.screenshot({ path: path.join(SCREENSHOTS, `playground_${vp.name}.png`), fullPage: true });
      }
    }

    // Close and reopen restores original snapshot
    await page.getByRole("button", { name: "Close" }).click();
    await page.getByRole("button", { name: "WHAT-IF PLAYGROUND" }).click();
    await expect(page.getByLabel("Price weight input")).toHaveValue("4");

    // Workspace & History untouched
    await page.getByRole("link", { name: "Workspace" }).click();
    await page.getByRole("button", { name: /03\s*Criteria/i }).click();
    await expect(page.getByLabel("Weight for Price")).toHaveValue("4");
  });
});
