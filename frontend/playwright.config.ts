import { defineConfig } from '@playwright/test';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

// Fail before the webServer probe or timeout, with the busy port named.
// Playwright reloads this config in every test worker, and by then the servers
// own the ports, so only the main process checks. `--list` also skips it, so a
// listing works while the dev stack runs.
const inWorker = process.env.TEST_WORKER_INDEX !== undefined;
if (!inWorker && !process.argv.includes('--list')) {
  const checker = fileURLToPath(new URL('scripts/check-ports.mjs', import.meta.url));
  const check = spawnSync(process.execPath, [checker], { stdio: 'inherit' });
  if (check.status !== 0) process.exit(1);
}

// The E2E stack is a production build served by `vite preview` plus a
// multi-worker ASGI backend. The dev server's per-module transform and a
// single process were the reasons higher worker counts were unreliable.
// Build first: `npm run build:e2e`.
//
// Worker count: 4 by default. A smaller machine (or a CI runner with fewer
// cores) sets E2E_WORKERS to lower it, for example `E2E_WORKERS=2`. The
// backend gets the same count, so both sides scale together.
const parsedWorkers = Number.parseInt(process.env.E2E_WORKERS ?? '', 10);
const workers = Number.isFinite(parsedWorkers) && parsedWorkers > 0 ? parsedWorkers : 4;

export default defineConfig({
  testDir: './tests',
  timeout: 45_000,
  retries: 1,
  workers,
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
      command: `python -m uvicorn flexicash.asgi:application --host 127.0.0.1 --port 8000 --workers ${workers}`,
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
