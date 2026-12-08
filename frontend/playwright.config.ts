import { defineConfig } from "@playwright/test";
import { mkdtempSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
import { resolve, join } from "node:path";
const root = resolve("..");
const venv = join(
  root,
  ".venv",
  process.platform === "win32" ? "Scripts/python.exe" : "bin/python",
);
const python = process.env.PYTHON || (existsSync(venv) ? venv : "python");
export default defineConfig({
  testDir: "./tests",
  timeout: 90000,
  expect: { timeout: 25000 },
  use: {
    baseURL: "http://127.0.0.1:4173",
    channel: process.env.PLAYWRIGHT_CHANNEL || undefined,
  },
  webServer: [
    {
      command: '"' + python + '" -m pge_agent.web --port 4173',
      cwd: root,
      url: "http://127.0.0.1:4173",
      reuseExistingServer: false,
      env: {
        PGE_AGENT_DATA_DIR: mkdtempSync(join(tmpdir(), "t-line-web-test-")),
        PGE_PLANNER_MODEL: "",
      },
    },
    {
      command: '"' + python + '" frontend/tests/provider_server.py',
      cwd: root,
      url: "http://127.0.0.1:4174",
      reuseExistingServer: false,
      env: { PGE_PLANNER_MODEL: "" },
    },
  ],
});
