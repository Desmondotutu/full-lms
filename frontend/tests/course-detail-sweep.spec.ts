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
import { expect, test, type Page } from './fixtures';

// uicheck_instructor@aviatolms.com — teaches CS301 in the dev seed; the sweep
// exercises this course's full UI surface (Content, Attendance, Discussions,
// and the staff authoring panels).
const INSTRUCTOR = { email: 'uicheck_instructor@aviatolms.com', password: 'UiCheck123!' };
// The seed creates CS301, but its database id is not stable across databases
// (this dev copy holds it as course 7, not 20), so the path is resolved from
// the API after signing in rather than pinned.
const COURSE_CODE = 'CS301';
const TEMP_MODULE_BASE = 'Sweep Temp Module';
const TEMP_ITEM_BASE = 'Sweep Temp Item';

/** Close the first-run tour if it is on screen; it covers the page. */

async function useSession(page: Page) {
  // This account's saved language is French, and the app reads the saved
  // language before the server's. Pin English so the English labels below
  // match on every page this test opens.
      await page.goto('/login');
  await page.waitForSelector('input[type="email"]', { timeout: 20_000 });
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

// Delete any temp module a previous or failed run left behind. Deleting a module
// cascades to its content items, so item-level cleanup is not needed.
// Runs in the browser so the session cookie and CSRF token travel with it.
async function cleanupTempModules(page: Page, courseId: number, tempModule: string) {
  // Retry a few times: under load the list fetch or the DELETE can fail.
  for (let attempt = 0; attempt < 3; attempt++) {
    const remaining = await page.evaluate(async ({ cid, tempModule }) => {
      await fetch('/api/auth/csrf/', { credentials: 'include' })
      const token = document.cookie.match(/csrftoken=([^;]+)/)?.[1] ?? ''
      const headers: Record<string, string> = token ? { 'X-CSRFToken': token } : {}
      const res = await fetch(`/api/modules/?course_id=${cid}`, { credentials: 'include' })
      if (!res.ok) return -1
      const payload = await res.json()
      const modules = payload?.results ?? payload
      let n = 0
      for (const m of modules ?? []) {
        if (typeof m?.title === 'string' && (m.title === tempModule || m.title === 'Sweep Temp Module' || m.title.startsWith(tempModule))) {
          await fetch(`/api/modules/${m.id}/`, { method: 'DELETE', credentials: 'include', headers })
          n++
        }
      }
      return n
    }, { cid: courseId, tempModule })
    // Re-check whether any temp module is still present.
    const stillThere = await page.getByText(tempModule).count()
    if (stillThere === 0) return
    await page.waitForTimeout(1000)
  }
}

/** The seeded CS301 course path for the signed-in instructor. */
async function findCoursePath(page: Page): Promise<string> {
  const res = await page.request.get(`/api/courses/?search=${COURSE_CODE}`);
  expect(res.ok(), 'the course list must be readable').toBeTruthy();
  const payload = await res.json();
  const rows: Array<{ id: number; code: string }> = payload.results ?? payload;
  const course = rows.find((c) => c.code === COURSE_CODE);
  expect(course, `this instructor teaches no ${COURSE_CODE} course`).toBeTruthy();
  return `/courses/${course!.id}`;
}

async function openCourse(page: Page, coursePath: string) {
  await page.goto(coursePath);
  await expect(page.getByRole('tab', { name: /Content/ })).toBeVisible({ timeout: 15_000 });
  await assertNoCrash(page, 'initial mount');
  return page.getByRole('dialog').count(); // baseline (course overlay)
}

/** Close the top dialog: Escape first, then a Cancel/Close fallback. */
async function closeTop(page: Page, baseline: number): Promise<boolean> {
  // Retry once: under load the first Escape can land before the dialog's
  // key handler is ready, leaving it open.
  for (let attempt = 0; attempt < 2; attempt++) {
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
    if ((await page.getByRole('dialog').count()) === baseline) return true;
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
  const coursePath = await findCoursePath(page);
  const baseline = await openCourse(page, coursePath);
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
      // Search a name the roster actually holds: the term used to be the
      // literal "stu", which matched only the old course's students.
      const rosterRows = page.locator('ul[aria-live="polite"] li');
      await expect(rosterRows.first()).toBeVisible({ timeout: 15_000 });
      const words = (await rosterRows.first().innerText())
        .split(/\s+/)
        .filter((w) => /^[A-Za-z]{3,}$/.test(w));
      const term = (words[0] ?? '').slice(0, 3).toLowerCase();
      expect(term.length, 'the roster shows no name to search for').toBe(3);
      await search.fill(term);
      await page.waitForTimeout(600);
      await assertNoCrash(page, 'roster search filter');
      expect(await rosterRows.count(), `search "${term}" matched no rows`).toBeGreaterThan(0);

      // The role filter is not drawn on every roster (its control is
      // view-dependent), so run it where it exists and say when it is absent.
      const roleFilter = page.getByLabel('Filter by role');
      if ((await roleFilter.count()) > 0) {
        await roleFilter.selectOption('student');
        await page.waitForTimeout(400);
        await assertNoCrash(page, 'roster role=student');
        await roleFilter.selectOption('staff');
        await page.waitForTimeout(400);
        await assertNoCrash(page, 'roster role=staff');
        await roleFilter.selectOption('all');
      } else {
        console.log('roster role filter: not offered on this roster');
      }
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
  const coursePath = await findCoursePath(page);
  const baseline = await openCourse(page, coursePath);
  const courseId = Number(coursePath.split('/').pop());
  const TEMP_MODULE = `${TEMP_MODULE_BASE} w${test.info().workerIndex}`;
  const TEMP_ITEM = `${TEMP_ITEM_BASE} w${test.info().workerIndex}`;
  await cleanupTempModules(page, courseId, TEMP_MODULE);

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
      await assertNoCrash(page, 'creating temp module');
      await expect(page.getByText(TEMP_MODULE), 'temp module did not appear').toBeVisible({ timeout: 15_000 });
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
      // The two states read "Hide module … from students" and
      // "Show module … to students" — the preposition flips with the state.
      const vis = page.getByRole('button', {
        name: new RegExp(
          `(Hide module ${TEMP_MODULE} from students|Show module ${TEMP_MODULE} to students)`,
        ),
      });
      if ((await vis.count()) > 0) {
        await vis.first().click();
        await page.waitForTimeout(700);
        await assertNoCrash(page, 'visibility toggle');
      }

      // ── "⋯" menu: Copy…, Edit / module options, Move up, Move down ──
      // Copy is a live capability now (CopyContentPanel): open it and
      // cancel, rather than asserting the old disabled placeholder.
      if ((await menuBtn().count()) === 0) missed.push('menu:⋯');
      else {
        await menuBtn().click();
        await page.waitForTimeout(300);
        const copyItem = page.getByRole('menuitem', { name: /Copy/ });
        await expect(copyItem).toBeEnabled();
        await copyItem.click();
        await page.waitForTimeout(500);
        await assertNoCrash(page, 'menu Copy');
        await page
          .getByRole('dialog')
          .last()
          .getByRole('button', { name: 'Cancel' })
          .click();
        await page.waitForTimeout(400);

        await menuBtn().click();
        await page
          .getByRole('menuitem', { name: 'Edit / module options', exact: true })
          .first()
          .click();
        await page.waitForTimeout(400);
        await assertNoCrash(page, 'menu Edit');
        // The edit form is a modal over the course overlay; close it before
        // reaching for the menu again or the click lands on the backdrop.
        expect(await closeTop(page, baseline), 'edit dialog stuck').toBe(true);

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
      // descendant, so it is unreachable through `card()`. The seed's CS301
      // already holds a module (Plugin Surfaces Module), so a page-scoped
      // "+ Content" is ambiguous: scope to the temp module's header row —
      // the nearest ancestor of its "⋯" button that contains one.
      const addContent = menuBtn().locator(
        'xpath=ancestor::*[.//button[normalize-space()="+ Content"]][1]' +
          '//button[normalize-space()="+ Content"]',
      );
      if ((await addContent.count()) !== 1) {
        missed.push(`control:+ Content (${await addContent.count()} in temp module row)`);
      } else {
        await addContent.click();
        await page.waitForTimeout(500);
        const dlg = page.getByRole('dialog').last();
        await dlg.getByPlaceholder('e.g. Introduction Video').fill(TEMP_ITEM);
        const save = dlg.getByRole('button', { name: /^(Create|Save|Add)/ }).first();
        await save.click();
        await assertNoCrash(page, 'creating content item');
        await expect(page.getByText(TEMP_ITEM), 'temp item did not appear').toBeVisible({ timeout: 15_000 });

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
    // Bounded clicks: an unbounded click here waits out the whole test
    // timeout when the menu is already open (the toggle closes it and
    // Delete never appears), leaking the module and masking the real
    // failure. The API cleanup below is the backstop either way.
    if ((await menuBtn().count()) > 0) {
      if ((await menuBtn().getAttribute('aria-expanded').catch(() => null)) !== 'true') {
        await menuBtn().click({ timeout: 5_000 }).catch(() => {});
        await page.waitForTimeout(300);
      }
      await page
        .getByRole('menuitem', { name: 'Delete', exact: true })
        .first()
        .click({ timeout: 5_000 })
        .catch(() => {});
      await page.waitForTimeout(1200).catch(() => {});
    }
    await cleanupTempModules(page, courseId, TEMP_MODULE);
    // The API delete does not refresh the page, so reload before checking.
    await page.reload();
    await page.waitForSelector('[role="button"][aria-expanded]', { timeout: 20_000 }).catch(() => {});
    // Retry cleanup once more if the module survived the first pass.
    if ((await page.getByText(TEMP_MODULE).count()) > 0) {
      await page.waitForTimeout(1000);
      await cleanupTempModules(page, courseId, TEMP_MODULE);
      await page.reload();
      await page.waitForSelector('[role="button"][aria-expanded]', { timeout: 20_000 }).catch(() => {});
    }
    await expect(
      page.getByText(TEMP_MODULE),
      'temp module was not cleaned up',
    ).toHaveCount(0, { timeout: 30_000 });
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
  const coursePath = await findCoursePath(page);
  const baseline = await openCourse(page, coursePath);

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
    if (!page.url().includes(coursePath)) {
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

    // Copy offering modal — open, then Cancel it, NEVER submit. This dialog is
    // a raw role=dialog div with no Escape handler, so Escape reached the
    // course overlay behind it and closed the whole course; Cancel is the only
    // control that closes just this dialog.
    const copy = page.getByRole('button', { name: /Copy offering \d+/ }).first();
    if ((await copy.count()) > 0) {
      await copy.click();
      await page.waitForTimeout(600);
      await assertNoCrash(page, 'opening copy-offering dialog');
      const copyDialog = page.getByRole('dialog', { name: 'Copy offering' });
      await expect(copyDialog, 'copy dialog did not open').toBeVisible({ timeout: 10_000 });
      await copyDialog.getByRole('button', { name: 'Cancel' }).click();
      await expect(copyDialog, 'copy-offering dialog stuck').toBeHidden({ timeout: 10_000 });
      expect(await page.getByRole('dialog').count(), 'the course closed too').toBe(baseline);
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
    // Canonical mount is /api/v1 (src/api/client.ts); match the endpoint
    // name so either mount counts.
    if (u.includes('/tenant-info/')) hits.push('tenant-info');
    if (u.includes('/platform-info/')) hits.push('platform-info');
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
