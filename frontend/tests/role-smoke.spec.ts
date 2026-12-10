/**
 * Role smoke tests for the running dev stack.
 *
 * Logs in once per role and checks the dashboard plus one course page.
 * The test fails on:
 *   - any 403 response from /api/ after login
 *   - any console error or warning
 *   - an error boundary or empty main content
 */
import { expect, test, type Page } from '@playwright/test';

const BASE = 'http://test.localhost:3000';
const CRASH = 'Something went wrong';
const MAIN = '#main-content';

type Role = { email: string; password: string; coursePath: string };

const ROLES: Record<string, Role> = {
  admin: { email: 'admin@aviato.test', password: 'admin123', coursePath: '/courses/4' },
  instructor: { email: 'instructor@aviato.test', password: 'instructor123', coursePath: '/courses/4' },
  student: { email: 'student1@aviato.test', password: 'student123', coursePath: '/courses/8' },
};

async function login(page: Page, role: Role) {
  await page.goto(`${BASE}/login`);
  await page.fill('input[type="email"]', role.email);
  await page.fill('input[type="password"]', role.password);
  await page.click('button[type="submit"]');
  await page.waitForURL((u) => !u.pathname.includes('/login'), { timeout: 20_000 });
}

function watchPage(page: Page) {
  const forbidden: string[] = [];
  const consoleIssues: string[] = [];
  page.on('response', (r) => {
    if (r.url().includes('/api/') && r.status() === 403) {
      forbidden.push(`${r.status()} ${r.url()}`);
    }
  });
  page.on('console', (msg) => {
    if (msg.type() === 'error' || msg.type() === 'warning') {
      consoleIssues.push(`[${msg.type()}] ${msg.text()}`);
    }
  });
  return { forbidden, consoleIssues };
}

for (const [name, role] of Object.entries(ROLES)) {
  test(`${name} dashboard and course page render without errors`, async ({ page }) => {
    await login(page, role);
    const { forbidden, consoleIssues } = watchPage(page);

    await expect(page).not.toHaveURL(/\/login/);
    await expect(page.locator(`${MAIN} h1`).first()).toBeVisible();
    await expect(page.getByText(CRASH)).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Sign Out' }).first()).toBeVisible();

    await page.goto(`${BASE}${role.coursePath}`, { waitUntil: 'networkidle' });
    await page.waitForTimeout(1200);
    await expect(page.getByText(CRASH)).toHaveCount(0);
    const mainText = await page.locator(MAIN).innerText().catch(() => '');
    expect(mainText.trim().length, `${name} course page empty`).toBeGreaterThan(0);

    expect(forbidden, `${name} 403: ${forbidden.join(' | ')}`).toHaveLength(0);
    expect(consoleIssues, `${name} console issues: ${consoleIssues.join(' | ')}`).toHaveLength(0);
  });
}
