import axios from 'axios';

// Canonical API mount (P3 item 3): /api/v1. The unversioned /api mount is a
// deprecated alias kept for absolute links elsewhere; new calls go through
// this client and therefore land on v1. Override with VITE_API_BASE_URL
// (e.g. an absolute origin) when the API is not same-origin.
export const API_BASE_URL: string =
  import.meta.env.VITE_API_BASE_URL || '/api/v1';

const apiClient = axios.create({
  baseURL: API_BASE_URL,
  headers: { 'Content-Type': 'application/json' },
  xsrfCookieName: 'csrftoken',
  xsrfHeaderName: 'X-CSRFToken',
  withCredentials: true,
});

/**
 * Make a server-returned API path relative to the base URL.
 *
 * DRF pagination `next` links (and any absolute `/api/...` path a caller
 * hands us) already carry the mount prefix; passing them through axios
 * with a baseURL would produce `/api/v1/api/v1/...`. Strip whichever
 * mount prefix is present — canonical, deprecated alias, or the bare
 * `/v1/...` left behind by callers that strip `/api` themselves
 * (api/admin.ts adminListAll) — so the base is applied exactly once.
 */
function normalizeApiPath(url: string): string {
  for (const prefix of [API_BASE_URL, '/api/v1', '/api', '/v1']) {
    if (url === prefix) return '/';
    if (url.startsWith(`${prefix}/`)) return url.slice(prefix.length);
  }
  return url;
}

// Fetch a CSRF token before the first POST request.
// The Vite proxy forwards this to Django which sets the cookie.
apiClient.interceptors.request.use(async (config) => {
  if (config.url) {
    config.url = normalizeApiPath(config.url);
  }
  if (config.data instanceof FormData) {
    delete config.headers['Content-Type'];
  }
  if (config.method === 'post' || config.method === 'put' || config.method === 'patch' || config.method === 'delete') {
    await ensureCsrf();
  }
  return config;
});

let csrfPromise: Promise<void> | null = null;
function ensureCsrf(): Promise<void> {
  if (!csrfPromise) {
    csrfPromise = apiClient.get('/auth/csrf/').then(() => {
      // Reset after 30s so we re-fetch periodically
      setTimeout(() => { csrfPromise = null; }, 30_000);
    }).catch(() => {
      csrfPromise = null;
    });
  }
  return csrfPromise;
}

apiClient.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error.response?.status === 403) {
      // Re-fetch CSRF on 403 and retry once
      csrfPromise = null;
      const config = error.config;
      if (!config._retried) {
        config._retried = true;
        return ensureCsrf().then(() => apiClient(config));
      }
    }
    return Promise.reject(error);
  },
);

export default apiClient;
