/**
 * Focused check — the course-detail Staff panel.
 *
 * The panel renders `/api/teaching-assignments/` rows and reads three keys off
 * each assignment: `user_name`, `avatar_url` and `role_display`. This asserts
 * that those keys line up with what the serializer actually sends, because the
 * failure mode is silent — a renamed or omitted key shows a literal `undefined`
 * in the UI rather than throwing:
 *
 *   1. No rendered row may leak `undefined` or `null`.
 *   2. Every row must show the exact `user_name` and `role_display` the
 *      serializer sent, cross-checked against the payload rather than merely
 *      "non-empty" — the Avatar's `?` fallback masks an empty name.
 *   3. Assign → render → remove round-trips, so the keys line up on the write
 *      path too.
 *
 * The round-trip adds a role to an instructor who holds no role in this
 * course, then removes it. The dev seed's own assignment (uicheck_instructor
 * as course builder) is never touched: the test reads it, checks it renders,
 * and leaves it exactly as it found it. The spec owns only the row it creates.
 */

import { expect, test, type Page } from '@playwright/test';

const INSTRUCTOR = { email: 'uicheck_instructor@aviatolms.com', password: 'UiCheck123!' };

// The seed creates CS301, but its database id differs between databases, so
// the course and its offering are resolved from the API instead of pinned.
const COURSE_CODE = 'CS301';
const ROLE = 'ta';
const ROLE_DISPLAY = 'Teaching Assistant';

interface Assignment {
  id: number;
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
  first_name: string;
  last_name: string;
}

async function unpack(page: Page, url: string): Promise<any> {
  const res = await page.request.get(url);
  expect(res.ok(), `GET ${url} must be allowed`).toBeTruthy();
  const payload = await res.json();
  return payload?.results ?? payload;
}

/** Close the first-run tour if it is on screen; it covers the page. */
async function dismissTour(page: Page) {
  const skip = page.getByRole('button', { name: 'Skip' });
  try {
    await skip.waitFor({ state: 'visible', timeout: 4000 });
    await skip.click({ force: true, timeout: 3000 });
    await page.waitForTimeout(400);
  } catch {
    // No tour this run.
  }
}

async function signIn(page: Page) {
  // This account's saved language is French. Pin English so the English
  // labels below match.
  await page.addInitScript(() => window.localStorage.setItem('aviato-lang', 'en'));
  await page.goto('/login');
  await page.fill('input[type="email"]', INSTRUCTOR.email);
  await page.fill('input[type="password"]', INSTRUCTOR.password);
  await page.click('button[type="submit"]');
  await page.waitForURL((url) => !url.pathname.includes('/login'), {
    timeout: 20_000,
  });
  await dismissTour(page);
}

/** The seeded CS301 course, its offerings, and this offering's assignments. */
async function resolveCourse(page: Page) {
  const courses: Array<{ id: number; code: string }> = await unpack(
    page,
    `/api/courses/?search=${COURSE_CODE}`,
  );
  const course = courses.find((c) => c.code === COURSE_CODE);
  expect(course, `this instructor teaches no ${COURSE_CODE} course`).toBeTruthy();

  const offerings: Offering[] = await unpack(page, `/api/offerings/?course_id=${course!.id}`);
  expect(offerings.length, `${COURSE_CODE} has no offering to run the panel on`).toBeGreaterThan(0);

  return { courseId: course!.id, offerings };
}

async function fetchAssignments(page: Page, offeringId: number): Promise<Assignment[]> {
  return unpack(page, `/api/teaching-assignments/?offering=${offeringId}`);
}

/** A stable shape of a payload row, for "did the seed come back unchanged". */
const signature = (rows: Assignment[]) =>
  rows.map((r) => `${r.user}:${r.role}`).sort();

test('the staff panel renders assignment rows without undefined or null', async ({ page }) => {
  test.setTimeout(180_000);

  await signIn(page);
  const { courseId, offerings } = await resolveCourse(page);
  const offering = offerings[0];

  // The seed carries this instructor's course-builder role. Record it before
  // anything else so the test can prove it put the row back untouched.
  const seedAssignments = await fetchAssignments(page, offering.id);
  const seedSignature = signature(seedAssignments);

  await page.goto(`/courses/${courseId}`);
  await dismissTour(page);

  // The teaching-assignments panel is inside the per-offering staff card,
  // which is only rendered when the course-authoring affordance is expanded
  // (the "Offerings & course tools (N)" panel) — the card itself is gated on
  // is_staff. N is the offering count, read from the same API the page reads.
  const offeringsPanel = page.getByRole('button', {
    name: `Offerings & course tools (${offerings.length})`,
  });
  await expect(offeringsPanel).toBeVisible({ timeout: 20_000 });
  await offeringsPanel.click();

  // One staff card per offering, drawn in the API's order, so the first card
  // belongs to the first offering.
  const staffToggle = page.getByRole('button', { name: /^Staff\s*[▾▸]$/ }).first();
  await expect(staffToggle).toBeVisible({ timeout: 20_000 });
  await staffToggle.click();
  await expect(staffToggle).toHaveAttribute('aria-expanded', 'true');

  // Scope every assertion to the staff card itself: the sidebar and header
  // also show people's names and must not mask a broken row.
  const panel = staffToggle.locator('xpath=following-sibling::div[1]');
  await expect(panel).toBeVisible();

  const rows = panel.locator('div.flex.items-center.justify-between');

  // The assignments query is enabled only once the panel is expanded, so the
  // list is still in flight right after the click. Counting before it settles
  // silently reports 0 rows and makes every later count assertion wrong.
  await expect(rows.first().or(panel.getByText('No additional teaching roles assigned.'))).toBeVisible({
    timeout: 15_000,
  });

  // 1. Nothing rendered may leak a raw nullish value.
  await expect(panel).not.toContainText('undefined');
  await expect(panel).not.toContainText('null');

  // 2. Cross-check every rendered row against the payload itself: the row must
  //    carry the exact `user_name` and `role_display` the serializer sent.
  //    This is the regression this spec exists for. A plain "is it non-empty"
  //    check is not enough — when `user_name` is missing the Avatar falls back
  //    to `getInitials('', '')`, which renders a literal `?` and happily masks
  //    the hole.
  const texts = await rows.allInnerTexts();
  expect(texts.length, 'row count must match the payload').toBe(seedAssignments.length);
  for (const a of seedAssignments) {
    expect(
      texts.some((t) => t.includes(a.user_name) && t.includes(a.role_display)),
      `no rendered row carried "${a.user_name}" with role "${a.role_display}"`,
    ).toBe(true);
  }

  // 3. Round-trip: an instructor with no role in this course gets one, the row
  //    must show the payload's user_name + role_display verbatim, then the row
  //    is removed again. The seed's own row stays out of it — a course allows
  //    one role per user, so the round-trip needs a free user.
  const taken = new Set(seedAssignments.map((a) => a.user));
  const primary = new Set(offerings.map((o) => o.instructor));
  const candidates: UserHit[] = await unpack(page, '/api/users/search/?role=instructor');
  const learner = candidates.find((u) => !taken.has(u.id) && !primary.has(u.id));
  expect(
    learner,
    'the seed offers no instructor without a role in this course to try the write path on',
  ).toBeTruthy();

  const removeRowFor = async (userId: number) => {
    for (const a of (await fetchAssignments(page, offering.id)).filter((r) => r.user === userId)) {
      const btn = panel.getByRole('button', {
        name: `Remove ${a.role_display} role from ${a.user_name}`,
        exact: true,
      });
      if ((await btn.count()) > 0) await btn.first().click({ timeout: 10_000 });
    }
    await page.waitForTimeout(600);
  };

  try {
    const search = panel.getByLabel('Search instructor by name or email');
    await search.fill(learner!.email);
    const hit = panel.getByRole('button', { name: learner!.email });
    await expect(hit).toBeVisible({ timeout: 15_000 });
    await hit.click();

    // The seeded row's remove button is labelled "Remove … role from …", so a
    // loose "Role" label match finds two elements; target the select itself.
    await panel.locator('select[aria-label="Role"]').selectOption(ROLE);
    await panel.getByRole('button', { name: 'Assign', exact: true }).click();

    // The write path is the point: wait for the new row to reach the payload,
    // then check the render against that payload rather than a guess.
    await expect
      .poll(async () => (await fetchAssignments(page, offering.id)).length, { timeout: 15_000 })
      .toBe(seedAssignments.length + 1);
    const created = (await fetchAssignments(page, offering.id)).find((r) => r.user === learner!.id);
    expect(created, 'the assigned row never reached the payload').toBeTruthy();

    // The assigned row must show the payload's user_name + role_display
    // verbatim (the search-hit name duplicates the first name once in the
    // Avatar; the assertion is against the payload string).
    await expect(panel).toContainText(`${created!.user_name} — ${created!.role_display}`);

    const remove = panel.getByRole('button', {
      name: `Remove ${created!.role_display} role from ${created!.user_name}`,
      exact: true,
    });
    await expect(remove).toBeVisible({ timeout: 15_000 });
    expect(await remove.getAttribute('aria-label')).toBe(
      `Remove ${created!.role_display} role from ${created!.user_name}`,
    );
    await remove.click();
    await expect(remove).toHaveCount(0, { timeout: 15_000 });

    // Still clean after the write path ran.
    await expect(panel).not.toContainText('undefined');
    await expect(panel).not.toContainText('null');
  } finally {
    // A failed assertion above must not leave the row we assigned behind:
    // remove it, then let the original failure surface.
    await removeRowFor(learner!.id).catch(() => {});
  }

  // Net-zero on the dev database: the seed's own assignment, and nothing else.
  await expect
    .poll(async () => signature(await fetchAssignments(page, offering.id)), { timeout: 15_000 })
    .toEqual(seedSignature);
});
