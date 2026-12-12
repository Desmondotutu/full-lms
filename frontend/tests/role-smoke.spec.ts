/**
 * Role smoke tests for the running dev stack.
 *
 * Logs in once per role and checks the dashboard plus one course page.
 * The test fails on:
 *   - any 403 response from /api/ after login
 *   - any console error or warning
 *   - an error boundary or empty main content
 *
 * An institution admin is not a course member without a teaching assignment,
 * so the admin's course page must show the no-access panel instead.
 */
import { expect, test, type Page } from './fixtures';
import { BASE, ROLES, login, resolveCoursePath } from './support';

const CRASH = 'Something went wrong';
const MAIN = '#main-content';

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
    const coursePath = await resolveCoursePath(page, role, BASE);
    const { forbidden, consoleIssues } = watchPage(page);

    await expect(page).not.toHaveURL(/\/login/);
    await expect(page.locator(`${MAIN} h1`).first()).toBeVisible();
    await expect(page.getByText(CRASH)).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Sign Out' }).first()).toBeVisible();

    await page.goto(`${BASE}${coursePath}`, { waitUntil: 'networkidle' });
    await page.waitForTimeout(1200);
    await expect(page.getByText(CRASH)).toHaveCount(0);
    const mainText = await page.locator(MAIN).innerText().catch(() => '');
    expect(mainText.trim().length, `${name} course page empty`).toBeGreaterThan(0);

    const noAccess = page.getByText(/don’t have access to this course/);
    await expect(noAccess).toHaveCount(role.noAccess ? 1 : 0);

    expect(forbidden, `${name} 403: ${forbidden.join(' | ')}`).toHaveLength(0);
    expect(consoleIssues, `${name} console issues: ${consoleIssues.join(' | ')}`).toHaveLength(0);
  });
}
