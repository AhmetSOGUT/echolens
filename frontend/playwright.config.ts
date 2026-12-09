import { defineConfig, devices } from "@playwright/test";

// The end-to-end test runs the real backend with fake providers (see backend/tests/e2e_server.py)
// against the real services: start them first with `docker compose up -d postgres qdrant redis`.
const API_PORT = 8100;
const WEB_PORT = 3100;
const UV = process.env.UV ?? "uv";

export default defineConfig({
  testDir: "e2e",
  timeout: 60_000,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  // The tests share one backend and one dev server; more at once starve them (a form can take
  // over 5 s to answer while Next compiles), and three finish fastest.
  workers: 3,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: `http://localhost:${WEB_PORT}`,
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      command: `${UV} run uvicorn tests.e2e_server:create_e2e_app --factory --port ${API_PORT}`,
      cwd: "../backend",
      url: `http://localhost:${API_PORT}/health`,
      env: { ECHOLENS_E2E_WEB_ORIGIN: `http://localhost:${WEB_PORT}` },
      timeout: 120_000,
    },
    {
      command: `npm run dev -- --port ${WEB_PORT}`,
      url: `http://localhost:${WEB_PORT}`,
      env: { NEXT_PUBLIC_API_URL: `http://localhost:${API_PORT}` },
      timeout: 180_000,
    },
  ],
});
