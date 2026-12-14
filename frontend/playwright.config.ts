import { defineConfig } from '@playwright/test';

// The E2E stack is a production build served by `vite preview` plus a
// multi-worker ASGI backend. The dev server's per-module transform and a
// single process were the reasons higher worker counts were unreliable.
// Build first: `npm run build:e2e`.
export default defineConfig({
  testDir: './tests',
  timeout: 45_000,
  retries: 1,
  workers: 4,
  // Clears the dev stack's anonymous request budget so logins do not lock out.
  globalSetup: './tests/global-setup.ts',
  globalTeardown: './tests/global-teardown.ts',
  use: {
    baseURL: 'http://localhost:3000',
    trace: 'on-first-retry',
    screenshot: 'only-on-failure',
  },
  // Both servers must already hold the port, so a leftover dev stack fails the
  // run loudly instead of quietly testing the wrong build.
  webServer: [
    {
      command: 'npm run preview:e2e',
      url: 'http://localhost:3000',
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: 'python -m uvicorn flexicash.asgi:application --host 127.0.0.1 --port 8000 --workers 4',
      cwd: '..',
      url: 'http://127.0.0.1:8000/api/plugins/',
      reuseExistingServer: false,
      timeout: 120_000,
    },
  ],
  projects: [
    { name: 'chromium', use: { browserName: 'chromium' } },
  ],
});
