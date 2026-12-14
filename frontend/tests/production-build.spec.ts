/**
 * Proves the run uses the production build, not the Vite dev server.
 *
 * Every other spec passes against either build, so a config change that
 * pointed the suite at the dev server would test code that never ships and
 * still look green. The dev server serves index.html with `/@vite/client`
 * injected and a `/src/main.tsx` entry; the production build serves hashed
 * files from `/assets/`.
 */
import { readdirSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test } from './fixtures';
import { BASE } from './support';

const DIST_ASSETS = resolve(dirname(fileURLToPath(import.meta.url)), '..', 'dist-e2e', 'assets');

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

test('the built bundle ships no source maps and no dev-server paths', async ({ page, request }) => {
  await page.goto(`${BASE}/login`);

  const html = await page.evaluate(() =>
    fetch('/', { credentials: 'include' }).then((response) => response.text()),
  );
  const src = html.match(/<script[^>]+src="(\/assets\/[\w-]+-[\w-]+\.js)"/)?.[1];
  expect(src, 'The page has no hashed bundle to inspect.').toBeTruthy();

  const bundle = await (await request.get(src as string)).text();
  for (const leak of ['/@vite/client', '/@fs/', '@react-refresh', 'node_modules/.vite', 'sourceMappingURL']) {
    expect(bundle, `The shipped bundle contains the dev-only path ${leak}.`).not.toContain(leak);
  }

  const maps = readdirSync(DIST_ASSETS).filter((name) => name.endsWith('.map'));
  expect(maps, `dist-e2e ships source maps: ${maps.join(', ')}`).toEqual([]);
});
