import { defineConfig } from '@playwright/test';

// The E2E stack is a production build served by `vite preview` plus a
// single-worker ASGI backend. Concurrency is checked by targeted
// integration tests, not by the E2E suite.
// Build first: `npm run build:e2e`.

export default defineConfig({
  testDir: './tests',
  timeout: 45_000,
  retries: 1,
  workers: 1,
  // Clears the dev stack's anonymous request budget so logins do not lock out.
  globalSetup: './tests/global-setup.ts',
  globalTeardown: './tests/global-teardown.ts',
  use: {
    baseURL: 'http://localhost:3000',
    trace: 'on-first-retry',
    screenshot: 'only-on-failure',
    // Environments that cannot download Playwright's Chromium build (e.g. a
    // sandbox with a system Chromium) can point at that binary instead.
    // Unset in CI, where `playwright install chromium` provides the browser.
    ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH
      ? {
          launchOptions: {
            executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH,
          },
        }
      : {}),
  },
  // Both servers must hold the port, so a leftover dev stack fails the run
  // loudly instead of quietly testing the wrong build. `npm run test:e2e`
  // checks the ports first and names the busy one.
  webServer: [
    {
      command: 'npm run preview:e2e',
      url: 'http://localhost:3000',
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      // The suite runs the app the way a developer does (DEBUG=true). The
      // production security settings are exercised by the `django-checks`
      // job, which boots the app with DEBUG=false instead.
      command: 'python -m uvicorn flexicash.asgi:application --host 127.0.0.1 --port 8000',
      cwd: '..',
      env: { DEBUG: 'true' },
      url: 'http://127.0.0.1:8000/healthz/',
      reuseExistingServer: false,
      timeout: 120_000,
    },
  ],
  projects: [
    { name: 'chromium', use: { browserName: 'chromium' } },
  ],
});