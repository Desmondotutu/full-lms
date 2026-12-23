import { test as base, expect, type Route } from '@playwright/test';
import http from 'node:http';

/**
 * Shared fixtures inherited by every spec.
 *
 * - Pins the UI language to English so labels match assertions regardless of
 *   the signed-in user's saved preference.
 * - Marks the onboarding tour as already seen for every user id, so the modal
 *   never intercepts pointer events in tests.
 *
 * Both run as automatic fixtures, so specs get them by importing `test` from
 * this module instead of `@playwright/test`.
 */

/**
 * Opt-in local proxy for sandboxes whose browser cannot reach the host's
 * loopback (E2E_LOCAL_PROXY=1): requests to the E2E stack's own hosts are
 * fetched by Node — which can reach 127.0.0.1/::1 — and fulfilled into the
 * page, preserving method, headers (including the original Host, so CSRF
 * and allowed-host checks see test.localhost), cookies and status. Off by
 * default; CI and normal dev runs talk to the servers directly.
 */
const LOCAL_HOSTS = new Set(['localhost', 'test.localhost', '127.0.0.1', '::1']);

function fetchLocal(
  targetHost: string,
  port: number,
  path: string,
  method: string,
  headers: Record<string, string>,
  body: Buffer | null,
): Promise<{ status: number; headers: http.IncomingHttpHeaders; body: Buffer }> {
  return new Promise((resolve, reject) => {
    const req = http.request(
      { host: targetHost, port, path, method, headers },
      (res) => {
        const chunks: Buffer[] = [];
        res.on('data', (c) => chunks.push(c as Buffer));
        res.on('end', () =>
          resolve({
            status: res.statusCode ?? 502,
            headers: res.headers,
            body: Buffer.concat(chunks),
          }),
        );
      },
    );
    req.on('error', reject);
    if (body && body.length > 0) req.write(body);
    req.end();
  });
}

async function proxyLocalRoute(route: Route) {
  const request = route.request();
  const url = new URL(request.url());
  if (!LOCAL_HOSTS.has(url.hostname) && !url.hostname.endsWith('.localhost')) {
    await route.continue();
    return;
  }
  const port = Number(url.port || (url.protocol === 'https:' ? 443 : 80));
  const headers: Record<string, string> = { ...request.headers() };
  // Keep the original Host so host-sensitive handling matches a direct hit.
  headers.host = url.host;
  delete headers['accept-encoding'];
  delete headers.connection;
  delete headers['content-length'];
  const body = request.postDataBuffer();
  if (body && body.length > 0) headers['content-length'] = String(body.length);

  let lastError: unknown;
  // vite preview binds ::1 where localhost resolves IPv6-first, uvicorn
  // binds 127.0.0.1 — try both loopbacks.
  for (const targetHost of ['127.0.0.1', '::1']) {
    try {
      const res = await fetchLocal(
        targetHost,
        port,
        url.pathname + url.search,
        request.method(),
        headers,
        body,
      );
      const responseHeaders: Record<string, string> = {};
      for (const [name, value] of Object.entries(res.headers)) {
        if (value === undefined) continue;
        if (['connection', 'transfer-encoding', 'content-length', 'keep-alive'].includes(name)) {
          continue;
        }
        responseHeaders[name] = Array.isArray(value) ? value.join('\n') : value;
      }
      await route.fulfill({
        status: res.status,
        headers: responseHeaders,
        body: res.body,
      });
      return;
    } catch (e) {
      lastError = e;
    }
  }
  throw lastError instanceof Error ? lastError : new Error(String(lastError));
}

export const test = base.extend({
  page: async ({ page }, use) => {
    if (process.env.E2E_LOCAL_PROXY === '1') {
      await page.route('**/*', proxyLocalRoute);
      // Service-worker script fetches bypass page.route, so in a browser
      // that cannot reach loopback the registration in main.tsx fails with
      // a console error ("An unknown error occurred when fetching the
      // script") that no spec should have to absorb. Stub registration in
      // proxy mode only; direct runs register the real /sw.js.
      await page.addInitScript(() => {
        if ('serviceWorker' in navigator) {
          const registration = Promise.resolve({});
          Object.defineProperty(navigator.serviceWorker, 'register', {
            value: () => registration,
          });
          Object.defineProperty(navigator.serviceWorker, 'ready', {
            value: registration,
          });
        }
      });
    }
    await page.addInitScript(() => {
      try {
        window.localStorage.setItem('aviato-lang', 'en');
      } catch {
        // ignore
      }
      // Pretend the onboarding tour has already been seen for any user id.
      const origGet = Storage.prototype.getItem;
      Storage.prototype.getItem = function (key: string) {
        if (typeof key === 'string' && key.startsWith('aviato.onboarding.seen.')) {
          return '1';
        }
        return origGet.call(this, key);
      };
    });
    await use(page);
  },
});

export { expect };
