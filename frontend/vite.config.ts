import { defineConfig, type ProxyOptions } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import path from 'path'

// One proxy table for both servers: `vite` (dev) and `vite preview` (E2E run
// against the production build). Playwright must see the same API routing as
// a developer does, or the specs test a different app than the one we ship.
const proxy: Record<string, ProxyOptions> = {
  '/api': {
    target: 'http://localhost:8000',
    changeOrigin: true,
    configure: (proxy) => {
      proxy.on('proxyReq', (proxyReq, req) => {
        // Preserve the Host (port swapped) so host-sensitive handling
        // and absolute URLs behave as they do in production.
        // e.g. test.localhost:3000 → test.localhost:8000
        const host = req.headers.host;
        if (host) {
          proxyReq.setHeader('Host', host.replace(':3000', ':8000'));
        }
      });
    },
  },
  // Dev-only: avatars and other media are served by Django in DEBUG.
  '/media': {
    target: 'http://localhost:8000',
    changeOrigin: true,
  },
  '/static': {
    target: 'http://localhost:8000',
    changeOrigin: true,
  },
  // The Version & Health panel fetches Django's observability endpoint
  // directly (fetch('/health/') in HealthPanel.tsx) — it lives outside
  // /api, so without this entry Vite answers with the SPA index.html and
  // the panel can only report "Overall status unknown". This is the only
  // non-/api path the frontend calls (no /ws or similar anywhere in src).
  '/health': {
    target: 'http://localhost:8000',
    changeOrigin: true,
  },
}

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  // `--mode e2e` builds the app for `vite preview`: a hashed, pre-transformed
  // bundle with an index.html at its root, so Playwright does not pay the
  // dev-server transform on every module request.
  const e2e = mode === 'e2e'

  return {
    plugins: [
      react(),
      tailwindcss(),
    ],
    resolve: {
      alias: {
        '@': path.resolve(__dirname, './src'),
      },
    },
    server: {
      port: 3000,
      proxy,
    },
    preview: {
      port: 3000,
      strictPort: true,
      proxy,
    },
    build: e2e
      ? {
          outDir: 'dist-e2e',
          emptyOutDir: true,
          sourcemap: false,
        }
      : {
          // Output into staticfiles/react/ so Django's collectstatic picks it up.
          // The files land at /static/react/ after collectstatic or at /staticfiles/react/
          // when Whitenoise is configured with the right STATICFILES_DIRS.
          outDir: '../staticfiles/react',
          emptyOutDir: true,
          manifest: true,
          // Source maps for production error tracing (Sentry-compatible).
          sourcemap: true,
          rollupOptions: {
            input: path.resolve(__dirname, 'src/main.tsx'),
            output: {
              // ── Chunk splitting: separate vendor bundles for better caching ──────
              manualChunks(id: string) {
                if (id.includes('node_modules/react-dom') || id.includes('node_modules/react/')) {
                  return 'vendor-react';
                }
                if (id.includes('node_modules/react-router-dom')) {
                  return 'vendor-router';
                }
                if (id.includes('node_modules/@tanstack/react-query') || id.includes('node_modules/axios')) {
                  return 'vendor-data';
                }
                if (id.includes('node_modules/dompurify')) {
                  return 'vendor-dompurify';
                }
                // Split each page into its own chunk so the initial bundle stays small.
                const pageMatch = id.match(/\/src\/pages\/([^/]+)\.tsx?$/);
                if (pageMatch) {
                  return `page-${pageMatch[1]}`;
                }
              },
              // Deterministic chunk names for better CDN caching
              chunkFileNames: 'assets/[name]-[hash].js',
              entryFileNames: 'assets/[name]-[hash].js',
              assetFileNames: 'assets/[name]-[hash].[ext]',
            },
          },
        },
  }
})
