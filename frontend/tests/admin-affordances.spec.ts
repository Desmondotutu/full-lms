/**
 * The admin tables must not offer an affordance their endpoint drops.
 *
 * DRF ignores `?search=` unless the view declares SearchFilter *and*
 * `search_fields`, and ignores `?ordering=` unless it declares OrderingFilter —
 * settings.py sets no DEFAULT_FILTER_BACKENDS and DRF's default is an empty
 * list. So `searchable` / `sortable` in AdminConfig are claims about specific
 * views, and a table that offers an affordance the endpoint silently ignores is
 * a lie the user experiences as "typing does nothing".
 *
 * This pins both sides of each claim, through the UI:
 *
 *   - Groups / Permissions (accounts ViewSets declaring neither): no search
 *     box, no sortable headers.
 *   - Courses (SearchFilter + OrderingFilter): search box present, typing
 *     really filters server-side, headers sortable.
 *   - Enrollments (OrderingFilter only): sortable headers, no search box.
 */
import { expect, test, type Page } from '@playwright/test';

const PLATFORM_ADMIN = { email: 'superadmin@aviatolms.com', password: 'admin123' };
const INSTITUTION_ADMIN = {
  email: 'uicheck_admin@aviatolms.com',
  password: 'UiCheck123!',
};

async function login(page: Page, who: { email: string; password: string }) {
  await page.goto('/login');
  await page.fill('input[type="email"]', who.email);
  await page.fill('input[type="password"]', who.password);
  await page.click('button[type="submit"]');
  await page.waitForURL((url) => !url.pathname.includes('/login'), {
    timeout: 20_000,
  });
}

async function dismissTour(page: Page) {
  const skip = page.getByRole('button', { name: 'Skip' });
  try {
    await skip.waitFor({ state: 'visible', timeout: 4000 });
    await skip.click({ force: true, timeout: 3000 });
    await page.waitForTimeout(500);
  } catch {
    // No tour this run.
  }
}

const searchBox = (page: Page) => page.locator('input[placeholder^="Search "]');
const sortableHeaders = (page: Page) => page.locator('th.cursor-pointer');

async function waitForTable(page: Page) {
  await expect(page.locator('table tbody tr').first()).toBeVisible({
    timeout: 20_000,
  });
}

test('platform console: Groups and Permissions offer neither filter nor sort', async ({
  page,
}) => {
  test.setTimeout(120_000);
  const pageErrors: string[] = [];
  page.on('pageerror', (e) => pageErrors.push(String(e)));

  await login(page, PLATFORM_ADMIN);
  await dismissTour(page);
  await page.goto('/super-admin');
  await dismissTour(page);

  await page.getByRole('button', { name: /^Groups\b/ }).first().click();
  await expect(page.locator('h2')).toContainText('Groups', { timeout: 20_000 });
  await waitForTable(page);
  expect(await searchBox(page).count(), 'Groups still shows a search box').toBe(0);
  expect(
    await sortableHeaders(page).count(),
    'Groups still shows sortable headers',
  ).toBe(0);

  await page.getByRole('button', { name: /^Permissions\b/ }).first().click();
  await expect(page.locator('h2')).toContainText('Permissions', {
    timeout: 20_000,
  });
  await waitForTable(page);
  expect(
    await searchBox(page).count(),
    'Permissions still shows a search box',
  ).toBe(0);
  expect(
    await sortableHeaders(page).count(),
    'Permissions still shows sortable headers',
  ).toBe(0);

  expect(pageErrors, `Uncaught page errors: ${pageErrors.join(' | ')}`).toHaveLength(0);
});

test('institution console: Courses keeps filter+sort, Enrollments keeps sort only', async ({
  page,
}) => {
  test.setTimeout(120_000);
  const pageErrors: string[] = [];
  const searches: string[] = [];
  page.on('pageerror', (e) => pageErrors.push(String(e)));
  page.on('request', (r) => {
    if (r.url().includes('search=')) searches.push(r.url().split('/api/')[1]);
  });

  // ── Courses: search works (SearchFilter + search_fields) ──────────────
  await login(page, INSTITUTION_ADMIN);
  await dismissTour(page);
  await page.goto('/admin/courses');
  await dismissTour(page);
  await expect(page.locator('h2')).toContainText('Courses', { timeout: 20_000 });
  await waitForTable(page);

  const box = searchBox(page);
  await expect(box, 'Courses lost its search box').toBeVisible();
  expect(
    await sortableHeaders(page).count(),
    'Courses lost sortable headers',
  ).toBeGreaterThan(0);

  const allRows = await page.locator('table tbody tr').count();
  await box.fill('uichk');
  await page.waitForTimeout(1200);
  const matching = await page.locator('table tbody tr').count();
  expect(matching, 'the seeded "uichk" course is missing').toBeGreaterThan(0);
  // A search that never narrowed the list would still show every row. The
  // fixture may hold only this one course, which makes the count vacuous —
  // the request log below is the assertion that holds either way.
  if (allRows > 1) {
    expect(matching, 'search did not narrow the list').toBeLessThan(allRows);
  }
  expect(
    searches.some((u) => u.includes('search=uichk')),
    'search never reached the API',
  ).toBe(true);

  // A term that matches nothing proves the filter is applied server-side.
  await box.fill('zzzqnomatch');
  await page.waitForTimeout(1200);
  await expect(page.getByText('No records found.')).toBeVisible();

  // ── Enrollments: OrderingFilter only, so no search box ────────────────
  await page.goto('/admin/enrollments');
  await expect(page.locator('h2')).toContainText('Enrollments', {
    timeout: 20_000,
  });
  await waitForTable(page);
  expect(
    await searchBox(page).count(),
    'Enrollments still shows a search box the endpoint would ignore',
  ).toBe(0);
  expect(
    await sortableHeaders(page).count(),
    'Enrollments lost sortable headers',
  ).toBeGreaterThan(0);

  expect(pageErrors, `Uncaught page errors: ${pageErrors.join(' | ')}`).toHaveLength(0);
});
