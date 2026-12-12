/**
 * The two admin field types the generic form learned last.
 *
 * The admin form gained two field types whose branches in
 * GenericAdminTable.FormField used to compile as dead code, because
 * FieldConfig['type'] never listed them (a `field.type === 'multiselect'`
 * compared against a union without it — that is why `npm run build` failed and
 * why the capability was unreachable rather than merely unused):
 *
 *   1. Group → Permissions (`multiselect`): the checkbox list is fed by
 *      /api/admin/permissions, saving carries the ticked PKs into the group,
 *      the API payload shows them on the created row, and the temp group is
 *      deleted again (net-zero).
 *   2. Prompt Template → Variables (`json`): the JSON textarea renders in the
 *      create form, refuses invalid JSON with its inline message, accepts a
 *      list, and Cancel leaves the server untouched — the field exists because
 *      PromptTemplate.render() substitutes exactly the names listed there.
 */
import { expect, test, type Page } from '@playwright/test';

const PLATFORM_ADMIN = { email: 'superadmin@aviatolms.com', password: 'admin123' };
const TEMP_GROUP = 'Sweep Temp Group';
const TICKED = 2;

// Remove any leftover temp group a previous (possibly failed) run left behind.
// Runs in the browser so the session cookie (and CSRF token) travel with it.
async function cleanupTempGroups(page: Page) {
  await page.evaluate(async (name) => {
    await fetch('/api/auth/csrf/', { credentials: 'include' })
    const token = document.cookie.match(/csrftoken=([^;]+)/)?.[1] ?? ''
    const headers: Record<string, string> = token ? { 'X-CSRFToken': token } : {}
    const res = await fetch('/api/admin/groups/?page_size=100', { credentials: 'include' })
    if (!res.ok) return
    const payload = await res.json()
    const groups = payload?.results ?? payload
    for (const g of groups ?? []) {
      if (g?.name === name) {
        await fetch(`/api/admin/groups/${g.id}/`, {
          method: 'DELETE', credentials: 'include', headers,
        })
      }
    }
  }, TEMP_GROUP)
}

async function login(page: Page) {
  await page.goto('/login');
  await page.fill('input[type="email"]', PLATFORM_ADMIN.email);
  await page.fill('input[type="password"]', PLATFORM_ADMIN.password);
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

test('group permissions multiselect round-trips through the API', async ({ page }) => {
  test.setTimeout(180_000);
  const pageErrors: string[] = [];
  page.on('pageerror', (e) => pageErrors.push(String(e)));

  await login(page);
  await dismissTour(page);
  await page.goto('/super-admin');
  await dismissTour(page);
  // The sidebar entry's accessible name is the title plus its description
  // ("Groups Role groups with granular permission assignment"), so match the
  // title as a prefix rather than the whole name.
  await page.getByRole('button', { name: /^Groups\b/ }).first().click();
  await expect(page.locator('h2')).toContainText('Groups', { timeout: 20_000 });

  const rows = page.locator('table tbody tr');

  // Clear anything an interrupted earlier run left behind, so the round-trip
  // starts from a known baseline and repeats safely.
  let leftover = await rows.filter({ hasText: TEMP_GROUP }).count();
  while (leftover > 0) {
    page.once('dialog', (d) => d.accept());
    await rows.filter({ hasText: TEMP_GROUP }).first().getByRole('button', { name: 'Delete' }).click();
    await page.waitForTimeout(900);
    leftover = await rows.filter({ hasText: TEMP_GROUP }).count();
  }
  const before = await rows.count();
  await cleanupTempGroups(page);

  try {
  // ── Create a temp group with permissions ticked ──────────────────────
  await page.getByRole('button', { name: '+ Add Group' }).click();
  const modal = page.getByRole('dialog').last();
  await modal.locator('input[type="text"]').first().fill(TEMP_GROUP);

  // The options come from /api/admin/permissions — the whole feature is this
  // list, so an empty one is a failure, not a slow load.
  const options = modal.getByRole('checkbox');
  await expect(options.first()).toBeVisible({ timeout: 30_000 });
  expect(await options.count(), 'permission options never loaded').toBeGreaterThan(TICKED);

  for (let i = 0; i < TICKED; i++) await options.nth(i).check();
  // The component's own counter is what it forwards as the field value.
  await expect(modal.getByText(new RegExp(`^${TICKED} of \\d+ selected$`))).toBeVisible();

  await modal.getByRole('button', { name: 'Create Group' }).click();
  await expect(modal).toBeHidden({ timeout: 20_000 });
  await expect(rows.filter({ hasText: TEMP_GROUP })).toHaveCount(1);

  // Cross-check the write path against the API payload rather than the table.
  const res = await page.request.get('/api/admin/groups/?page_size=100');
  expect(res.ok(), 'the groups payload must be readable').toBeTruthy();
  const payload = await res.json();
  const created = (payload.results ?? payload).find(
    (g: { name: string }) => g.name === TEMP_GROUP,
  );
  expect(created, 'the temp group is not in the API payload').toBeTruthy();
  expect(
    (created.permissions ?? []).length,
    `expected ${TICKED} permissions on the created group`,
  ).toBe(TICKED);

  // ── Cleanup: delete the temp group ───────────────────────────────────
  page.once('dialog', (d) => d.accept());
  await rows.filter({ hasText: TEMP_GROUP }).getByRole('button', { name: 'Delete' }).click();
  await expect(rows.filter({ hasText: TEMP_GROUP })).toHaveCount(0, { timeout: 20_000 });
  expect(await rows.count(), 'row count not restored').toBe(before);
  } finally {
    await cleanupTempGroups(page);
  }

  expect(pageErrors, `Uncaught page errors: ${pageErrors.join(' | ')}`).toHaveLength(0);
});

test('prompt template variables render as a validating JSON field', async ({ page }) => {
  test.setTimeout(120_000);
  const pageErrors: string[] = [];
  const writes: string[] = [];
  page.on('pageerror', (e) => pageErrors.push(String(e)));
  page.on('request', (r) => {
    // Signing in is this test's own write; only the form's writes count.
    if (r.method() !== 'GET' && r.url().includes('/api/') && !r.url().includes('/api/auth/')) {
      writes.push(`${r.method()} ${r.url()}`);
    }
  });

  await login(page);
  await dismissTour(page);
  await page.goto('/admin/aiPrompts');
  await dismissTour(page);
  await expect(page.locator('h2')).toContainText('Prompt Templates', { timeout: 20_000 });

  await page.getByRole('button', { name: '+ Add Prompt Template' }).click();
  const modal = page.getByRole('dialog').last();

  // JsonField is the only textarea that disables spellcheck.
  const json = modal.locator('textarea[spellcheck="false"]');
  await expect(json, 'the variables JSON field is missing from the form').toBeVisible();

  await json.fill('["student_name",');
  await expect(modal.getByText(/Not valid JSON/)).toBeVisible();

  await json.fill('["student_name", "course_title"]');
  await expect(modal.getByText(/Not valid JSON/)).toHaveCount(0);

  await modal.getByRole('button', { name: 'Cancel' }).click();
  await expect(modal).toBeHidden();
  expect(writes, `the cancelled form still wrote: ${writes.join(', ')}`).toHaveLength(0);

  expect(pageErrors, `Uncaught page errors: ${pageErrors.join(' | ')}`).toHaveLength(0);
});
