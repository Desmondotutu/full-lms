/**
 * Smoke test for the running dev stack (Django + Vite).
 *
 * Logs in exactly once (the login endpoint is throttled at 15/minute) and
 * walks the admin's main pages, asserting each renders without tripping the
 * error boundary or returning 5xx.
 */
import { expect, test, type Page } from './fixtures';

const BASE = 'http://test.localhost:3000';
const ADMIN = { email: 'admin@aviato.test', password: 'admin123' };
const SUPERADMIN = { email: 'superadmin@aviatolms.com', password: 'admin123' };
const CRASH = 'Something went wrong';
const MAIN = '#main-content';

async function login(page: Page) {
  await page.goto(`${BASE}/login`);
  await page.waitForSelector('input[type="email"]', { timeout: 20_000 });
  await page.fill('input[type="email"]', ADMIN.email);
  await page.fill('input[type="password"]', ADMIN.password);
  await page.click('button[type="submit"]');
  await page.waitForURL((u) => !u.pathname.includes('/login'), { timeout: 20_000 });
}

test('admin can sign in and reach the dashboard', async ({ page }) => {
  const serverErrors: string[] = [];
  page.on('response', (r) => {
    if (r.url().includes('/api/') && r.status() >= 500) {
      serverErrors.push(`${r.status()} ${r.url()}`);
    }
  });

  await login(page);
  await expect(page).toHaveURL(/\/$/);
  await expect(page.locator(`${MAIN} h1`).first()).toBeVisible();
  await expect(page.getByText(CRASH)).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Sign Out' }).first()).toBeVisible();
  expect(serverErrors, `dashboard answered 5xx: ${serverErrors.join(' | ')}`).toHaveLength(0);
});

test('admin can open key pages without errors', async ({ page }) => {
  const serverErrors: string[] = [];
  page.on('response', (r) => {
    if (r.url().includes('/api/') && r.status() >= 500) {
      serverErrors.push(`${r.status()} ${r.url()}`);
    }
  });

  await login(page);

  const routes = [
    '/courses',
    '/catalog',
    '/admin',
    '/messages',
    '/flashcards',
  ];

  for (const route of routes) {
    await page.goto(`${BASE}${route}`, { waitUntil: 'networkidle' });
    await page.waitForTimeout(1200);
    // The shell must not have replaced the page with the error boundary.
    await expect(page.getByText(CRASH), `error boundary on ${route}`).toHaveCount(0);
    // A page is only "loaded" if it rendered something inside main content.
    const mainText = await page.locator(MAIN).innerText().catch(() => '');
    expect(mainText.trim().length, `${route} rendered an empty page`).toBeGreaterThan(0);
  }

  expect(serverErrors, `pages answered 5xx: ${serverErrors.join(' | ')}`).toHaveLength(0);
});

test('platform admin can open the super-admin console', async ({ page }) => {
  const serverErrors: string[] = [];
  page.on('response', (r) => {
    if (r.url().includes('/api/') && r.status() >= 500) {
      serverErrors.push(`${r.status()} ${r.url()}`);
    }
  });

  await page.goto(`${BASE}/login`);
  await page.fill('input[type="email"]', SUPERADMIN.email);
  await page.fill('input[type="password"]', SUPERADMIN.password);
  await page.click('button[type="submit"]');
  await page.waitForURL((u) => !u.pathname.includes('/login'), { timeout: 20_000 });

  await page.goto(`${BASE}/super-admin`, { waitUntil: 'networkidle' });
  await page.waitForTimeout(1200);
  await expect(page.locator(`${MAIN} h1`).first()).toContainText('Platform Administration');
  await expect(page.getByText(CRASH)).toHaveCount(0);
  expect(serverErrors, `super-admin answered 5xx: ${serverErrors.join(' | ')}`).toHaveLength(0);
});
