/**
 * Focused check — the course-detail Staff panel.
 *
 * The panel reads `user_name`, `avatar_url` and `role_display` off each
 * `/api/teaching-assignments/` row. A renamed or missing key does not throw:
 * it shows a literal `undefined`, and an empty name falls back to the Avatar's
 * `?`. So this spec holds the render against the payload:
 *
 *   1. No rendered row may leak `undefined` or `null`.
 *   2. Every payload row must render as "{user_name} — {role_display}".
 *   3. Assign → render → remove round-trips, so the write path is checked too.
 *
 * The dev seed's own row (uicheck_instructor as course builder) is only read,
 * never deleted: a course allows one role per user, so the round-trip runs on
 * an instructor who holds no role here. The test ends by proving the
 * assignment list matches the seed again.
 */

import { expect, test, type Page } from '@playwright/test';

const INSTRUCTOR = { email: 'uicheck_instructor@aviatolms.com', password: 'UiCheck123!' };

// The seed creates CS301, but its database id differs between databases, so
// the course and offering are looked up instead of pinned.
const COURSE_CODE = 'CS301';
const ROLE = 'ta';

interface Assignment {
  user: number;
  user_name: string;
  role: string;
  role_display: string;
}

interface Offering {
  id: number;
  instructor?: number;
}

interface UserHit {
  id: number;
  email: string;
}

async function getList<T>(page: Page, url: string): Promise<T[]> {
  const res = await page.request.get(url);
  expect(res.ok(), `GET ${url} must be allowed`).toBeTruthy();
  const payload = await res.json();
  return payload?.results ?? payload;
}

const fetchAssignments = (page: Page, offeringId: number) =>
  getList<Assignment>(page, `/api/teaching-assignments/?offering=${offeringId}`);

/** A payload's rows as "user:role", for "did the seed come back unchanged". */
const signature = (rows: Assignment[]) => rows.map((r) => `${r.user}:${r.role}`).sort();

/** Close the first-run tour, which covers the page until its Skip is pressed. */
async function skipTour(page: Page) {
  try {
    await page.getByRole('button', { name: 'Skip' }).click({ timeout: 5000 });
  } catch {
    // Already seen on this account.
  }
}

test('the staff panel renders assignment rows without undefined or null', async ({ page }) => {
  test.setTimeout(90_000);

  // This account's saved language is French; every label below is English.
  await page.addInitScript(() => window.localStorage.setItem('aviato-lang', 'en'));
  await page.goto('/login');
  await page.fill('input[type="email"]', INSTRUCTOR.email);
  await page.fill('input[type="password"]', INSTRUCTOR.password);
  await page.click('button[type="submit"]');
  await page.waitForURL((url) => !url.pathname.includes('/login'), { timeout: 20_000 });
  await skipTour(page); // Skip sets the per-user "seen" flag, so once is enough.

  const courses = await getList<{ id: number; code: string }>(
    page,
    `/api/courses/?search=${COURSE_CODE}`,
  );
  const course = courses.find((c) => c.code === COURSE_CODE);
  expect(course, `this instructor teaches no ${COURSE_CODE} course`).toBeTruthy();

  const offerings = await getList<Offering>(page, `/api/offerings/?course_id=${course!.id}`);
  expect(offerings.length, `${COURSE_CODE} has no offering to run the panel on`).toBeGreaterThan(0);
  const offering = offerings[0];

  const seed = await fetchAssignments(page, offering.id);
  const seedSig = signature(seed);

  await page.goto(`/courses/${course!.id}`);
  await skipTour(page);

  // The staff card sits in the "Offerings & course tools (N)" disclosure, and
  // N is the offering count the page got from the same API.
  await page
    .getByRole('button', { name: `Offerings & course tools (${offerings.length})` })
    .click();

  // One card per offering, drawn in the API's order.
  const staffToggle = page.getByRole('button', { name: /^Staff\s*[▾▸]$/ }).first();
  await staffToggle.click();
  await expect(staffToggle).toHaveAttribute('aria-expanded', 'true');

  // The card body is the toggle's next sibling. The sidebar and header repeat
  // people's names, so assertions must stay inside it.
  const panel = staffToggle.locator('xpath=following-sibling::div[1]');

  // Assignment rows are the ones with a "Remove {role} role from {name}"
  // button. The list is fetched only after the card expands, so this count
  // also waits for it to arrive.
  const removeButtons = panel.getByRole('button', { name: /^Remove .+ role from .+$/ });
  await expect(removeButtons).toHaveCount(seed.length, { timeout: 15_000 });

  // 1. No raw nullish value anywhere in the card.
  await expect(panel).not.toContainText('undefined');
  await expect(panel).not.toContainText('null');

  // 2. Each payload row renders its two strings, in order and adjacent.
  const panelText = async () => (await panel.innerText()).replace(/\s+/g, ' ');
  for (const a of seed) {
    expect(await panelText(), `${a.user_name} is not shown with ${a.role_display}`).toContain(
      `${a.user_name} — ${a.role_display}`,
    );
  }

  // 3. Round-trip on an instructor who holds no role in this course.
  const taken = new Set(seed.map((a) => a.user));
  const primary = new Set(offerings.map((o) => o.instructor));
  const free = (await getList<UserHit>(page, '/api/users/search/?role=instructor')).find(
    (u) => !taken.has(u.id) && !primary.has(u.id),
  );
  expect(free, 'no instructor without a role in this course to try the write path on').toBeTruthy();

  const rowFor = async (userId: number) =>
    (await fetchAssignments(page, offering.id)).find((a) => a.user === userId);
  const removeButtonFor = (a: Assignment) =>
    panel.getByRole('button', {
      name: `Remove ${a.role_display} role from ${a.user_name}`,
      exact: true,
    });

  try {
    await panel.getByLabel('Search instructor by name or email').fill(free!.email);
    await panel.getByRole('button', { name: free!.email }).click();
    // A loose "Role" label also matches the seeded row's "Remove … role"
    // button, so target the select itself.
    await panel.locator('select[aria-label="Role"]').selectOption(ROLE);
    await panel.getByRole('button', { name: 'Assign', exact: true }).click();

    // The write path is the point: read the new row back from the payload and
    // hold the render against that, not against a guessed string.
    await expect.poll(async () => Boolean(await rowFor(free!.id)), { timeout: 15_000 }).toBe(true);
    const created = (await rowFor(free!.id))!;
    // The mutation invalidates the query; wait for the refetch to render the
    // new row before checking or removing it.
    await expect(
      panel,
      'the new row does not show the payload strings',
    ).toContainText(`${created.user_name} — ${created.role_display}`, { timeout: 15_000 });
    await removeButtonFor(created).click();
  } finally {
    // A failed assertion must not leave the row we assigned behind.
    const mine = await rowFor(free!.id).catch(() => undefined);
    if (mine) await removeButtonFor(mine).click({ timeout: 10_000 }).catch(() => {});
  }

  // Net-zero: the seed's own rows, and nothing else.
  await expect
    .poll(async () => signature(await fetchAssignments(page, offering.id)), { timeout: 15_000 })
    .toEqual(seedSig);
});
