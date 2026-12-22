import axios from 'axios';

const apiClient = axios.create({
  baseURL: '/api',
  headers: { 'Content-Type': 'application/json' },
  xsrfCookieName: 'csrftoken',
  xsrfHeaderName: 'X-CSRFToken',
  withCredentials: true,
});

// Fetch a CSRF token before the first POST request.
// The Vite proxy forwards this to Django which sets the cookie.
apiClient.interceptors.request.use(async (config) => {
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
