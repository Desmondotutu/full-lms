/**
 * Accessibility audit of the running dev stack with axe-core (WCAG 2.1 A + AA).
 *
 * Audits the login page, then the dashboard, course catalogue and one course
 * page for each role. A serious or critical violation fails the test; the full
 * list, including minor findings, is written to `a11y-report.json`.
 */
import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from './fixtures';
import { writeFileSync } from 'node:fs';
import { BASE, ROLES, login, resolveCoursePath } from './support';

type Finding = {
  page: string;
  role: string;
  impact: string | null;
  id: string;
  help: string;
  target: string;
};

const findings: Finding[] = [];

/** Audit the current page. Return its serious and critical findings as text. */
async function audit(page: Page, role: string, label: string): Promise<string[]> {
  const { violations } = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
    .analyze();

  for (const v of violations) {
    for (const node of v.nodes) {
      findings.push({
        page: label,
        role,
        impact: v.impact ?? null,
        id: v.id,
        help: v.help,
        target: node.target.join(' '),
      });
    }
  }

  return violations
    .filter((v) => v.impact === 'serious' || v.impact === 'critical')
    .map((v) => `${label}: [${v.impact}] ${v.id} — ${v.help}`);
}

test.afterAll(() => {
  writeFileSync('a11y-report.json', JSON.stringify(findings, null, 2));
});

test('login page has no serious or critical axe violations', async ({ page }) => {
  await page.goto(`${BASE}/login`);
  await page.waitForLoadState('networkidle');
  // Wait for auth to resolve and the sign-in form to render, so axe audits the
  // real page instead of the loading state.
  await page.getByRole('button', { name: 'Sign in', exact: true }).waitFor({ state: 'visible', timeout: 10_000 });
  expect(await audit(page, 'anonymous', 'login'), 'login violations').toEqual([]);
});

for (const [name, role] of Object.entries(ROLES)) {
  test(`${name} pages have no serious or critical axe violations`, async ({ page }) => {
    test.setTimeout(120_000);
    await login(page, role);
    const coursePath = await resolveCoursePath(page, role, BASE);

    const pages = [
      { label: 'dashboard', path: '/' },
      { label: 'courses', path: '/courses' },
      { label: 'course', path: coursePath },
    ];
    const problems: string[] = [];
    for (const entry of pages) {
      await page.goto(`${BASE}${entry.path}`, { waitUntil: 'networkidle' });
      // Panels that load after the network settles still need a moment.
      await page.waitForTimeout(800);
      problems.push(...(await audit(page, name, entry.label)));
    }

    expect(problems, `${name} violations`).toEqual([]);
  });
}
