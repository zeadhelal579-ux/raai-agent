// Runs browser checks against a disposable local dashboard and document workspace.
import { defineConfig } from "@playwright/test";
import { randomBytes } from "node:crypto";
import { existsSync, mkdirSync } from "node:fs";
import { resolve } from "node:path";

const project = resolve(process.cwd(), "..");
const temporary = resolve(project, ".scratch", "temp");
mkdirSync(temporary, { recursive: true });
const secret = process.env.RAAI_E2E_SECRET ?? randomBytes(24).toString("hex");
process.env.RAAI_E2E_SECRET = secret;
process.env.TEMP = temporary;
process.env.TMP = temporary;
const edge = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";

const browser = process.env.RAAI_BROWSER || (existsSync(edge) ? edge : undefined);

export default defineConfig({
  testDir: "./e2e",
  workers: 1,
  timeout: 45000,
  projects: [
    { name: "desktop", grep: /import, approve/ },
    { name: "mobile", grep: /Arabic navigation/ },
  ],
  use: {
    baseURL: "http://127.0.0.1:8769",
    trace: "retain-on-failure",
    launchOptions: browser ? { executablePath: browser } : {},
  },
  webServer: {
    command: process.platform === "win32"
      ? "powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File scripts/browser-test-server.ps1"
      : "bash scripts/browser-test-server.sh",
    cwd: project,
    url: "http://127.0.0.1:8769/health",
    env: { RAAI_E2E_SECRET: secret, PYTHONNOUSERSITE: "1", TEMP: temporary, TMP: temporary },
    timeout: 30000,
  },
});
