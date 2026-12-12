import { defineConfig } from "@playwright/test";

// The default port is often occupied by an unrelated project on developer machines, so the
// base port is overridable via PLAYWRIGHT_PORT.
const port = Number(process.env.PLAYWRIGHT_PORT ?? 5173);
const baseURL = `http://127.0.0.1:${port}`;

// Reusing a developer's already-running dev server can silently serve stale code
// and produce failures that do not reproduce. Reuse is therefore opt-in.
const reuseExistingServer = process.env.PLAYWRIGHT_REUSE_SERVER === "1";

export default defineConfig({
  testDir: ".",
  testMatch: /.*\.spec\.ts/,
  fullyParallel: false,
  timeout: 30_000,
  expect: { timeout: 8_000 },
  outputDir: "../../.local/evidence/playwright/artifacts",
  reporter: [
    ["list"],
    ["json", { outputFile: "../../.local/evidence/playwright/results.json" }],
  ],
  use: {
    baseURL,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    video: "off",
  },
  webServer: {
    command:
      `npm run dev --workspace @study-agent/web -- --host 127.0.0.1 --port ${port}`,
    cwd: "../..",
    url: baseURL,
    reuseExistingServer,
    timeout: 60_000,
  },
  projects: [
    {
      name: "chromium-desktop",
      use: { browserName: "chromium", viewport: { width: 1440, height: 900 } },
    },
    {
      name: "chromium-mobile",
      use: {
        browserName: "chromium",
        viewport: { width: 390, height: 844 },
        hasTouch: true,
      },
    },
    {
      name: "webkit-desktop",
      use: { browserName: "webkit", viewport: { width: 1280, height: 800 } },
    },
    {
      name: "webkit-mobile",
      use: {
        browserName: "webkit",
        viewport: { width: 390, height: 844 },
        hasTouch: true,
      },
    },
  ],
});
