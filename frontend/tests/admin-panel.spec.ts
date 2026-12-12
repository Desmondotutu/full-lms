/**
 * The administrator consoles.
 *
 * The consoles were redesigned around a catalog (ADMIN-TAB-UI-SPEC §2): the
 * landing page is a grid of module cards the role may use, and choosing one
 * opens its table or panel. This file used to assert the opposite shape — an
 * `h1` reading "Super Admin", a nav group list, and a Users table sitting on
 * the landing page — and its institution half signed in to `demo.localhost`,
 * a tenant schema the app no longer serves (every one of its tests was red).
 *
 * What replaces it keeps the intent and drops the improvisation:
 *
 *   1. **The sweep.** Every card the console offers is opened, one by one, by
 *      index rather than by a hand-written name — so a tool added tomorrow is
 *      covered without editing this file. Each one must replace the landing
 *      with a heading, must not trip the error boundary, and must not leave a
 *      5xx behind it. That is the §4.1 "no dead ends" contract.
 *   2. **A table really is a table.** Users keeps its search box, and typing
 *      reaches the API (the same `searchable` claim `admin-affordances.spec.ts`
 *      pins for the endpoints that do *not* support it).
 *   3. **Deep links.** `/admin/users` opens Users; `/admin/groups` is not an
 *      entry on the institution console, and says so instead of rendering a
 *      shell with nothing selected.
 *
 * Credentials are the seeded UI-check accounts (see TEST_FINDINGS §6/§9). The
 * login endpoint is throttled (`15/minute`), so this file logs in once per
 * test rather than once per assertion.
 */
import { expect, test, type Page } from '@playwright/test';

const PLATFORM_ADMIN = { email: 'superadmin@aviatolms.com', password: 'admin123' };
const INSTITUTION_ADMIN = {
  email: 'uicheck_admin@aviatolms.com',
  password: 'UiCheck123!',
};

const CRASH = 'Something went wrong'; // ErrorBoundary copy
const LANDING_SEARCH = '#admin-tools-search';
const MAIN = '#main-content';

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

/** Every card the landing page offers, in the order it draws them. */
const cards = (page: Page) => page.locator(`${MAIN} section ul li button`);

/**
 * Open every tool the console offers and let each one prove it is a tool.
 *
 * Index rather than name: the cards are read from the page, so this covers the
 * whole catalog as it stands, and a renamed entry is not a test failure.
 */
async function sweepEveryTool(
  page: Page,
  consolePath: string,
  landingTitle: string,
) {
  const serverErrors: string[] = [];
  page.on('response', (r) => {
    if (r.url().includes('/api/') && r.status() >= 500) {
      serverErrors.push(`${r.status()} ${r.url()}`);
    }
  });

  await page.goto(consolePath);
  await expect(page.locator(`${MAIN} h1`)).toContainText(landingTitle);
  const total = await cards(page).count();
  expect(total, `${consolePath} offers no tools at all`).toBeGreaterThan(0);

  const opened: string[] = [];
  for (let i = 0; i < total; i++) {
    await page.goto(consolePath);
    const card = cards(page).nth(i);
    const label = ((await card.innerText()).split('\n')[0] || '').trim();
    await card.click();

    // The landing (and its search box) gives way to the tool itself…
    await expect(page.locator(LANDING_SEARCH)).toHaveCount(0);
    // …which names itself…
    await expect(
      page.locator(`${MAIN} h2`).first(),
      `no heading after opening card ${i} (“${label}”)`,
    ).toBeVisible();
    // …and neither crashes the shell nor answers with a server fault.
    await page.waitForTimeout(900); // let the tool's first request land
    await expect(page.getByText(CRASH)).toHaveCount(0);
    opened.push(label);
  }

  expect(opened).toHaveLength(total);
  expect(
    serverErrors,
    `tools answered 5xx: ${serverErrors.join(' | ')}`,
  ).toHaveLength(0);
}

test.describe('Super Admin Panel', () => {
  test.beforeEach(async ({ page }) => {
    await login(page, PLATFORM_ADMIN);
    await dismissTour(page);
  });

  test('opens every platform tool without a dead end', async ({ page }) => {
    test.setTimeout(300_000);
    await sweepEveryTool(page, '/super-admin', 'Platform Administration');
  });

  test('Users keeps its search box, and the search reaches the API', async ({
    page,
  }) => {
    const searches: string[] = [];
    page.on('request', (r) => {
      if (r.url().includes('search=')) searches.push(r.url());
    });

    await page.goto('/super-admin');
    await page.getByRole('button', { name: /^Users\b/ }).first().click();
    await expect(page.locator(`${MAIN} h2`).first()).toContainText('Users');
    await expect(page.locator('table tbody tr').first()).toBeVisible({
      timeout: 20_000,
    });

    const box = page.locator('input[placeholder^="Search "]');
    await expect(box, 'Users lost the search box its endpoint supports').toBeVisible();

    const allRows = await page.locator('table tbody tr').count();
    const rows = page.locator('table tbody tr');
    await box.fill('superadmin');
    await page.waitForTimeout(1200);
    const matching = await rows.count();
    expect(matching, 'the seeded super admin is missing').toBeGreaterThan(0);
    // Every rendered row has to match: a filter that keeps unrelated rows is
    // the failure this catches, whatever the seeded row count happens to be.
    for (const text of await rows.allInnerTexts()) {
      expect(text.toLowerCase(), 'a row that the search should have dropped')
        .toContain('superadmin');
    }
    if (allRows > matching) {
      expect(matching, 'search did not narrow the list').toBeLessThan(allRows);
    }
    expect(
      searches.some((u) => u.includes('search=superadmin')),
      'the search never reached the API',
    ).toBe(true);

    // A term that matches nobody proves the filtering is the server's.
    await box.fill('zzzqnomatch');
    await page.waitForTimeout(1200);
    await expect(page.getByText('No records found.')).toBeVisible();
  });

  test('the create dialog opens and cancels without writing', async ({ page }) => {
    const writes: string[] = [];
    page.on('request', (r) => {
      if (
        r.method() !== 'GET' &&
        r.url().includes('/api/') &&
        !r.url().includes('/api/auth/')
      ) {
        writes.push(`${r.method()} ${r.url()}`);
      }
    });

    await page.goto('/super-admin');
    await page.getByRole('button', { name: /^Users\b/ }).first().click();
    await expect(page.locator('table tbody tr').first()).toBeVisible({
      timeout: 20_000,
    });

    await page.getByRole('button', { name: '+ Add User' }).click();
    const modal = page.getByRole('dialog').last();
    await expect(modal, 'the create dialog never opened').toBeVisible();
    await expect(modal).toContainText('New User');
    // The form is built from the model's own field list: an email input and the
    // password field with its guidance line, not a blank shell.
    await expect(modal.locator('input[type="email"]')).toBeVisible();
    await expect(modal.getByPlaceholder('Min 8 characters')).toBeVisible();

    await modal.getByRole('button', { name: 'Cancel' }).click();
    await expect(modal).toBeHidden();
    expect(
      writes,
      `cancelling still wrote: ${writes.join(', ')}`,
    ).toHaveLength(0);
  });
});

test.describe('Institution Admin Panel', () => {
  test.beforeEach(async ({ page }) => {
    await login(page, INSTITUTION_ADMIN);
    await dismissTour(page);
  });

  test('opens every institution tool without a dead end', async ({ page }) => {
    test.setTimeout(300_000);
    await sweepEveryTool(page, '/admin', 'Administrator Tools');
  });

  test('a deep link opens the tool it names, and an unknown one explains itself', async ({
    page,
  }) => {
    await page.goto('/admin/users');
    await expect(page.locator(`${MAIN} h2`).first()).toContainText('Users');
    await expect(page.locator('table tbody')).toBeVisible({ timeout: 20_000 });

    // `groups` is a platform-console entry: this console has no table for it,
    // so the deep link must say so rather than open an empty shell.
    await page.goto('/admin/groups');
    await expect(page.getByRole('alert')).toContainText(
      'Unknown administrator tool',
    );
    await expect(page.locator(`${MAIN} h1`)).toContainText('Administrator Tools');
  });
});
