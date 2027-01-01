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
  "C:\\Users\\saran\\.gemini\\antigravity\\brain\\e6e0d342-d489-42d6-9f88-7a4db49b6290\\scratch\\phase3a_screenshots";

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

test.describe.serial("Phase 3A — Decision Templates E2E", () => {
  test.beforeAll(async () => {
    fs.mkdirSync(SCREENSHOTS, { recursive: true });
    tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "decisionlab_3a_"));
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

  test("3A-S01 & S09: five templates picker, previews, and 5-viewport sweep", async ({ page }) => {
    await page.goto("/workspace");
    await page.getByRole("button", { name: "Use Template" }).click();
    await expect(page.locator(".template-card")).toHaveCount(5);
    await page.locator(".template-card").first().getByRole("button", { name: "Preview" }).click();
    await expect(page.getByText(/Battery Life \(↑\)/)).toBeVisible();
    await page.screenshot({ path: path.join(SCREENSHOTS, "templates_1440x900.png"), fullPage: true });

    for (const vp of VIEWPORTS) {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      expect(overflow, `Overflow at ${vp.name}`).toBeLessThanOrEqual(2);
      if (vp.name === "390x844" || vp.name === "360x800") {
        await page.screenshot({ path: path.join(SCREENSHOTS, `templates_${vp.name}.png`), fullPage: true });
      }
    }
  });

  test("3A-S02 & S08: complete Laptop template decision, save, reopen, and What-If Playground", async ({ page }) => {
    await page.goto("/workspace");
    await page.getByRole("button", { name: "Use Template" }).click();
    await page.locator(".template-card").first().getByRole("button", { name: "Use Template" }).click();
    await expect(page.getByLabel("Decision title")).toHaveValue("Choose the best laptop");

    // Add 3 alternatives
    await page.getByRole("button", { name: /02\s*Alternatives/i }).click();
    await page.getByRole("textbox", { name: "Alternative 1", exact: true }).fill("Atlas");
    await page.getByRole("textbox", { name: "Alternative 2", exact: true }).fill("Meridian");
    await page.getByRole("button", { name: /Add alternative/i }).click();
    await page.getByRole("textbox", { name: "Alternative 3", exact: true }).fill("Northstar");

    // Enter values for all 5 criteria
    await page.getByRole("button", { name: /04\s*Values/i }).click();
    const vals: Record<string, Record<string, string>> = {
      Atlas: { Price: "1200", Performance: "8", "Battery Life": "10", Portability: "8", "Display Quality": "9" },
      Meridian: { Price: "1500", Performance: "9", "Battery Life": "9", Portability: "7", "Display Quality": "9" },
      Northstar: { Price: "950", Performance: "7", "Battery Life": "14", Portability: "9", "Display Quality": "8" },
    };
    for (const [opt, row] of Object.entries(vals)) {
      for (const [crit, v] of Object.entries(row)) {
        await page.getByLabel(`${opt} ${crit}`).fill(v);
      }
    }

    // Approve and score
    await page.getByRole("button", { name: /05\s*Review/i }).click();
    await page.getByRole("button", { name: /Approve & resolve/i }).click();
    await expect(page).toHaveURL(/\/results$/);
    await expect(page.getByText("Current results verified")).toBeVisible();

    // What-If Playground compatibility
    await page.getByRole("button", { name: "WHAT-IF PLAYGROUND" }).click();
    await expect(page.getByText("SIMULATION MODE")).toBeVisible();
    await page.getByLabel("Performance weight input").fill("10");
    await page.getByRole("button", { name: /RESET TO ORIGINAL/i }).click();
    await expect(page.getByLabel("Price weight input")).toHaveValue("3");

    // Reopen from History
    await page.getByRole("link", { name: "History" }).click();
    await expect(page.getByText("Choose the best laptop").first()).toBeVisible();
  });

  test("3A-S04 & S07: draft protection confirmation and Assistant sync", async ({ page }) => {
    await page.goto("/workspace");
    await page.getByLabel("Decision title").fill("My Manual Draft");
    await page.getByRole("button", { name: "Use Template" }).click();

    // Cancel confirm -> manual draft intact
    page.once("dialog", (d) => d.dismiss());
    await page.locator(".template-card").nth(1).getByRole("button", { name: "Use Template" }).click();
    await expect(page.getByLabel("Decision title")).toHaveValue("My Manual Draft");

    // Accept confirm -> College Selection applied and synced to Assistant
    page.once("dialog", (d) => d.accept());
    await page.locator(".template-card").nth(1).getByRole("button", { name: "Use Template" }).click();
    await expect(page.getByLabel("Decision title")).toHaveValue("Choose the best college");

    await page.getByRole("link", { name: "Assistant" }).click();
    await expect(page).toHaveURL(/\/$/);
    const input = page.locator(".chat-shell textarea, .chat-shell input").first();
    await input.fill("Check workspace sync criterion");
    await input.press("Enter");
    await expect(page.getByText(/Academic Quality/)).toBeVisible();
  });
});
