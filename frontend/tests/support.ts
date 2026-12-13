/**
 * Shared helpers for the Playwright specs that run against the dev stack.
 */
import { type Page } from '@playwright/test';

export const BASE = 'http://test.localhost:3000';

/**
 * The origin a spec must use when it saves something. test.localhost is in
 * CSRF_TRUSTED_ORIGINS (see flexicash/settings.py and .env), so writes work
 * there too — but the smoke tests still run on this host by convention.
 */
export const WRITE_BASE = 'http://test.localhost:3000';

export type Role = {
  email: string;
  password: string;
  /** This role is not a course member, so its course page shows the no-access panel. */
  noAccess?: boolean;
  /** Prefer a course where this user is staff (instructor-type) rather than merely enrolled. */
  staff?: boolean;
};

export const ROLES: Record<string, Role> = {
  admin: { email: 'admin@aviato.test', password: 'admin123', noAccess: true },
  instructor: { email: 'instructor@aviato.test', password: 'instructor123', staff: true },
  student: { email: 'student1@aviato.test', password: 'student123' },
};

/** Sign in, then dismiss the first-run tour so it cannot cover the page. */
export async function login(page: Page, role: Role, base = BASE) {
  await page.goto(`${base}/login`);
  await page.waitForSelector('input[type="email"]', { timeout: 20_000 });
  await page.fill('input[type="email"]', role.email);
  await page.fill('input[type="password"]', role.password);
  await page.click('button[type="submit"]');
  await page.waitForURL((u) => !u.pathname.includes('/login'), { timeout: 20_000 });
  const skip = page.getByRole('button', { name: 'Skip' });
  if (await skip.isVisible().catch(() => false)) await skip.click();
}

/**
 * Resolve a course path this role may use, by code, so the id is not pinned
 * to one database's seed. Must be called after `login`. Picks:
 *  - noAccess roles: the first course the user is NOT a member of.
 *  - staff roles: the first course where viewer.is_staff is true.
 *  - otherwise: the first course where viewer.is_member is true.
 *
 * Uses in-browser fetch so hosts like test.localhost resolve via the browser
 * (Playwright's APIRequestContext uses Node DNS, which cannot resolve them).
 */
export async function resolveCoursePath(page: Page, role: Role, base = BASE): Promise<string> {
  return await page.evaluate(async ({ base, role }) => {
    const listRes = await fetch(`${base}/api/courses/`, { credentials: 'include' });
    const listPayload = await listRes.json().catch(() => ({} as any));
    const rows: Array<{ id: number }> = (listPayload && (listPayload.results ?? listPayload)) || [];
    for (const row of rows) {
      const detailRes = await fetch(`${base}/api/courses/${row.id}/`, { credentials: 'include' });
      if (!detailRes.ok) continue;
      const detail = await detailRes.json().catch(() => ({} as any));
      const viewer = (detail && detail.viewer) || {};
      let ok = false;
      if (role.noAccess) ok = !viewer.is_member;
      else if (role.staff) ok = !!viewer.is_staff;
      else ok = !!viewer.is_member;
      if (ok) return `/courses/${row.id}`;
    }
    if (rows.length > 0) return `/courses/${rows[0].id}`;
    throw new Error(`no course found for role ${role.email}`);
  }, { base, role });
}
