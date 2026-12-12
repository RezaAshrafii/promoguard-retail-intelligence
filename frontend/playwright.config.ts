import { defineConfig } from "@playwright/test";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { delimiter, resolve } from "node:path";

const apiRuntimeRoot = mkdtempSync(resolve(tmpdir(), "promoguard-browser-api-"));
const repositoryRoot = resolve(process.cwd(), "..");
const pythonExecutable = process.env.PROMOGUARD_PYTHON
  ? `"${process.env.PROMOGUARD_PYTHON}"`
  : "python";
const apiPort = process.env.PROMOGUARD_E2E_API_PORT ?? "8000";
const webPort = process.env.PROMOGUARD_E2E_WEB_PORT ?? "3000";
const apiBase = `http://127.0.0.1:${apiPort}`;
const webBase = `http://127.0.0.1:${webPort}`;

export default defineConfig({
  testDir: "./e2e",
  timeout: 90_000,
  workers: 2,
  fullyParallel: true,
  retries: process.env.CI ? 1 : 0,
  reporter: "list",
  use: { baseURL: webBase, trace: "retain-on-failure" },
  webServer: [
    {
      command: `${pythonExecutable} -m uvicorn apps.api.main:app --host 127.0.0.1 --port ${apiPort}`,
      cwd: repositoryRoot,
      url: `${apiBase}/health`,
      reuseExistingServer: false,
      timeout: 120_000,
      env: {
        PROMOGUARD_RUNTIME_ROOT: apiRuntimeRoot,
        PROMOGUARD_CORS_ORIGIN: webBase,
        PYTHONPATH: [repositoryRoot, resolve(repositoryRoot, "src")].join(delimiter),
      },
    },
    {
      command: `node node_modules/next/dist/bin/next start --hostname 127.0.0.1 --port ${webPort}`,
      url: `${webBase}/`,
      reuseExistingServer: false,
      timeout: 120_000,
      env: { NEXT_PUBLIC_API_BASE: apiBase, PROMOGUARD_E2E_RUNTIME: "1" },
    },
  ],
});
