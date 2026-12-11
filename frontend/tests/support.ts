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
  coursePath: string;
  /** This role is not a course member, so its course page shows the no-access panel. */
  noAccess?: boolean;
};

export const ROLES: Record<string, Role> = {
  admin: {
    email: 'admin@aviato.test',
    password: 'admin123',
    coursePath: '/courses/4',
    noAccess: true,
  },
  instructor: { email: 'instructor@aviato.test', password: 'instructor123', coursePath: '/courses/4' },
  student: { email: 'student1@aviato.test', password: 'student123', coursePath: '/courses/8' },
};

/** Sign in, then dismiss the first-run tour so it cannot cover the page. */
export async function login(page: Page, role: Role, base = BASE) {
  await page.goto(`${base}/login`);
  await page.fill('input[type="email"]', role.email);
  await page.fill('input[type="password"]', role.password);
  await page.click('button[type="submit"]');
  await page.waitForURL((u) => !u.pathname.includes('/login'), { timeout: 20_000 });
  const skip = page.getByRole('button', { name: 'Skip' });
  if (await skip.isVisible().catch(() => false)) await skip.click();
}
