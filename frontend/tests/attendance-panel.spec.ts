/**
 * The attendance settings panel must survive being opened.
 *
 * The panel called `useQuery` BELOW its `if (!open) return null` guard, which
 * oxlint reports as "React Hook useQuery is called conditionally".
 * `Attendance.tsx` mounts the panel unconditionally and only flips `open`, so
 * the first click on the gear added a hook to an already-mounted component
 * instance — React's "Rendered more hooks than during the previous render"
 * crash, thrown inside the course-detail overlay. The hook now sits above the
 * guard (the fetch is gated by `enabled: open` instead).
 *
 * Opening it through the real UI is the only way to catch a return of that
 * bug — a unit test of the panel renders it once, in the state that never
 * crashed. The preview block is the assertion that matters: it is the part
 * that only renders once the moved hook resolves.
 *
 * Nothing is saved: the panel must not write unless a save is asked for.
 */
import { expect, test } from '@playwright/test';

const INSTRUCTOR = 'uicheck_instructor@aviatolms.com';
const PASSWORD = 'UiCheck123!';
const COURSE_CODE = 'CS301';
const SETTINGS = 'Attendance settings';

test('attendance settings panel opens from the gear and renders its preview', async ({
  page,
}) => {
  test.setTimeout(120_000);
  const pageErrors: string[] = [];
  const writes: string[] = [];
  const overviewStatuses: number[] = [];
  page.on('pageerror', (e) => pageErrors.push(String(e)));
  page.on('request', (r) => {
    // Signing in is this test's own write; only the panel's writes count.
    if (
      r.method() !== 'GET' &&
      r.url().includes('/api/') &&
      !r.url().includes('/api/auth/')
    ) {
      writes.push(`${r.method()} ${r.url()}`);
    }
  });
  // The overview fetch (`attendance-meetings/overall/`) is a GET. The spec
  // has historically asserted overviewStatuses only against writes, so the
  // GET was invisible and the assertion spuriously failed. Record every
  // The overview fetch (`attendance-meetings/overall/`) is a GET. The spec
  // has historically asserted overviewStatuses only against writes, so the
  // GET was invisible and the assertion spuriously failed. Record every
  // overview response so the "overview request succeeded" checks are real.
  page.on('response', (r) => {    if (r.url().includes('/attendance-meetings/overall/')) {      overviewStatuses.push(r.status());    }
  });

  await page.addInitScript(() => window.localStorage.setItem('aviato-lang', 'en'));
  await page.goto('/login');
  await page.fill('input[type="email"]', INSTRUCTOR);
  await page.fill('input[type="password"]', PASSWORD);
  await page.click('button[type="submit"]');
  await page.waitForURL((url) => !url.pathname.includes('/login'), {
    timeout: 20_000,
  });

  const skip = page.getByRole('button', { name: 'Skip' });
  try { await skip.waitFor({ state: 'visible', timeout: 4000 }); await skip.click({ force: true, timeout: 3000 }); await page.waitForTimeout(500); } catch { /* no tour */ }

  // Resolve CS301 by code; its id is not stable across databases.
  const courseId = await page.evaluate(async (code) => {
    const r = await fetch(`/api/courses/?search=${code}`, { credentials: 'include' });
    const payload = await r.json();
    const rows = payload?.results ?? payload;
    return (rows ?? []).find((c: { code: string }) => c.code === code)?.id;
  }, COURSE_CODE);
  await page.goto(`/courses/${courseId}`);
  await expect(page.getByRole('tab', { name: /Content/ })).toBeVisible({
    timeout: 15_000,
  });

  // Open the attendance dialog from the course sidebar, then expand the
  // attendance disclosure inside it: the tabs and the settings gear only exist
  // once that disclosure is open (`{open && ...}` in Attendance.tsx).
  await page
    .getByRole('button', { name: /(Mark attendance|View your attendance)/ })
    .first()
    .click();
  await page.waitForTimeout(1200);
  const disclosure = page
    .getByRole('button', { name: /^(Attendance|Hide attendance)$/ })
    .first();
  await expect(
    disclosure,
    'the attendance disclosure is missing from the dialog',
  ).toBeVisible({ timeout: 15_000 });
  if ((await disclosure.getAttribute('aria-expanded')) !== 'true') {
    await disclosure.click();
  }
  await expect(disclosure).toHaveAttribute('aria-expanded', 'true');

  await page.getByRole('button', { name: SETTINGS, exact: true }).first().click();

  const panel = page.getByRole('dialog', { name: SETTINGS });
  await expect(panel, 'the settings panel never opened').toBeVisible({
    timeout: 20_000,
  });
  await expect(page.getByText('Something went wrong')).toHaveCount(0);
  await expect(panel.getByText('Attendance values')).toBeVisible();

  // The preview block is the part that depends on the moved hook resolving.
  await expect(
    panel.getByText('Converted roster against this scale — preview before saving'),
  ).toBeVisible({ timeout: 20_000 });
  expect(overviewStatuses, 'the overview request never succeeded').toContain(200);
  expect(
    overviewStatuses.filter((s) => s >= 400),
    'overview request failed',
  ).toHaveLength(0);

  // Close: Escape must not save, and the panel has to go away.
  await page.keyboard.press('Escape');
  await expect(panel).toBeHidden({ timeout: 15_000 });
  await expect(page.getByText('Something went wrong')).toHaveCount(0);
  expect(
    writes,
    `the panel wrote while only being opened: ${writes.join(', ')}`,
  ).toHaveLength(0);
  expect(
    pageErrors,
    `Uncaught page errors: ${pageErrors.join(' | ')}`,
  ).toHaveLength(0);
});
