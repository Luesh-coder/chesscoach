import { defineConfig } from "@playwright/test";

// The smoke test runs the real backend (Stockfish, Postgres, Redis) with the fake LLM, and the
// Vite dev server in front of it.
export default defineConfig({
  testDir: "e2e",
  timeout: 120_000,
  use: { baseURL: "http://127.0.0.1:5173", trace: "retain-on-failure" },
  webServer: [
    {
      command: "uv run uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000",
      cwd: "../backend",
      env: { COACH_LLM: "fake" },
      url: "http://127.0.0.1:8000/healthz",
      reuseExistingServer: true,
      timeout: 60_000,
    },
    {
      command: "npm run dev",
      url: "http://127.0.0.1:5173",
      reuseExistingServer: true,
    },
  ],
});
