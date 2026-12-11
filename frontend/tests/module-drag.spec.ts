/**
 * Module drag-and-drop (COURSE-DETAIL-VIEW-SPEC §2.2): a dragged module must
 * keep its new position after a reload.
 *
 * This spec writes, so it uses WRITE_BASE, not the read-only BASE host.
 * It puts the original order back at the end, even when an assertion fails,
 * so it can run again and again against the same dev database.
 */
import { expect, test, type Page } from '@playwright/test';
import { ROLES, WRITE_BASE, login } from './support';

const COURSE_PATH = ROLES.instructor.coursePath;

/**
 * The module titles, in the order the page shows them. Read from the grip's
 * label, not the heading: the heading also says "Module {order}", which is
 * renumbered by the save and would never equal the old text.
 */
function moduleOrder(page: Page) {
  return page.evaluate(() =>
    [...document.querySelectorAll('[aria-label^="Reorder module"]')].map((handle) =>
      (handle.getAttribute('aria-label') ?? '').replace(/^Reorder module /, ''),
    ),
  );
}

/** Close the first-run tour if it is on screen. */
async function dismissTour(page: Page) {
  const skip = page.getByRole('button', { name: 'Skip' });
  try {
    await skip.waitFor({ state: 'visible', timeout: 4000 });
    await skip.click();
    await page.getByRole('dialog').waitFor({ state: 'hidden', timeout: 5000 }).catch(() => {});
  } catch {
    // No tour this run.
  }
}

/**
 * Drag the first module below the second one, then wait for the save. The card
 * moves before the PATCH is sent, so the wait is on the refetch that follows a
 * finished save. Without it, a reload would cancel the PATCH and prove nothing.
 */
async function dragFirstBelowSecond(page: Page) {
  const handles = page.locator('[aria-label^="Reorder module"]');
  const from = await handles.first().boundingBox();
  const to = await handles.nth(1).boundingBox();
  if (!from || !to) throw new Error('The module drag handles are not visible.');

  const saved = page.waitForResponse(
    (response) =>
      response.request().method() === 'GET' && response.url().includes('/api/modules/'),
    { timeout: 15_000 },
  );

  await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2);
  await page.mouse.down();
  // The sensor starts the drag after 6 px, so move in steps and pass the
  // second card's centre: the pointer must end over that card, not a gap.
  await page.mouse.move(to.x + to.width / 2, to.y + to.height / 2 + 8, { steps: 20 });
  await page.mouse.up();
  await saved;
}

/** Open the course content tab as an instructor. */
async function openCourseContent(page: Page) {
  await login(page, ROLES.instructor, WRITE_BASE);
  await dismissTour(page);
  await page.goto(`${WRITE_BASE}${COURSE_PATH}`);
  await page.waitForSelector('[aria-label^="Reorder module"]', { timeout: 20_000 });
  await dismissTour(page);
}

test.describe('module drag and drop', () => {
  test('a dragged module keeps its new order after a reload', async ({ page }) => {
    await openCourseContent(page);

    const before = await moduleOrder(page);
    expect(before.length, 'the course needs at least two modules to swap').toBeGreaterThan(1);
    const swapped = [before[1], before[0], ...before.slice(2)];

    try {
      await dragFirstBelowSecond(page);
      await expect.poll(() => moduleOrder(page), { timeout: 10_000 }).toEqual(swapped);

      await page.reload();
      await page.waitForSelector('[aria-label^="Reorder module"]', { timeout: 20_000 });
      await expect.poll(() => moduleOrder(page), { timeout: 10_000 }).toEqual(swapped);
    } finally {
      // Restore the original order, so the dev database is unchanged.
      const now = await moduleOrder(page).catch(() => []);
      if (now[0] === before[1]) {
        await dragFirstBelowSecond(page).catch(() => {});
        await expect.poll(() => moduleOrder(page), { timeout: 10_000 }).toEqual(before);
      }
    }
  });
});
