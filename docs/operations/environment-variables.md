# AviatoLMS Environment Variables Reference

Complete reference of every environment variable consumed by the AviatoLMS platform.

Last updated: 2026-07-19 (DEC-18)

---

## Categorization Legend

| Category | Meaning |
|----------|---------|
| **Required** | App will raise `ImproperlyConfigured` / `RuntimeError` and refuse to start without it |
| **Recommended** | App starts but is degraded (certain features disabled, dev-only) |
| **Optional** | App works fully without it — falls back to sensible defaults |

---

## 1. Django Core

| Variable | Required | Default | Description | Example |
|----------|----------|---------|-------------|---------|
| `DJANGO_SECRET_KEY` | **Required** | None | Django secret key for cryptographic signing (sessions, CSRF, password resets). Generate with `python -c "import secrets; print(secrets.token_urlsafe(50))"`. | `aGQW8xK3mN...50chars` |
| `DEBUG` | Recommended | `False` | Enables debug mode (detailed error pages, browsable APIs). Must be `False` in production. Values: `true`/`false`/`1`/`0`. | `False` |
| `ALLOWED_HOSTS` | Recommended | `['.localhost','127.0.0.1','localhost']` | Comma-separated host/domain names Django will serve. | `aviatolms.com,*.aviatolms.com` |
| `CSRF_TRUSTED_ORIGINS` | Recommended | `['http://localhost:3000','http://127.0.0.1:3000']` | Comma-separated origins trusted for CSRF (scheme+host). | `https://aviatolms.com` |
| `CORS_ALLOWED_ORIGINS` | Recommended | `['http://localhost:3000','http://127.0.0.1:3000']` | Comma-separated origins allowed for CORS requests. | `https://app.aviatolms.com` |
| `SITE_URL` | Recommended | `https://aviato-lms.herokuapp.com` | Public-facing URL used in emails, API docs, and webhooks. | `https://aviatolms.com` |
| `BASE_DOMAIN` | Recommended | `aviato-lms.herokuapp.com` | Base domain for multi-tenant routing (no protocol). | `aviatolms.com` |
| `PLATFORM_NAME` | Optional | `AviatoLMS` | Human-readable platform name shown in UI, emails, admin. | `AviatoLMS` |
| `HSTS_ENABLED` | Optional | `false` | Enable HTTP Strict Transport Security (1-year max-age + preload). Only set true behind verified HTTPS. | `true` |
| `VITE_DEV` | Optional | Same as `DEBUG` | Serve React SPA from Vite dev server (localhost:3000) instead of Django static files. | `false` |

### Development vs Production

- **Development**: `DEBUG=True`, `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS` can be left at defaults pointing to localhost.
- **Production**: `DEBUG=False`, `ALLOWED_HOSTS` must include the production domain, `CSRF_TRUSTED_ORIGINS` must include `https://` origins, `CORS_ALLOWED_ORIGINS` must include the frontend origin, `HSTS_ENABLED=true` (after verifying HTTPS).

---

## 2. Database (PostgreSQL)

| Variable | Required | Default | Description | Example |
|----------|----------|---------|-------------|---------|
| `PGHOST` | **Required** | None | PostgreSQL server hostname or IP. | `ep-damp-pond-123456.eu-central-1.aws.neon.tech` |
| `PGPORT` | Recommended | `5432` | PostgreSQL server port. | `5432` |
| `PGUSER` | **Required** | None | PostgreSQL username. | `aviatolms` |
| `PGPASSWORD` | **Required** | None | PostgreSQL password. | `change-me` |
| `PGDATABASE` | **Required** | None | PostgreSQL database name. | `aviatolms` |

### Connection string note

The app uses individual connection parameters rather than a `DATABASE_URL`. Each parameter is read by `settings.py` to build the Django `DATABASES` dict.

**Neon**: Use the direct (non-pooled) hostname — `django-tenants` requires `SET search_path` which pooling doesn't support. Remove `-pooler` from the hostname.

**Supabase**: Use port 5432 for session-mode pools, or port 6543 for transaction mode (only if you've verified `django-tenants` compatibility).

**Important**: `sslmode=require` and `channel_binding=require` are hardcoded in settings.py (required by Neon). For local dev where these are unsupported, ensure your local Postgres or override is available.

---

## 3. Redis & Celery

| Variable | Required | Default | Description | Example |
|----------|----------|---------|-------------|---------|
| `REDIS_URL` | **Required** | None | Redis connection URL. Used as both Celery broker and result backend. | `redis://redis:6379/0` |

### Production considerations

- **TLS**: Use `rediss://` scheme for encrypted connections (ElastiCache with encryption in transit, Upstash, etc.)
- The Celery app module (`flexicash/celery.py`) auto-detects `rediss://` and configures SSL without certificate verification (`ssl_cert_reqs=CERT_NONE`). For production, provide a CA bundle if your Redis provider requires cert validation.
- Separate DB index for isolation: `redis://host:6379/0` for broker, `/1` for results — but currently both use the same URL.

---

## 4. Email (SMTP)

| Variable | Required | Default | Description | Example |
|----------|----------|---------|-------------|---------|
| `EMAIL_BACKEND` | Optional | `django.core.mail.backends.smtp.EmailBackend` | Django email backend class path. Use `django.core.mail.backends.console.EmailBackend` for dev. | `django.core.mail.backends.smtp.EmailBackend` |
| `EMAIL_HOST` | Recommended | `smtp.gmail.com` | SMTP server hostname. | `smtp.sendgrid.net` |
| `EMAIL_PORT` | Recommended | `587` | SMTP port (587=TLS, 465=SSL). | `587` |
| `EMAIL_USE_TLS` | Recommended | `True` | Enable TLS encryption. | `True` |
| `EMAIL_HOST_USER` | Recommended | None | SMTP authentication username. | `apikey` |
| `EMAIL_HOST_PASSWORD` | Recommended | None | SMTP authentication password / API key. | `SG.xxxxx` |
| `DEFAULT_FROM_EMAIL` | Optional | `AviatoLMS <noreply@aviatolms.com>` | From: address for outgoing emails. | `AviatoLMS <noreply@aviatolms.com>` |
| `SUPPORT_EMAIL` | Optional | `support@aviatolms.com` | Support email shown to users. | `support@aviatolms.com` |

### Development vs Production

- **Development**: Set `EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend` — all emails print to stdout instead of being sent.
- **Production**: Use `django.core.mail.backends.smtp.EmailBackend` with real SMTP credentials or a transactional email service.

---

## 5. Object Storage (S3-Compatible)

| Variable | Required | Default | Description | Example |
|----------|----------|---------|-------------|---------|
| `AWS_S3_ENDPOINT_URL` | Recommended | `https://hrguyrpkceunginlhdmu.storage.supabase.co/storage/v1/s3` | S3-compatible endpoint URL. | `https://<project>.storage.supabase.co/storage/v1/s3` |
| `AWS_S3_REGION_NAME` | Recommended | `eu-central-1` | S3 region name. | `us-east-1` |
| `AWS_ACCESS_KEY_ID` | Recommended | `""` (empty) | S3 access key ID. If empty, S3 is disabled and local filesystem storage is used. | `d60d7c1839f6d4a36f8fc4b0684ac667` |
| `AWS_SECRET_ACCESS_KEY` | Recommended | `""` (empty) | S3 secret access key. | `480e856d...` |
| `AWS_STORAGE_BUCKET_NAME` | Recommended | `aviatolms-media` | S3 bucket name for media files. | `aviatolms-media` |

### How S3/AWS vars work

The app uses `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` as a toggle: if both are non-empty, Django is configured with `django-storages` (S3 backend) with tenant-scoped paths (`media/{schema_name}/...`). If either is empty, local filesystem storage (`MEDIA_ROOT`) is used instead.

**Supabase S3** (recommended):
- Endpoint: `https://<project-ref>.storage.supabase.co/storage/v1/s3`
- Get credentials from Supabase Dashboard -> Storage -> S3 Connection
- Region: `eu-central-1` or your project's region

**MinIO** (local Docker):
- Endpoint: `http://minio:9000`
- Region: `us-east-1`
- Access/Secret: `minioadmin` / `minioadmin`

---

## 6. Supabase Platform

| Variable | Required | Default | Description | Example |
|----------|----------|---------|-------------|---------|
| `SUPABASE_URL` | Optional | None | Supabase project URL. Used by Supabase client utilities. | `https://<project>.supabase.co` |
| `SUPABASE_SERVICE_ROLE_KEY` | Optional | None | Supabase service role key (admin privileges). | `sb_secret_...` |

These are separate from the S3 credentials. They're used for Supabase-specific features (auth verification, client SDK usage via `utils/supabase_client.py`). The platform does not currently enforce these as required.

---

## 7. Observability & Error Monitoring (Sentry)

| Variable | Required | Default | Description | Example |
|----------|----------|---------|-------------|---------|
| `SENTRY_DSN` | Optional | `""` (empty) | Sentry Data Source Name. If empty, Sentry is disabled. | `https://abc123@o123456.ingest.sentry.io/1234567` |
| `SENTRY_ENVIRONMENT` | Optional | `development` (when DEBUG) or `production` | Environment tag for Sentry events. | `production` |
| `SENTRY_TRACES_SAMPLE_RATE` | Optional | `0.1` | Fraction of transactions sampled for performance tracing (0.0-1.0). | `0.1` |
| `SENTRY_PROFILES_SAMPLE_RATE` | Optional | `0.1` | Fraction of transactions sampled for profiling (0.0-1.0). | `0.1` |

### Additional Sentry env vars (read by sentry_setup.py)

| Variable | Required | Default | Description | Example |
|----------|----------|---------|-------------|---------|
| `GIT_SHA` | Optional | `"unknown"` | Git commit SHA for Sentry release tracking. Used first. | `abc123def456` |
| `HEROKU_SLUG_COMMIT` | Optional | `"unknown"` | Heroku slug commit SHA for Sentry release tracking. Fallback if `GIT_SHA` not set. | `abc123def456` |

### Development vs Production

- **Development**: Leave `SENTRY_DSN` empty — Sentry operates in logging-only mode.
- **Production**: Always set `SENTRY_DSN`. Use `SENTRY_ENVIRONMENT=production`. Consider lower sample rates (0.1-0.2) to control cost.

---

## 8. AI Provider Configuration

| Variable | Required | Default | Description | Example |
|----------|----------|---------|-------------|---------|
| `OPENAI_API_KEY` | Recommended | `""` (empty) | OpenAI API key for AI-powered assessment features. | `sk-proj-...` |
| `OPENAI_BASE_URL` | Optional | None | Custom OpenAI-compatible base URL (Azure, proxy, self-hosted). | `https://api.openai.com/v1` |
| `ANTHROPIC_API_KEY` | Optional | `""` (empty) | Anthropic (Claude) API key. | `sk-ant-...` |
| `ANTHROPIC_BASE_URL` | Optional | None | Custom Anthropic-compatible base URL. | `https://api.anthropic.com` |
| `AI_DEFAULT_PROVIDER` | Optional | `openai` | Default AI provider: `openai` or `anthropic`. | `openai` |
| `AI_CACHE_TTL_MINUTES` | Optional | `60` | Cache TTL in minutes for AI responses (prevents redundant calls). | `60` |
| `AI_MAX_RETRIES` | Optional | `3` | Maximum retries for failed AI API calls. | `3` |
| `AI_REQUEST_TIMEOUT` | Optional | `120` | AI API read timeout in seconds. | `120` |
| `AI_REQUEST_TIMEOUT_CONNECT` | Optional | `30` | AI API connection timeout in seconds. | `30` |
| `OPENAI_RATE_LIMIT_RPM` | Optional | `500` | Rate limit: requests per minute for OpenAI. | `500` |
| `ANTHROPIC_RATE_LIMIT_RPM` | Optional | `50` | Rate limit: requests per minute for Anthropic. | `50` |

### Provider note

At least one AI provider must have a valid `API_KEY` for AI features (assessment scoring, writing feedback, speech transcription, etc.) to work. Without any AI keys, those features will fail at runtime.

---

## 9. Content Security Policy (CSP)

| Variable | Required | Default | Description | Example |
|----------|----------|---------|-------------|---------|
| `CSP_REPORT_ONLY` | Optional | `false` | If `true`, uses `Content-Security-Policy-Report-Only` header (violations logged but not blocked). | `false` |
| `CSP_DIRECTIVES` | Optional | Built-in default (see code) | Full CSP directive string. Overrides the built-in default if set. | `default-src 'self'; script-src 'self'` |
| `CSP_REPORT_URI` | Optional | `""` | URI for CSP violation reports. | `https://o123456.ingest.sentry.io/api/.../security/?sentry_key=...` |

### Default CSP

When `CSP_DIRECTIVES` is not set, the built-in default is applied:
```
default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline';
img-src 'self' data: blob:; font-src 'self'; connect-src 'self'; media-src 'self';
frame-ancestors 'none'; form-action 'self'; base-uri 'self';
```

### Development vs Production

- **Development**: The default CSP (with `unsafe-inline`) works for both Django templates and React dev server.
- **Production**: Override `CSP_DIRECTIVES` to lock down policies. Use `CSP_REPORT_ONLY=true` initially to monitor violations, then switch to enforcing mode. Wire `CSP_REPORT_URI` to a Sentry security endpoint.

---

## 10. SMS (Optional)

| Variable | Required | Default | Description | Example |
|----------|----------|---------|-------------|---------|
| `SMS_API_URL` | Optional | None | SMS gateway API endpoint URL. | `https://sms-gateway.example.com/api/send` |
| `SMS_API_KEY` | Optional | None | SMS gateway API key. | `api_key_12345` |
| `SMS_SENDER_NAME` | Optional | None | Sender name/number for SMS messages. | `AviatoLMS` |
| `SMS_API_USERNAME` | Optional | None | SMS gateway API username. | `aviatolms-svc` |

The platform functions fully without SMS configured. These are only needed if SMS notifications are desired.

---

## 11. Logging

| Variable | Required | Default | Description | Example |
|----------|----------|---------|-------------|---------|
| `LOG_FORMAT` | Optional | `simple` (DEBUG) / `json` (!DEBUG) | Log output format: `simple` (human-readable) or `json` (structured). | `json` |

### Development vs Production

- **Development**: `simple` format (auto-selected when `DEBUG=True`).
- **Production**: `json` format (auto-selected when `DEBUG=False`). The JSON formatter outputs structured logs suitable for ingestion by log aggregators (Datadog, CloudWatch, Loki, etc.).

---

## 12. Flower (Celery Monitoring)

| Variable | Required | Default | Description | Example |
|----------|----------|---------|-------------|---------|
| `FLOWER_USERNAME` | Optional | None | Basic auth username for Flower dashboard. | `admin` |
| `FLOWER_PASSWORD` | Optional | None | Basic auth password for Flower dashboard. | `change-me` |

### Production note

Flower exposes a web UI on port 5555. In production, always set both credentials, and consider putting Flower behind your reverse proxy with IP whitelisting or VPN access only.

---

## 13. Database Backup

| Variable | Required | Default | Description | Example |
|----------|----------|---------|-------------|---------|
| `DBBACKUP_GPG_RECIPIENT` | Optional | `""` (empty) | GPG key recipient for encrypting backups. Empty = unencrypted. | `admin@aviatolms.com` |

---

## 14. Load Testing (Locust)

| Variable | Required | Default | Description | Example |
|----------|----------|---------|-------------|---------|
| `LOCUST_STUDENT_USER` | Optional | `student@test.local` | Test student email for load tests. | `student@test.local` |
| `LOCUST_STUDENT_PASS` | Optional | `testpass123` | Test student password for load tests. | `testpass123` |
| `LOCUST_INSTRUCTOR_USER` | Optional | `instructor@test.local` | Test instructor email for load tests. | `instructor@test.local` |
| `LOCUST_INSTRUCTOR_PASS` | Optional | `testpass123` | Test instructor password for load tests. | `testpass123` |
| `LOCUST_ADMIN_USER` | Optional | `admin@test.local` | Test admin email for load tests. | `admin@test.local` |
| `LOCUST_ADMIN_PASS` | Optional | `testpass123` | Test admin password for load tests. | `testpass123` |

These are only used by `tests/load/locustfile.py` and are not part of the running application.

---

## Which Services Use Which Variables

| Variable | web | celery_worker | celery_beat | celery_worker_audio |
|----------|:---:|:-------------:|:-----------:|:-------------------:|
| `DJANGO_SECRET_KEY` | x | x | x | x |
| `DEBUG` | x | x | x | x |
| `ALLOWED_HOSTS` | x | | | |
| `CSRF_TRUSTED_ORIGINS` | x | | | |
| `CORS_ALLOWED_ORIGINS` | x | | | |
| `PGHOST` | x | x | x | x |
| `PGPORT` | x | x | x | x |
| `PGUSER` | x | x | x | x |
| `PGPASSWORD` | x | x | x | x |
| `PGDATABASE` | x | x | x | x |
| `REDIS_URL` | x | x | x | x |
| `SENTRY_DSN` | x | x | x | x |
| `SENTRY_ENVIRONMENT` | x | x | x | x |
| `SENTRY_TRACES_SAMPLE_RATE` | x | x | x | x |
| `AWS_*` (S3) | x | x | x | x |
| `EMAIL_*` | x | | | |
| `OPENAI_*` | x | | | |
| `ANTHROPIC_*` | x | | | |
| `FLOWER_USERNAME/PASSWORD` | | | | (Flower service only) |

All Celery services share the same Django settings module and therefore read all env vars at startup, but only some are functionally relevant for worker processes.

---

## Secret Management Strategy

```
┌──────────────────────────────────────────────────────┐
│                   Secret Sources                      │
│  (priority order — first found wins)                  │
│                                                       │
│  1. Environment variables (runtime, highest priority) │
│     - docker compose: `env_file: .env`                │
│     - Heroku: Config Vars                             │
│     - AWS ECS: task definition secrets                │
│                                                       │
│  2. .env file (local development)                     │
│     - python-dotenv loaded by settings.py             │
│     - NEVER committed to git                          │
│                                                       │
│  3. Secrets Manager (production)                      │
│     - AWS Secrets Manager / SSM Parameter Store       │
│     - GitHub Actions Secrets + env at deploy time     │
│     - Doppler / Infisical / HashiCorp Vault           │
│                                                       │
│  4. CI Pipeline / Deploy Step                         │
│     - Inject as env vars at container startup         │
│     - Never bake into Docker images                   │
│                                                       │
│  5. .env.example (documentation only)                 │
│     - Placeholders, no real secrets                   │
│     - Committed to git as reference                   │
└──────────────────────────────────────────────────────┘
```

### Principles

1. **Never commit `.env` files.** They are in `.gitignore`.
2. **Never bake secrets into Docker images.** Inject at runtime.
3. **Rotate secrets regularly.** Especially `DJANGO_SECRET_KEY`, database passwords, and API keys.
4. **Use different secrets per environment.** Dev/staging should never share production credentials.
5. **Store the production `.env` in a secrets manager**, not on developer machines.
