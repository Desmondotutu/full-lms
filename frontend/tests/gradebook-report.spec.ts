/**
 * Gradebook Report tab.
 *
 * A student sees their own report. Staff see a roster and can open one
 * student's report. These tests compare the page with the report API, so a
 * missing or misplaced field on the tab fails here.
 */
import { expect, test, type Page } from './fixtures';
import { BASE, login } from './support';

// student2, not student1: student1 is a TA in CS201 (his only member
// course — the certificate seed completes his other enrollments), so the
// report endpoint returns the staff roster for him. student2 holds an
// active learner seat and gets a student report.
const STUDENT = { email: 'student2@aviato.test', password: 'student123' };
// The UI-check instructor teaches a seeded offering with an active learner.
const STAFF = {
  email: 'uicheck_instructor@aviatolms.com',
  password: 'UiCheck123!',
};
const CRASH = 'Something went wrong';

interface ReportNode {
  kind: 'item' | 'category';
  id: number;
  name: string;
  percentage: number | null;
  children?: ReportNode[];
}

interface StudentReport {
  student: number;
  total: number;
  letter_grade: string | null;
  grade_point: string | null;
  grading_scale_name: string | null;
  breakdown: ReportNode[];
}

interface RosterRow {
  student: number;
  student_name: string;
  total: number;
  letter_grade: string | null;
  grade_point: string | null;
  grading_scale_name: string | null;
}

interface StaffRoster {
  students: RosterRow[];
}

type Report = StudentReport | StaffRoster;

function isRoster(report: Report): report is StaffRoster {
  return Array.isArray((report as StaffRoster).students);
}

function shown(value: string | null): string {
  return value ?? '—';
}

/** Fetch a report in the page, so the session cookie and host match the UI. */
async function fetchReport(
  page: Page,
  offeringId: number,
  studentId?: number,
): Promise<Report> {
  const { status, data } = await page.evaluate(
    async ({ offeringId, studentId }) => {
      const query = studentId === undefined ? '' : `?student_id=${studentId}`;
      const res = await fetch(
        `/api/offerings/${offeringId}/gradebook/report/${query}`,
        { credentials: 'include' },
      );
      return { status: res.status, data: await res.json().catch(() => null) };
    },
    { offeringId, studentId },
  );
  expect(status, 'report request failed').toBe(200);
  return data as Report;
}

/** Offering ids from the page's own selector, in display order. */
async function offeringIds(page: Page): Promise<number[]> {
  const select = page.locator('#main-content select').first();
  const options = select.locator('option');
  // One offering is auto-selected; the placeholder is always option one.
  await expect
    .poll(async () => options.count(), { timeout: 20_000 })
    .toBeGreaterThan(1);
  return options.evaluateAll((rows) =>
    rows
      .map((row) => (row as HTMLOptionElement).value)
      .filter((value) => value !== '')
      .map(Number),
  );
}

async function chooseOffering(page: Page, offeringId: number): Promise<void> {
  const select = page.locator('#main-content select').first();
  if ((await select.inputValue()) !== String(offeringId)) {
    await select.selectOption(String(offeringId));
  }
  await expect(select).toHaveValue(String(offeringId));
}

/** The value div directly below a summary label ("Total", "Letter Grade", ...). */
function summaryValue(page: Page, heading: string, label: string) {
  const report = page.getByRole('heading', { name: heading }).locator('..');
  return report
    .getByText(label, { exact: true })
    .locator('xpath=following-sibling::div[1]');
}

async function expectSummary(
  page: Page,
  heading: string,
  report: StudentReport,
): Promise<void> {
  await expect(
    page.getByRole('heading', { name: heading }),
  ).toBeVisible();
  await expect(summaryValue(page, heading, 'Total')).toHaveText(
    `${Number(report.total).toFixed(2)}%`,
  );
  await expect(summaryValue(page, heading, 'Letter Grade')).toHaveText(
    shown(report.letter_grade),
  );
  await expect(summaryValue(page, heading, 'Grade Point')).toHaveText(
    shown(report.grade_point),
  );
  await expect(summaryValue(page, heading, 'Grading Scale')).toHaveText(
    shown(report.grading_scale_name),
  );
}

/** An offering with graded items if one exists, else the first report. */
async function pickStudentReport(
  page: Page,
): Promise<{ offeringId: number; report: StudentReport }> {
  let fallback: { offeringId: number; report: StudentReport } | null = null;
  for (const offeringId of await offeringIds(page)) {
    const data = await fetchReport(page, offeringId);
    if (isRoster(data)) continue;
    if (data.breakdown.length > 0) return { offeringId, report: data };
    fallback ??= { offeringId, report: data };
  }
  if (!fallback) throw new Error('no offering returned a student report');
  return fallback;
}

/** An offering whose roster has active students if one exists, else the first. */
async function pickStaffRoster(
  page: Page,
): Promise<{ offeringId: number; roster: StaffRoster }> {
  let fallback: { offeringId: number; roster: StaffRoster } | null = null;
  for (const offeringId of await offeringIds(page)) {
    const data = await fetchReport(page, offeringId);
    if (!isRoster(data)) continue;
    if (data.students.length > 0) return { offeringId, roster: data };
    fallback ??= { offeringId, roster: data };
  }
  if (!fallback) throw new Error('no offering returned a staff roster');
  return fallback;
}

test('student sees their own report total, letter grade, grade point and scale', async ({
  page,
}) => {
  test.setTimeout(120_000);
  await login(page, STUDENT, BASE);
  await page.goto(`${BASE}/gradebook`, { waitUntil: 'networkidle' });

  const { offeringId, report } = await pickStudentReport(page);
  await chooseOffering(page, offeringId);

  await expectSummary(page, 'My Gradebook Report', report);
  await expect(page.getByText(CRASH)).toHaveCount(0);
});

test('staff roster shows grade values and opening a row shows that report', async ({
  page,
}) => {
  test.setTimeout(120_000);
  await login(page, STAFF, BASE);
  await page.goto(`${BASE}/gradebook`, { waitUntil: 'networkidle' });

  const { offeringId, roster } = await pickStaffRoster(page);
  expect(
    roster.students.length,
    'no active students in the staff roster — seed or enrol a learner first',
  ).toBeGreaterThan(0);
  await chooseOffering(page, offeringId);
  await page.getByRole('button', { name: 'Report', exact: true }).click();

  const table = page.locator('#main-content table');
  await expect(table).toBeVisible({ timeout: 20_000 });
  for (const label of [
    'Student',
    'Total',
    'Letter Grade',
    'Grade Point',
    'Grading Scale',
  ]) {
    await expect(table.getByRole('columnheader', { name: label })).toBeVisible();
  }

  const rows = table.locator('tbody tr');
  await expect(rows).toHaveCount(roster.students.length);
  for (const [index, student] of roster.students.entries()) {
    const cells = rows.nth(index).locator('td');
    await expect(cells.nth(0)).toHaveText(student.student_name);
    await expect(cells.nth(1)).toHaveText(
      `${Number(student.total).toFixed(2)}%`,
    );
    await expect(cells.nth(2)).toHaveText(shown(student.letter_grade));
    await expect(cells.nth(3)).toHaveText(shown(student.grade_point));
    await expect(cells.nth(4)).toHaveText(shown(student.grading_scale_name));
  }

  // Opening a row must show that student's own report, not another's.
  const first = roster.students[0];
  await rows.first().click();
  const heading = `${first.student_name} — Report`;
  const detail = await fetchReport(page, offeringId, first.student);
  expect(isRoster(detail), 'student_id returned a roster').toBe(false);
  await expectSummary(page, heading, detail as StudentReport);
  await expect(page.getByText(CRASH)).toHaveCount(0);
});
