/**
 * Proves the run uses the production build, not the Vite dev server.
 *
 * Every other spec passes against either build, so a config change that
 * pointed the suite at the dev server would test code that never ships and
 * still look green. This spec fails on the dev server: it serves the page from
 * `/src/main.tsx` with `/@vite/client` injected, while the production build
 * serves hashed files from `/assets/`.
 */
import { expect, test } from './fixtures';
import { BASE } from './support';

test('the page is a hashed production bundle, not the Vite dev server', async ({ page }) => {
  await page.goto(`${BASE}/login`);

  const html = await page.evaluate(() =>
    fetch('/', { credentials: 'include' }).then((response) => response.text()),
  );

  expect(
    html,
    'The page came from the Vite dev server. Run `npm run test:e2e`, which builds and serves the production bundle.',
  ).not.toContain('/@vite/client');
  expect(html, 'The page loads sources from /src/, which only the dev server does.').not.toMatch(/\/src\/.+\.tsx/);

  const scripts = await page.evaluate(() =>
    Array.from(document.querySelectorAll('script[src]')).map((script) => script.getAttribute('src') ?? ''),
  );
  expect(scripts.length, 'The page loads no script at all.').toBeGreaterThan(0);
  expect(
    scripts.some((src) => /^\/assets\/.+-[\w-]+\.js$/.test(src)),
    `No hashed bundle in the page scripts: ${scripts.join(', ')}`,
  ).toBe(true);

  // Resource timing lists every module the page fetched. The dev server adds
  // /@vite/ and /@fs/ entries for its own client and untransformed sources.
  const resources = await page.evaluate(() =>
    performance.getEntriesByType('resource').map((entry) => entry.name),
  );
  const devOnly = resources.filter(
    (name) => name.includes('/@vite/') || name.includes('/@fs/') || name.includes('/src/'),
  );
  expect(devOnly, `The page loaded dev-server modules: ${devOnly.join(', ')}`).toEqual([]);
});
