# Frontend Deployment Guide (DEC-17)

## Architecture

The AviatoLMS frontend is a React SPA built with Vite. In production, the built static
files are served by Django via Whitenoise -- no separate Node.js server or CDN origin
is required. This keeps the deployment model to a single container.

```
┌──────────────────────────────────────────────────────┐
│                    Docker Image                       │
│                                                       │
│  ┌──────────────┐   ┌──────────────────────────────┐ │
│  │ Stage 1:     │   │  Stage 2 + Final: Python     │ │
│  │ Node.js 20   │   │  3.12-slim                   │ │
│  │              │   │                              │ │
│  │ npm ci       │   │  /app/staticfiles/react/     │ │
│  │ npm run build│───▶  (from Stage 1)              │ │
│  │              │   │  collectstatic               │ │
│  └──────────────┘   │  Whitenoise                  │ │
│                     │  Gunicorn                    │ │
│                     └──────────────────────────────┘ │
└──────────────────────────────────────────────────────┘

Browser  ──▶  Cloudflare DNS  ──▶  Fly.io / k8s  ──▶  Whitenoise (/static/*)
                                              ──▶  Gunicorn (/api/*, /health/*)
```

## Build Pipeline

### Local Development
```bash
cd frontend
npm ci
npm run dev        # Vite dev server on :3000, proxies /api to :8000
```

### Production Build
```bash
cd frontend
npm ci
npm run build      # TypeScript check + Vite production build → staticfiles/react/
```

### CI Pipeline (`.github/workflows/ci.yml`)
- `frontend-build` job: checks out code, runs `npm ci`, `tsc --noEmit`, `npm run build`
- Build artifact uploaded (7-day retention)

### Deploy Pipeline (`.github/workflows/deploy.yml`)
- `frontend-check` job: fast-fail frontend build before Docker build
- `build` job: Docker multi-stage build includes frontend-builder stage
- Staging deploys automatically, production requires manual approval

### Docker Multi-Stage Build
```dockerfile
FROM node:20-alpine AS frontend-builder
# ... npm ci && npm run build ...

FROM python:3.12-slim AS final
COPY --from=frontend-builder /frontend/dist/ /app/staticfiles/react/
# ... collectstatic picks it up ...
```

## Static File Serving

### Path Mapping
| Source | Builds To | Served As |
|--------|-----------|-----------|
| `frontend/src/**` | `staticfiles/react/assets/*.js` | `/static/react/assets/*.js` |
| Django app static | `static/` | `/static/` |

### Whitenoise Configuration
- `STATICFILES_DIRS` includes `BASE_DIR / staticfiles/` (the Vite output dir)
- `STATICFILES_STORAGE` = `whitenoise.storage.CompressedManifestStaticFilesStorage` in production
- `WHITENOISE_MAX_AGE` = 1 year (31536000 seconds) for all /static/ assets
- `WHITENOISE_IMMUTABLE_FILE_TEST`: regex detects hash-fingerprinted filenames (8+ hex chars)
- Whitenoise middleware sits right after SecurityMiddleware in the stack

### SPA Fallback (Client-Side Routing)
React Router uses `createBrowserRouter` with paths like `/courses`, `/enrollments`, etc.
When a user refreshes on `/courses`, the browser requests `/courses` from Django.

The tenant URL configuration (`flexicash/tenant_urls.py`) has a catch-all regex at the
end that matches any path not under `api/`, `tenant-admin/`, `media/`, or `static/`:

```python
re_path(r'^(?!api/|tenant-admin/|media/|static/).*$', spa, name='spa'),
```

The `spa` view renders `templates/academic/spa.html`, which loads the React app via
the `vite_assets` template tags. React Router then reads the URL and renders the
correct page client-side.

### Vite Manifest Loading
The `academic/vite_assets.py` template tag library:
- **Development** (`VITE_DEV=True`): loads scripts from `http://localhost:3000/`
- **Production** (`VITE_DEV=False`): reads `staticfiles/react/.vite/manifest.json` to discover
  the hashed JS/CSS entry files, then generates `<script>` and `<link>` tags pointing
  to `/static/react/...`.

## CDN Strategy (Whitenoise -> Cloudflare)

1. Cloudflare sits in front of the application origin (Fly.io, k8s, etc.)
2. Whitenoise serves `/static/*` with `Cache-Control: max-age=31536000, immutable`
   for hashed assets
3. Cloudflare caches static assets at the edge based on these cache headers
4. On new deployments, Vite produces new hashed filenames -- the old assets remain
   cached at Cloudflare until their TTL expires (or are purged)

### Cache Invalidation
- **Automatic**: hashed filenames change on each build, so clients always request new URLs
- **Manual**: Cloudflare API or dashboard to purge by URL or purge everything
- **Recommended**: Purge by prefix `/static/react/` on each deploy if you want immediate
  cache refresh; otherwise, stale assets remain available until natural TTL expiry

### Cache Headers by File Type
| Pattern | Cache-Control | Reason |
|---------|--------------|--------|
| `/static/react/assets/*-{hash}.js` | `max-age=31536000, immutable` | Vite hashed output |
| `/static/react/assets/*-{hash}.css` | `max-age=31536000, immutable` | Vite hashed output |
| `/static/react/index.html` | `no-cache` | Entry point must revalidate |

## Troubleshooting

### Frontend not loading after deploy
1. Check that `staticfiles/react/` exists in the container:
   ```bash
   docker run --rm ghcr.io/.../aviatolms:latest ls /app/staticfiles/react/
   ```
2. Verify Whitenoise is serving static files:
   ```bash
   curl -I https://your-domain.com/static/react/assets/vendor-react-*.js
   ```
   Expected: `HTTP 200` with `Cache-Control: max-age=31536000`

### Build fails in CI
1. Check `npm ci` output for dependency resolution errors
2. Verify `frontend/package-lock.json` is committed and up-to-date
3. Check `npx tsc --noEmit` output for TypeScript errors

### SPA fallback 404 on refresh
1. Verify the catch-all route is present at the END of `tenant_urls.py` urlpatterns
2. Check that `spa.html` template exists and is accessible
3. Check `vite_assets.py` manifest path matches the build output location
4. Verify `VITE_DEV=False` in production environment

### CSS/JS not updating after deploy
1. Verify new hashes are in the manifest (`staticfiles/react/.vite/manifest.json`)
2. Clear Cloudflare cache: purge by URL or prefix
3. Hard-refresh browser (Ctrl+Shift+R) to bypass browser cache
