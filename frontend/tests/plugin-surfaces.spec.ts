/**
 * Plugin surfaces: a disabled add-on hides the UI it owns.
 *
 * The backend gate answers 404 for the routes of a disabled plugin
 * (core_platform/plugins.py). This spec guards the other half: the course
 * Analytics tab and the per-item Accessibility button must disappear too, not
 * stay on screen and fail on click.
 *
 * WHY A ROUTE INTERCEPT
 * ---------------------
 * The registry reads PLUGINS_DISABLED once, at server startup, so a test
 * cannot switch an add-on off inside a running dev server. The spec first
 * checks the enabled state (both surfaces visible — so a build that always
 * hides them fails here), then intercepts GET /api/v1/plugins/ and returns
 * `enabled: false` for both slugs, and reloads. That is the same payload the
 * server sends when the add-ons are off; the components read it the same way.
 *
 * Register the route on the CONTEXT, not the page: the app's service worker
 * (public/sw.js) intercepts GET /api/ fetches, and Playwright's page.route()
 * cannot see service-worker-handled requests. context.route() sees the
 * service worker's own fetch and fulfils it.
 *
 * The course is found through the API, not pinned: it must hold at least one
 * content item and its viewer must be staff, because the Analytics tab is
 * instructor-only. Nothing is written, so the seed is untouched.
 */
import { expect, test, type Page } from './fixtures';
import { BASE, login } from './support';

// Teaches CS301 in the dev seed, like course-detail-sweep.spec.ts.
const INSTRUCTOR = { email: 'uicheck_instructor@aviatolms.com', password: 'UiCheck123!' };

type Found = { course: number; moduleTitle: string; itemTitle: string };

/** A content item in a course this user teaches, with its module title. */
async function findItem(page: Page): Promise<Found | null> {
  return await page.evaluate(async (base) => {
    const list = await (await fetch(`${base}/api/content-items/?limit=20`, { credentials: 'include' })).json();
    for (const item of list.results ?? list) {
      const mod = await (await fetch(`${base}/api/modules/${item.module}/`, { credentials: 'include' })).json();
      if (!mod?.course) continue;
      const detail = await (await fetch(`${base}/api/courses/${mod.course}/`, { credentials: 'include' })).json();
      if (detail?.viewer?.is_staff) {
        return { course: mod.course, moduleTitle: mod.title, itemTitle: item.title };
      }
    }
    return null;
  }, BASE);
}

/** Registry payload with both add-ons off; other plugins stay absent (enabled). */
const BOTH_ADD_ONS_OFF = {
  plugins: [
    { slug: 'accessibility', name: 'Accessibility', version: '1', description: '', core: false, enabled: false, nav: [] },
    { slug: 'analytics', name: 'Course Analytics', version: '1', description: '', core: false, enabled: false, nav: [] },
  ],
};

test('a disabled add-on hides the analytics tab and the accessibility button', async ({ page }) => {
  test.setTimeout(180_000);

  await login(page, INSTRUCTOR, BASE);
  const found = await findItem(page);
  expect(found, 'no content item in a course this user teaches').toBeTruthy();
  const { course, moduleTitle, itemTitle } = found!;

  // ── Enabled: both surfaces are on screen ───────────────────────────
  await page.goto(`${BASE}/courses/${course}`);
  await expect(page.getByRole('tab', { name: /^Content/ })).toBeVisible({ timeout: 20_000 });
  await expect(page.getByRole('tab', { name: /^Analytics/ })).toBeVisible({ timeout: 20_000 });

  const moduleCard = () =>
    page.locator('[role="button"][aria-expanded]').filter({ hasText: moduleTitle }).first();
  await moduleCard().click();
  await expect(
    page.getByRole('button', { name: `Accessibility check for ${itemTitle}` }),
  ).toBeVisible({ timeout: 20_000 });

  // ── Disabled: the tab and the button are gone ──────────────────────
  await page.context().route('**/api/v1/plugins/', (route) => route.fulfill({ json: BOTH_ADD_ONS_OFF }));

  // The page draws before the registry query returns, so wait for that
  // response instead of sleeping. Both surfaces read the same `enabled` state.
  await Promise.all([
    page.waitForResponse((r) => r.url().includes('/api/v1/plugins/') && r.request().method() === 'GET'),
    page.reload(),
  ]);

  await expect(page.getByRole('tab', { name: /^Content/ })).toBeVisible({ timeout: 20_000 });
  await expect(page.getByRole('tab', { name: /^Analytics/ })).toHaveCount(0);

  // Wait on the expansion itself: the card reports aria-expanded.
  await moduleCard().click();
  await expect(moduleCard()).toHaveAttribute('aria-expanded', 'true', { timeout: 20_000 });
  await expect(
    page.getByRole('button', { name: `Accessibility check for ${itemTitle}` }),
  ).toHaveCount(0);
});
