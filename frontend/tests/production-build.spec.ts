/**
 * Proves the run uses the production build, not the Vite dev server.
 *
 * Every other spec passes against either build, so a config change that
 * pointed the suite at the dev server would test code that never ships and
 * still look green. The dev server serves index.html with `/@vite/client`
 * injected and a `/src/main.tsx` entry; the production build serves hashed
 * files from `/assets/`.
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
  expect(html, 'The page has no hashed bundle from /assets/.').toMatch(
    /<script[^>]+src="\/assets\/[\w-]+-[\w-]+\.js"/,
  );
});
