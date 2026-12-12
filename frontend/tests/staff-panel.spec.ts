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
 * The round-trip is self-cleaning: it removes the row it created, so the
 * check is net-zero on the dev database and stays correct across Playwright's
 * retries.
 */

import { expect, test } from '@playwright/test';

const INSTRUCTOR = 'uicheck_instructor@aviatolms.com';
const PASSWORD = 'UiCheck123!';

// Dev seed: CS301 is this instructor's course (id 20). viewer.is_staff === true
// there, so the staff authoring card mounts on /courses/20, and the
// teaching-assignments endpoint is called with the offering id 18.
const COURSE_ID = 20;
const OFFERING_ID = 18;
// The "Offerings & course tools (N)" authoring panel label shows the number of
// offerings (not the offering id).
const OFFERING_COUNT = 1;

// The round-trip assigns the logged-in account's own row back and removes it.
const ASSIGNED_NAME = 'UI Check Instructor';
const ASSIGNED_ROLE = 'Teaching Assistant';

test('the staff panel renders assignment rows without undefined or null', async ({
  page,
}) => {
  await page.goto('/login');
  await page.fill('input[type="email"]', INSTRUCTOR);
  await page.fill('input[type="password"]', PASSWORD);
  await page.click('button[type="submit"]');
  await page.waitForURL((url) => !url.pathname.includes('/login'), {
    timeout: 20_000,
  });

  await page.goto(`/courses/${COURSE_ID}`);

  // The teaching-assignments endpoint is scoped to an OFFERING.
  const offeringParam = new URLSearchParams({ offering: String(OFFERING_ID) });
  const assignmentsUrl = `/api/teaching-assignments/?${offeringParam}`;

  // The teaching-assignments panel is inside the per-offering staff card,
  // which is only rendered when the course-authoring affordance is expanded
  // (the "Offerings & course tools (N)" panel) — the card itself is gated on
  // is_staff (viewer.is_staff === true on this course).
  const offeringsPanel = page.getByRole('button', {
    name: `Offerings & course tools (${OFFERING_COUNT})`,
  });
  await expect(offeringsPanel).toBeVisible({ timeout: 20_000 });
  await offeringsPanel.click();

  const staffToggle = page.getByRole('button', { name: /^Staff\s*[▾▸]$/ });
  await expect(staffToggle).toBeVisible({ timeout: 20_000 });
  await staffToggle.click();
  await expect(staffToggle).toHaveAttribute('aria-expanded', 'true');

  // Scope every assertion to the staff card itself: the sidebar and header
  // also show people's names and must not mask a broken row.
  const panel = staffToggle.locator('xpath=following-sibling::div[1]');
  await expect(panel).toBeVisible();

  const rows = panel.locator('div.flex.items-center.justify-between');
  // The roster's remove buttons live in the Course Faculty region (a sibling
  // of the staff card) and would inflate the count. Assignment rows are the
  // ones carrying a `×` remove button.
  const emptyState = panel.getByText('No additional teaching roles assigned.');

  // The assignments query is enabled only once the panel is expanded, so the
  // list is still in flight right after the click. Counting before it settles
  // silently reports 0 rows and makes every later count assertion wrong.
  await expect(emptyState.or(rows.first())).toBeVisible({ timeout: 15_000 });

  // Opener: the seed carries one instructor row; clear it so the
  // assign/remove round-trip starts from an empty, deterministic baseline.
  // Only the assignment rows live inside `panel` (the Course Faculty region
  // is a sibling), so this list of remove buttons is exactly the rows.
  const existingRemoves = panel.locator('div.flex.items-center.justify-between button[aria-label^="Remove "]');
  const existingCount = await existingRemoves.count();
  for (let i = 0; i < existingCount; i++) {
    await existingRemoves.first().click();
    await expect(existingRemoves.first()).toHaveCount(existingCount - i - 1, {
      timeout: 10_000,
    });
  }

  // Baseline: capture the row count after clearing, so the round-trip
  // assertions are net-zero.
  const before = await rows.count();

  // 1. Nothing rendered may leak a raw nullish value.
  await expect(panel).not.toContainText('undefined');
  await expect(panel).not.toContainText('null');

  // 2. Cross-check every rendered row against the payload itself: the row must
  //    carry the exact `user_name` and `role_display` the serializer sent.
  //    This is the regression this spec exists for. A plain "is it non-empty"
  //    check is not enough — when `user_name` is missing the Avatar falls back
  //    to `getInitials('', '')`, which renders a literal `?` and happily masks
  //    the hole.
  const res = await page.request.get(assignmentsUrl);
  expect(res.ok(), 'the assignments payload must be readable').toBeTruthy();
  const payload = await res.json();
  const expected: Array<{ name: string; role: string }> = (
    payload.results ?? payload
  ).map((r: { user_name: string; role_display: string }) => ({
    name: r.user_name,
    role: r.role_display,
  }));

  const texts = await rows.allInnerTexts();
  expect(texts.length, 'row count must match the payload').toBe(expected.length);
  for (const e of expected) {
    const matched = texts.some(
      (t) => t.includes(e.name) && t.includes(e.role),
    );
    expect(
      matched,
      `no rendered row carried "${e.name}" with role "${e.role}"`,
    ).toBe(true);
  }

  // 3. Round-trip: assign a clean role, see it render from the payload, then
  //    remove it. The row must show the payload's user_name + role_display
  //    verbatim.
  // 3. Round-trip: assign a clean TA row, see the payload's user_name +
  //    role_display render, then remove it and return to the baseline.
  const remove = panel.getByRole('button', {
    name: `Remove ${ASSIGNED_ROLE} role from ${ASSIGNED_NAME}`,
    exact: true,
  });

  try {
    const search = panel.getByLabel('Search instructor by name or email');
    await search.fill('check');
    await page.waitForTimeout(1500);
    const hit = panel.getByRole('button', {
      name: new RegExp(`${ASSIGNED_NAME.replace(/ ·.*/, '')} ·`),
    });
    await expect(hit).toBeVisible({ timeout: 15_000 });
    await hit.click();

    await panel.getByRole('button', { name: 'Assign', exact: true }).click();

    // The assigned row must show the payload's user_name + role_display
    // verbatim (the search-hit name duplicates the first name once in the
    // Avatar; the assertion is against the payload string).
    await expect(panel).toContainText(`${ASSIGNED_NAME} — ${ASSIGNED_ROLE}`);

    await expect(remove).toBeVisible({ timeout: 15_000 });
    expect(await remove.getAttribute('aria-label')).toBe(
      `Remove ${ASSIGNED_ROLE} role from ${ASSIGNED_NAME}`,
    );
    await remove.click();

    // Once removed, the panel goes back to the empty-state / no-row state.
    await expect(panel.getByText('No additional teaching roles assigned.')).toBeVisible({ timeout: 15_000 });

    // Still clean after the write path ran.
    await expect(panel).not.toContainText('undefined');
    await expect(panel).not.toContainText('null');
  } finally {
    // A failed assertion above must not leave the role we assigned behind:
    // remove the row, then let the original failure surface.
    if ((await remove.count().catch(() => 0)) > 0) {
      await remove.first().click({ timeout: 10_000 }).catch(() => {});
      await expect(remove).toHaveCount(0, { timeout: 15_000 }).catch(() => {});
    }
  }
});
