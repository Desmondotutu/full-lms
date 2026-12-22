/* UTOP / AviatoLMS service worker — PWA offline shell + Web Push.
 *
 * One worker, two jobs (P1 push + P3 item 11 PWA): a second registration
 * would fight this one for the '/' scope, so push display/click routing
 * lives here alongside the caches.
 *
 * Caching policy:
 *  - App shell + static assets: precached shell, stale-while-revalidate
 *    for hashed bundles/icons so the app opens offline.
 *  - Navigations: network-first, cached shell as the offline fallback.
 *  - API: network-first. Only the anonymous public catalogue is cached
 *    (it is public data by design); authenticated API responses are NEVER
 *    cached — they carry grades/rosters and must not outlive the session
 *    on a shared device. Offline API calls answer 503 JSON instead of
 *    hanging or serving stale private data.
 */
const VERSION = 'v1';
const SHELL_CACHE = `utop-shell-${VERSION}`;
const RUNTIME_CACHE = `utop-runtime-${VERSION}`;
const SHELL_URLS = [
  '/',
  '/catalog',
  '/manifest.webmanifest',
  '/favicon.svg',
  '/icons/icon-192.png',
  '/icons/icon-512.png',
  '/icons/icon-maskable-512.png',
  '/icons/apple-touch-icon.png',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches
      .open(SHELL_CACHE)
      // Tolerant precache: one missing asset must not block install
      // (push must keep working even if an icon 404s in some deploy).
      .then((cache) =>
        Promise.allSettled(SHELL_URLS.map((url) => cache.add(url))),
      )
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key !== SHELL_CACHE && key !== RUNTIME_CACHE)
            .map((key) => caches.delete(key)),
        ),
      )
      .then(() => self.clients.claim()),
  );
});

function isStaticAsset(url) {
  return (
    url.pathname.startsWith('/static/') ||
    url.pathname.startsWith('/assets/') ||
    url.pathname.startsWith('/icons/') ||
    /\.(?:js|css|woff2?|png|jpe?g|svg|webp|ico)$/.test(url.pathname)
  );
}

self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  // API: network-first; cache fallback for the public catalogue only.
  if (url.pathname.startsWith('/api/')) {
    const cacheable = url.pathname.startsWith('/api/public-catalog/');
    event.respondWith(
      fetch(request)
        .then((response) => {
          if (cacheable && response.ok) {
            const copy = response.clone();
            caches.open(RUNTIME_CACHE).then((cache) => cache.put(request, copy));
          }
          return response;
        })
        .catch(async () => {
          if (cacheable) {
            const cached = await caches.match(request);
            if (cached) return cached;
          }
          return new Response(
            JSON.stringify({ detail: 'You are offline. Reconnect and try again.' }),
            { status: 503, headers: { 'Content-Type': 'application/json' } },
          );
        }),
    );
    return;
  }

  // Navigations: network-first so a deploy is picked up immediately;
  // the precached shell boots the SPA offline (client routing takes over).
  if (request.mode === 'navigate') {
    event.respondWith(
      fetch(request)
        .then((response) => {
          const copy = response.clone();
          caches.open(SHELL_CACHE).then((cache) => cache.put('/', copy));
          return response;
        })
        .catch(async () => {
          const cached =
            (await caches.match(request)) || (await caches.match('/'));
          return (
            cached ||
            new Response('Offline', { status: 503, statusText: 'Offline' })
          );
        }),
    );
    return;
  }

  // Static assets: stale-while-revalidate (hashed names make staleness safe).
  if (isStaticAsset(url)) {
    event.respondWith(
      caches.match(request).then((cached) => {
        const network = fetch(request)
          .then((response) => {
            if (response.ok) {
              const copy = response.clone();
              caches
                .open(RUNTIME_CACHE)
                .then((cache) => cache.put(request, copy));
            }
            return response;
          })
          .catch(() => cached);
        return cached || network;
      }),
    );
  }
});

/* ── Web Push (P1 item 12) ─────────────────────────────────────────────── */

self.addEventListener('push', (event) => {
  let payload = {};
  try {
    payload = event.data ? event.data.json() : {};
  } catch (e) {
    payload = { title: 'UTOP', body: event.data ? event.data.text() : '' };
  }
  const title = payload.title || 'UTOP notification';
  const options = {
    body: payload.body || '',
    icon: '/icons/icon-192.png',
    badge: '/icons/icon-192.png',
    data: { link_url: payload.link_url || '/notifications' },
    tag: payload.notification_type || undefined,
  };
  event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const target = (event.notification.data && event.notification.data.link_url) || '/notifications';
  event.waitUntil(
    self.clients
      .matchAll({ type: 'window', includeUncontrolled: true })
      .then((clients) => {
        for (const client of clients) {
          if ('focus' in client) {
            client.navigate(target);
            return client.focus();
          }
        }
        return self.clients.openWindow(target);
      }),
  );
});
