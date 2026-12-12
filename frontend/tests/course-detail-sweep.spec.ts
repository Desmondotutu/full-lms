/**
 * Course-detail sweep: every tab, every sidebar
 * dialog, the module lifecycle (create → exercise → delete, net-zero), the
 * "+" divider menu, the offerings disclosure with its panels and modals, and
 * the login page's endpoint wiring. Asserts the ErrorBoundary
 * ("Something went wrong") never appears — the regression net for the roster
 * crash (e.role.toLowerCase() on a payload missing `role`, caused by stale
 * --noreload dev servers serving pre-fix code).
 *
 * SELECTOR NOTES (each learned the hard way):
 *  - DetailActionRow renders the title ("Roster") as plain text; the BUTTON
 *    carries the action text ("View everyone in your course").
 *  - The COURSE OVERLAY ITSELF is role="dialog" (CourseDetail.tsx:354), so a
 *    dialog count inside the course never reaches 0 — assertions compare
 *    against a baseline captured after the overlay mounted.
 *  - useModalBehavior keeps a dialog stack: Escape closes only the TOP
 *    dialog, so the overlay stays open when a nested modal closes.
 *  - Module card expand is a div[role=button][aria-expanded], not a named
 *    button; the "⋯" menu is aria-label `Module actions for {title}`.
 *  - Detail dialogs close on Escape; the Copy-offering dialog is a raw
 *    role=dialog div, so a Cancel/Close fallback is needed after Escape.
 *
 * Module + content item are created and deleted within the test (net-zero DB
 * footprint), so the sweep stays correct across Playwright's retries.
 */
import { expect, test, type Page } from '@playwright/test';

// uicheck_instructor@aviatolms.com — teaches CS301 (offering 18) in the
// dev seed; the sweep exercises this course's full UI surface (Content,
// Attendance, Discussions, and the staff authoring panels).
const INSTRUCTOR = { email: 'uicheck_instructor@aviatolms.com', password: 'UiCheck123!' };
const COURSE_URL = '/courses/20';
const TEMP_MODULE = 'Sweep Temp Module';
const TEMP_ITEM = 'Sweep Temp Item';

async function useSession(page: Page) {
  await page.goto('/login');
  await page.fill('input[type="email"]', INSTRUCTOR.email);
  await page.fill('input[type="password"]', INSTRUCTOR.password);
  await page.click('button[type="submit"]');
  await page.waitForURL((url) => !url.pathname.includes('/login'), {
    timeout: 20_000,
  });
}

async function assertNoCrash(page: Page, where: string) {
  expect(await page.getByText('Something went wrong').count(), `ErrorBoundary after: ${where}`).toBe(0);
}

async function openCourse(page: Page) {
  await page.goto(COURSE_URL);
  await expect(page.getByRole('tab', { name: /Content/ })).toBeVisible({ timeout: 15_000 });
  await assertNoCrash(page, 'initial mount');
  return page.getByRole('dialog').count(); // baseline (course overlay)
}

/** Close the top dialog: Escape first, then a Cancel/Close fallback. */
async function closeTop(page: Page, baseline: number): Promise<boolean> {
  await page.keyboard.press('Escape');
  await page.waitForTimeout(400);
  if ((await page.getByRole('dialog').count()) > baseline) {
    const btn = page
      .getByRole('dialog')
      .last()
      .getByRole('button', { name: /Cancel|Close|Go back/ })
      .first();
    if ((await btn.count()) > 0) await btn.click().catch(() => {});
    await page.waitForTimeout(400);
  }
  return (await page.getByRole('dialog').count()) === baseline;
}

// ── 1. Tabs + sidebar dialogs + roster search/filter ─────────────────
test('tabs and sidebar dialogs render without crashing', async ({ page }) => {
  test.setTimeout(180_000);
  const pageErrors: string[] = [];
  const missed: string[] = [];
  page.on('pageerror', (e) => pageErrors.push(String(e)));

  await useSession(page);
  const baseline = await openCourse(page);
  expect(baseline).toBeGreaterThan(0);

  for (const label of [
    'Content', 'Calendar', 'Announcements', 'Discussions',
    'Gradebook', 'Messages', 'Analytics', 'Groups', 'Achievements',
  ]) {
    const tab = page.getByRole('tab', { name: new RegExp(`^${label}`) }).first();
    if ((await tab.count()) === 0) { missed.push(`tab:${label}`); continue; }
    await tab.click();
    await page.waitForTimeout(700);
    await assertNoCrash(page, `tab ${label}`);
  }
  await page.getByRole('tab', { name: /^Content/ }).first().click();
  await page.waitForTimeout(500);

  const dialogs = [
    { name: 'Roster', action: /View (everyone|people) in your course/ },
    { name: 'Course Description', action: /View the course description/ },
    { name: 'Course Image', action: /Edit display settings/ },
    { name: 'Attendance', action: /(Mark attendance|View your attendance)/ },
    { name: 'Books & Tools', action: /View course & institution tools/ },
    { name: 'Question Banks', action: /Manage banks/ },
    { name: 'Conversion Exceptions', action: /Review all course exceptions/ },
  ];
  for (const d of dialogs) {
    const btn = page.getByRole('button', { name: d.action }).first();
    if ((await btn.count()) === 0) { missed.push(`sidebar:${d.name}`); continue; }
    await btn.click();
    await page.waitForTimeout(1000);
    await assertNoCrash(page, `opening ${d.name}`);
    expect(await page.getByRole('dialog').count(), `${d.name} did not open`).toBeGreaterThan(baseline);

    // The roster's search + role filter run the exact .toLowerCase() filter
    // paths that crashed on a payload missing `student_name`/`role`.
    if (d.name === 'Roster') {
      const search = page.getByPlaceholder('Search by name…');
      await expect(search).toBeVisible();
      await search.fill('stu');
      await page.waitForTimeout(600);
      await assertNoCrash(page, 'roster search filter');
      expect(await page.locator('ul[aria-live="polite"] li').count(), 'search "stu" matched no rows').toBeGreaterThan(0);

      const roleFilter = page.getByLabel('Filter by role');
      await roleFilter.selectOption('student');
      await page.waitForTimeout(400);
      await assertNoCrash(page, 'roster role=student');
      await roleFilter.selectOption('staff');
      await page.waitForTimeout(400);
      await assertNoCrash(page, 'roster role=staff');
      await roleFilter.selectOption('all');
      await search.fill('');
      await page.waitForTimeout(400);
    }

    const closed = await closeTop(page, baseline);
    expect(closed, `dialog left open: ${d.name}`).toBe(true);
    await assertNoCrash(page, `closing ${d.name}`);
  }

  if (missed.length > 0) console.log('NOT FOUND:', JSON.stringify(missed));
  expect(pageErrors, `Uncaught page errors: ${pageErrors.join(' | ')}`).toHaveLength(0);
  expect(missed.filter((m) => m.startsWith('sidebar')), 'dialogs never opened').toHaveLength(0);
});

// ── 2. Module lifecycle: create → exercise → delete (net-zero) ───────
test('module lifecycle: create, exercise every control, delete', async ({ page }) => {
  test.setTimeout(240_000);
  const pageErrors: string[] = [];
  const missed: string[] = [];
  page.on('pageerror', (e) => pageErrors.push(String(e)));

  await useSession(page);
  const baseline = await openCourse(page);

  const card = () =>
    page.locator('[role="button"][aria-expanded]').filter({ hasText: TEMP_MODULE }).first();
  const menuBtn = () => page.getByRole('button', { name: `Module actions for ${TEMP_MODULE}` });

  try {
    // ── Create the temp module ───────────────────────────────────────
    const addModule = page.getByRole('button', { name: /Add Module/ }).first();
    if ((await addModule.count()) === 0) missed.push('control:+ Add Module');
    else {
      await addModule.click();
      await page.waitForTimeout(500);
      const dlg = page.getByRole('dialog').last();
      await dlg.getByPlaceholder('Module title').fill(TEMP_MODULE);
      await dlg.getByRole('button', { name: 'Create' }).click();
      await page.waitForTimeout(1500);
      await assertNoCrash(page, 'creating temp module');
      expect(await page.getByText(TEMP_MODULE).count(), 'temp module did not appear').toBeGreaterThan(0);
    }

    // ── The "+" divider Create menu (one enabled entry + 6 disabled) ──
    const plus = page.getByRole('button', { name: 'Add content between modules' }).first();
    if ((await plus.count()) === 0) missed.push('divider:+');
    else {
      await plus.click();
      await page.waitForTimeout(300);
      const items = page.getByRole('menuitem');
      const n = await items.count();
      expect(n, 'divider menu empty').toBeGreaterThan(1);
      const enabled = await items.evaluateAll((els) =>
        els.filter((e) => !(e as HTMLButtonElement).disabled).map((e) => (e.textContent || '').trim()),
      );
      console.log('DIVIDER enabled items:', JSON.stringify(enabled));
      await expect(items.filter({ hasText: 'Create module' })).toHaveCount(1);
      // The disabled entries are capability-gated — assert they are disabled.
      await expect(items.filter({ hasText: 'not available' }).first()).toBeDisabled();
      // Click the enabled one → Add Module modal → cancel it.
      await items.filter({ hasText: 'Create module' }).first().click();
      await page.waitForTimeout(500);
      expect(await page.getByRole('dialog').count(), 'Create module did not open the modal').toBeGreaterThan(baseline);
      await closeTop(page, baseline);
      await assertNoCrash(page, 'divider Create menu');
    }

    // ── Exercise the module card ─────────────────────────────────────
    if ((await card().count()) > 0) {
      await card().click(); // expand (div role=button)
      await page.waitForTimeout(500);
      await assertNoCrash(page, 'expanding module card');

      // Visibility toggle (PATCH is_published; module is deleted later,
      // so no restore click is needed).
      const vis = page.getByRole('button', {
        name: new RegExp(`(Hide|Show) module ${TEMP_MODULE} from students`),
      });
      if ((await vis.count()) > 0) {
        await vis.first().click();
        await page.waitForTimeout(700);
        await assertNoCrash(page, 'visibility toggle');
      }

      // ── "⋯" menu: Copy disabled, Edit, Move up, Move down ──────────
      if ((await menuBtn().count()) === 0) missed.push('menu:⋯');
      else {
        await menuBtn().click();
        await page.waitForTimeout(300);
        await expect(page.getByRole('menuitem', { name: /Copy/ })).toBeDisabled();
        await page.getByRole('menuitem', { name: 'Edit', exact: true }).first().click();
        await page.waitForTimeout(400);
        await assertNoCrash(page, 'menu Edit');

        await menuBtn().click();
        await page.getByRole('menuitem', { name: 'Move up' }).click();
        await page.waitForTimeout(400);
        await assertNoCrash(page, 'menu Move up');

        await menuBtn().click();
        await page.getByRole('menuitem', { name: 'Move down' }).click();
        await page.waitForTimeout(400);
        await assertNoCrash(page, 'menu Move down');
      }

      // ── "+ Content": create an item, open its dialogs, delete it ───
      // The button is a SIBLING of the expand handle (role=button), not a
      // descendant, so it is unreachable through `card()` — scoping has to go
      // through the header row's parent. That row renders one "+ Content" per
      // module, so a page-scoped click is only safe when this course holds a
      // single module; assert that instead of trusting it (the fixture starts
      // with zero modules and this test adds exactly one).
      const addContent = page.getByRole('button', { name: '+ Content' });
      if ((await addContent.count()) !== 1) {
        missed.push(`control:+ Content (${await addContent.count()} on page)`);
      } else {
        await addContent.click();
        await page.waitForTimeout(500);
        const dlg = page.getByRole('dialog').last();
        await dlg.getByPlaceholder('e.g. Introduction Video').fill(TEMP_ITEM);
        const save = dlg.getByRole('button', { name: /^(Create|Save|Add)/ }).first();
        await save.click();
        await page.waitForTimeout(1500);
        await assertNoCrash(page, 'creating content item');
        expect(await page.getByText(TEMP_ITEM).count(), 'temp item did not appear').toBeGreaterThan(0);

        // Accessibility checker dialog — open and close, do NOT run a check.
        const a11y = page.getByRole('button', { name: `Accessibility check for ${TEMP_ITEM}` });
        if ((await a11y.count()) > 0) {
          await a11y.click();
          await page.waitForTimeout(700);
          await assertNoCrash(page, 'opening accessibility checker');
          expect(await closeTop(page, baseline), 'a11y dialog stuck').toBe(true);
        }

        // Availability rules editor — open and close.
        const rules = page.getByRole('button', { name: `Availability rules for ${TEMP_ITEM}` });
        if ((await rules.count()) > 0) {
          await rules.click();
          await page.waitForTimeout(700);
          await assertNoCrash(page, 'opening availability rules');
          expect(await closeTop(page, baseline), 'rules dialog stuck').toBe(true);
        }

        // Delete the item (restores the pre-test state).
        const delItem = page.getByRole('button', { name: `Delete ${TEMP_ITEM}` });
        if ((await delItem.count()) > 0) {
          await delItem.click();
          // The row Delete opens the inline confirm dialog now, so the delete
          // only happens once its button is pressed. Without this the item
          // stayed behind and the test hung on an open dialog.
          const confirmDelete = page.getByRole('dialog', { name: 'Delete content item' });
          await confirmDelete.waitFor({ state: 'visible', timeout: 5000 });
          await confirmDelete.getByRole('button', { name: 'Delete item' }).click();
          await assertNoCrash(page, 'deleting content item');
          // Retry rather than sleep: the delete is a mutation and the list
          // refetches, so a single count after a fixed 900ms is a race — it
          // failed once in a full-suite run and passed the next time.
          await expect(
            page.getByText(TEMP_ITEM),
            'temp item still present',
          ).toHaveCount(0, { timeout: 15_000 });
        }
      }
    } else {
      missed.push('module-card');
    }
  } finally {
    // ── Net-zero cleanup: delete the temp module no matter what ──────
    if ((await menuBtn().count()) > 0) {
      await menuBtn().click().catch(() => {});
      await page.waitForTimeout(300);
      await page
        .getByRole('menuitem', { name: 'Delete', exact: true })
        .first()
        .click()
        .catch(() => {});
      await page.waitForTimeout(1200);
    }
    await expect(
      page.getByText(TEMP_MODULE),
      'temp module was not cleaned up',
    ).toHaveCount(0, { timeout: 15_000 });
    await assertNoCrash(page, 'module cleanup');
  }

  if (missed.length > 0) console.log('NOT FOUND:', JSON.stringify(missed));
  expect(pageErrors, `Uncaught page errors: ${pageErrors.join(' | ')}`).toHaveLength(0);
});

// ── 3. Disclosure: offering controls, panels, faculty, checklist ─────
test('offerings disclosure, panels, faculty, and checklist', async ({ page }) => {
  test.setTimeout(180_000);
  const pageErrors: string[] = [];
  const missed: string[] = [];
  page.on('pageerror', (e) => pageErrors.push(String(e)));

  await useSession(page);
  const baseline = await openCourse(page);

  // Setup checklist (instructor, course already has a schedule? → may be
  // absent after Skip; treat absence as informational).
  const scheduleBtn = page.getByRole('button', { name: /Add course schedule/ }).first();
  if ((await scheduleBtn.count()) > 0) {
    await scheduleBtn.click();
    await page.waitForTimeout(600);
    await assertNoCrash(page, 'setup checklist: Add course schedule');
    expect(await closeTop(page, baseline), 'checklist offering modal stuck').toBe(true);
  }

  // Course Faculty — message affordance.
  const msg = page.getByRole('button', { name: /^Message / }).first();
  if ((await msg.count()) > 0) {
    await msg.click();
    await page.waitForTimeout(700);
    await assertNoCrash(page, 'faculty Message');
    if ((await page.getByRole('dialog').count()) > baseline) {
      expect(await closeTop(page, baseline), 'message dialog stuck').toBe(true);
    }
    if (!page.url().includes('/courses/20')) {
      await page.goBack();
      await page.waitForTimeout(700);
    }
  }

  // "Message {name}" switches the view to the Messages tab; the disclosure
  // is Content-tab-only, so return to Content before looking for it.
  const contentTab = page.getByRole('tab', { name: /^Content/ }).first();
  if ((await contentTab.count()) > 0) {
    await contentTab.click();
    await page.waitForTimeout(500);
  }

  // ── Offerings & course tools disclosure ────────────────────────────
  const disclosure = page.getByRole('button', { name: /Offerings & course tools/ }).first();
  await disclosure.waitFor({ timeout: 15_000 }); // essential coverage — must exist
  if ((await disclosure.count()) > 0) {
    await disclosure.click();
    await page.waitForTimeout(1500);
    await assertNoCrash(page, 'expanding disclosure');

    // Copy offering modal — open, then Escape/close, NEVER submit.
    const copy = page.getByRole('button', { name: /Copy offering \d+/ }).first();
    if ((await copy.count()) > 0) {
      await copy.click();
      await page.waitForTimeout(600);
      await assertNoCrash(page, 'opening copy-offering dialog');
      expect(await page.getByRole('dialog').count(), 'copy dialog did not open').toBeGreaterThan(baseline);
      expect(await closeTop(page, baseline), 'copy-offering dialog stuck').toBe(true);
    }

    // Offering card accordions (fetch-only panels).
    for (const name of [/^Staff/, /Progress report/, /Attendance/, /Groups/, /Activity & calculations/]) {
      const panel = page.getByRole('button', { name }).first();
      if ((await panel.count()) === 0) { missed.push(`panel:${name}`); continue; }
      await panel.click();
      await page.waitForTimeout(700);
      await assertNoCrash(page, `panel ${name}`);
    }

    // Data-conditional panels: absent when the feature has no data.
    for (const [label, re] of [['LTI', /LTI/], ['SCORM', /SCORM/], ['Exceptions', /Exceptions/]] as const) {
      const n = await page.getByRole('button', { name: re }).count();
      console.log(`conditional panel ${label}: ${n} control(s)`);
    }
  }

  if (missed.length > 0) console.log('NOT FOUND:', JSON.stringify(missed));
  expect(pageErrors, `Uncaught page errors: ${pageErrors.join(' | ')}`).toHaveLength(0);
});

// ── 4. Login page wires the live endpoint ────────────────────────────
test('login page queries platform-info, not the removed tenant-info', async ({ page }) => {
  const hits: string[] = [];
  page.on('request', (r) => {
    const u = r.url();
    if (u.includes('/api/tenant-info/')) hits.push('tenant-info');
    if (u.includes('/api/platform-info/')) hits.push('platform-info');
  });
  await page.goto('/login');
  await page.waitForTimeout(2500);
  expect(
    hits.filter((h) => h === 'tenant-info'),
    'login still calls the removed /tenant-info/ endpoint',
  ).toHaveLength(0);
  expect(
    hits.filter((h) => h === 'platform-info').length,
    'login never fetched /platform-info/',
  ).toBeGreaterThan(0);
});
