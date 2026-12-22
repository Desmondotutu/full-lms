from pathlib import Path
import os
from dotenv import load_dotenv
load_dotenv(override=True)


# ── DEC-18: Startup environment validation ───────────────────────────────────
# Raises ImproperlyConfigured with a clear message listing all missing vars
# before Django boots, so deployment failures are immediately diagnosable.


def _validate_required_env() -> None:
    """Validate that all required environment variables are present at startup.

    Checks REQUIRED vars (app won't start without them) and RECOMMENDED vars
    (app starts but will be degraded). Groups errors by category for clarity.
    """
    from django.core.exceptions import ImproperlyConfigured

    # -- Required (hard fail) --
    required: dict[str, str] = {
        "DJANGO_SECRET_KEY": "Django secret key — generate with: python -c \"import secrets; print(secrets.token_urlsafe(50))\"",
        "PGHOST": "PostgreSQL hostname",
        "PGUSER": "PostgreSQL username",
        "PGPASSWORD": "PostgreSQL password",
        "PGDATABASE": "PostgreSQL database name",
        "REDIS_URL": "Redis connection URL (e.g. redis://localhost:6379) — Celery broker + result backend",
    }

    # -- Recommended (soft fail — warning only) --
    recommended: dict[str, str] = {
        "DEBUG": "Debug mode (should be 'False' in production)",
        "ALLOWED_HOSTS": "Comma-separated allowed hostnames",
        "CSRF_TRUSTED_ORIGINS": "Comma-separated CSRF trusted origins",
        "SITE_URL": "Public-facing site URL",
        "BASE_DOMAIN": "Base domain for the platform",
        "EMAIL_HOST_USER": "SMTP username for outgoing email",
        "EMAIL_HOST_PASSWORD": "SMTP password for outgoing email",
        "AWS_ACCESS_KEY_ID": "S3 access key ID (empty = local filesystem storage)",
        "AWS_SECRET_ACCESS_KEY": "S3 secret access key",
        "AWS_STORAGE_BUCKET_NAME": "S3 bucket name for media files",
    }

    missing_required = [k for k, v in required.items() if not os.getenv(k)]
    missing_recommended = [k for k, v in recommended.items() if not os.getenv(k)]

    messages: list[str] = []

    if missing_required:
        messages.append(
            "The following REQUIRED environment variables are missing "
            "(the application cannot start without them):\n"
        )
        for var in missing_required:
            messages.append(f"  - {var}: {required[var]}")

    if missing_recommended:
        if messages:
            messages.append("")
        messages.append(
            "The following RECOMMENDED environment variables are missing "
            "(the application may be degraded):\n"
        )
        for var in missing_recommended:
            messages.append(f"  - {var}: {recommended[var]}")

    if missing_required:
        raise ImproperlyConfigured("\n".join(messages))

    if missing_recommended:
        import sys
        print(
            "\n[WARNING] Missing recommended environment variables:\n"
            + "\n".join(f"  - {v}" for v in missing_recommended)
            + "\n",
            file=sys.stderr,
        )


_validate_required_env()


BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY")
if not SECRET_KEY:
    raise RuntimeError("DJANGO_SECRET_KEY environment variable must be set")

# In production, ALLOWED_HOSTS is set via env var (comma-separated).
# In development, localhost is sufficient.
_ALLOWED_HOSTS_ENV = os.getenv("ALLOWED_HOSTS")
if _ALLOWED_HOSTS_ENV:
    ALLOWED_HOSTS = [h.strip() for h in _ALLOWED_HOSTS_ENV.split(",")]
else:
    ALLOWED_HOSTS = ['.localhost', '127.0.0.1', 'localhost']

# CSRF — allow the React dev server (port 3000) to POST via proxy
_CSRF_ENV = os.getenv("CSRF_TRUSTED_ORIGINS")
if _CSRF_ENV:
    CSRF_TRUSTED_ORIGINS = [h.strip() for h in _CSRF_ENV.split(",")]
else:
    # Single-tenant (P3 item 9): the tenant*.localhost / bigco / smallco
    # fixture origins from the multi-tenant era are gone. demo/test/aatc
    # stay — the Playwright suite and local dev still open those hosts.
    CSRF_TRUSTED_ORIGINS = [
        'http://localhost:3000',
        'http://127.0.0.1:3000',
        'http://localhost:3001',
        'http://demo.localhost:3000',
        'http://test.localhost:3000',
        'http://aatc.localhost:3000',
    ]

DEBUG = os.getenv('DEBUG', 'False').lower() in ('true', '1', 'yes')

# ── Production Security Hardening ──────────────────────────────────────────────
# Phase 4 TG-4.3: These follow Django's deployment checklist and OWASP best practices.
# All settings are off in DEBUG mode to avoid breaking local development.

# HTTPS enforcement (off in dev — managed by reverse proxy in production)
SECURE_SSL_REDIRECT = not DEBUG
# The proxy liveness probe reaches /healthz/ over plain http, so it must not
# get a redirect to https. Every other path still redirects. Django matches the
# path with its leading slash removed.
SECURE_REDIRECT_EXEMPT = [r'^healthz/$']
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# HSTS — only enabled when the env var confirms we're behind HTTPS
_HSTS_ENABLED = os.getenv('HSTS_ENABLED', 'false').lower() in ('true', '1', 'yes')
SECURE_HSTS_SECONDS = 31536000 if _HSTS_ENABLED else 0  # 1 year
SECURE_HSTS_INCLUDE_SUBDOMAINS = _HSTS_ENABLED
SECURE_HSTS_PRELOAD = _HSTS_ENABLED

# Cookie hardening
SESSION_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
SESSION_EXPIRE_AT_BROWSER_CLOSE = False
SESSION_COOKIE_AGE = 86400  # 24 hours

CSRF_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_HTTPONLY = False
CSRF_COOKIE_SAMESITE = 'Lax'

# Browser security headers (SecurityMiddleware)
SECURE_CONTENT_TYPE_NOSNIFF = True
# SECURE_BROWSER_XSS_FILTER removed: Django dropped the setting (and the
# X-XSS-Protection header) long before 5.2; it was inert here.
SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'

# X-Frame-Options — set to DENY by default via XFrameOptionsMiddleware;
# Admin pages inherit SAMEORIGIN from Jazzmin's config.
X_FRAME_OPTIONS = 'DENY'

# Maximum upload size and request limits
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024  # 10 MB
FILE_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024  # 10 MB
DATA_UPLOAD_MAX_NUMBER_FIELDS = 1000
DATA_UPLOAD_MAX_NUMBER_FILES = 20

# ── Audio Recording Settings ───────────────────────────────────────────────────
# DEC-15: Chunked audio upload and transcoding configuration.

# Maximum assembled audio file size (50 MB ≈ ~10 min of high-quality speech)
AUDIO_MAX_FILE_SIZE_MB = 50

# Allowed MIME types for audio chunk uploads
# webm + opus is the MediaRecorder default across Chrome, Firefox, Edge
# ogg and mp3 are for browser fallbacks
AUDIO_ALLOWED_MIME_TYPES = [
    "audio/webm",
    "audio/webm;codecs=opus",
    "audio/ogg",
    "audio/mp3",
]

# Output format for ffmpeg transcoding
# mp3 provides universal playback (including mobile Safari which doesn't support WebM)
AUDIO_TRANSCODE_OUTPUT_FORMAT = "mp3"

# Number of days after which temporary assembled chunk directories are deleted
# by the cleanup_temp_files periodic Celery task
AUDIO_CLEANUP_DAYS = 7


DATABASES = {
  'default': {
    'ENGINE': 'django.db.backends.postgresql',
    'NAME': os.getenv('PGDATABASE'),
    'USER': os.getenv('PGUSER'),
    'PASSWORD': os.getenv('PGPASSWORD'),
    'HOST': os.getenv('PGHOST'),
    'PORT': os.getenv('PGPORT', 5432),
    'OPTIONS': {
      'sslmode': os.getenv('PGSSLMODE', 'require'),
      # Neon requires channel_binding for its direct connections.
      # Supabase tolerates it. Local dev can override with PGSSLMODE=disable.
      'channel_binding': os.getenv('PGCHANNELBINDING', 'require'),
    },
    'DISABLE_SERVER_SIDE_CURSORS': True,
  }
}


# Ensure proper encoding
DEFAULT_CHARSET = 'utf-8'
FILE_CHARSET = 'utf-8'

INSTALLED_APPS = [
    'jazzmin',
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'drf_spectacular',                   # API docs templates (/api/v1/docs/)
    'storages',                          # django-storages (S3-compatible)

    # Third-party global tools
    'django.contrib.humanize',
    'crispy_forms',
    'colorfield',
    'django_celery_results',
    'django_otp',                        # MFA (devices)
    'django_otp.plugins.otp_totp',       # TOTP devices (authenticator apps)
    'django_otp.plugins.otp_static',     # Recovery codes

    # Custom apps
    'home',
    'accounts',
    'core_platform.apps.CorePlatformConfig',  # AdminSetting (DB-backed admin rules); the rest of the package is plain modules
    'academic.apps.AcademicConfig',
    'aviation.apps.AviationConfig',        # Phase 2 Sprint 7: training programs (TG-7.1)
    'assessment.apps.AssessmentConfig',
    'language.apps.LanguageConfig',
    'ai.apps.AIConfig',                    # Phase 5: AI-assisted evaluation (feature-flagged)
    'operations.apps.OperationsConfig',    # Phase 3 Sprint 13: classrooms, instructors, simulators
    'hospitality.apps.HospitalityConfig',  # Phase 6: guests, bookings, property assets
    'inventory.apps.InventoryConfig',      # Phase 7: immutable stock ledger, internal issuance
    'collaboration.apps.CollaborationConfig',  # Phase 4 Sprint 19: unified calendar, comms suite
    'standards.apps.StandardsConfig',    # Phase 4 Sprint 20: SCORM 1.2/2004, cmi5, AICC, xAPI
    'mcp.apps.MCPConfig',                # Phase 4 Sprint 21: MCP server & agent exposure
    'connectors.apps.ConnectorsConfig',  # Phase 4 Sprint 22: connector framework & Monday.com
    'lti',                                 # LTI 1.3 platform: tools, deep linking, AGS/NRPS
    'communications',
    'workflow_engine.apps.WorkflowEngineConfig',  # T-WF-01..07: workflow rules engine

    'corsheaders',                       # Phase 4 TG-4.3: CORS (required for React SPA)
]

# Plugin framework (ADR-004, gap-closure Phase 2.1/2.2). Slugs listed here stay
# installed but their routes answer 404 and their nav links are hidden. This
# covers whole apps and add-ons (accessibility, analytics, guidance,
# originality). Core plugins cannot be disabled.
# Example: PLUGINS_DISABLED=workflow_engine,guidance
PLUGINS_DISABLED = [
    slug.strip()
    for slug in os.environ.get('PLUGINS_DISABLED', '').split(',')
    if slug.strip()
]

CRISPY_TEMPLATE_PACK = 'tailwind'
LOGIN_URL = '/'
LOGIN_REDIRECT_URL = '/dashboard/'
LOGOUT_REDIRECT_URL = '/'

JAZZMIN_SETTINGS = {
    "site_title": "AviatoLMS Admin",
    "site_header": "AviatoLMS Admin",
    "site_brand": "AviatoLMS",
    "welcome_sign": "Welcome to AviatoLMS Admin",
    "copyright": "AviatoLMS",
    "search_model": ["accounts.CustomUser"],
    "show_sidebar": True,
    "navigation_expanded": True,
    "hide_apps": [],
    "hide_models": [],
    "order_with_respect_to": ["accounts", "academic"],
    "icons": {
        "accounts.CustomUser": "fas fa-user",
        "academic.Course": "fas fa-book",
        "academic.CourseOffering": "fas fa-chalkboard-teacher",
        "academic.CourseModule": "fas fa-cubes",
        "academic.ContentItem": "fas fa-file-alt",
        "academic.CourseVersion": "fas fa-code-branch",
        "academic.Enrollment": "fas fa-user-plus",
        "academic.AddDropRequest": "fas fa-exchange-alt",
        "academic.EnrollmentAudit": "fas fa-history",
        "academic.Institution": "fas fa-university",
        "academic.Department": "fas fa-sitemap",
        "academic.Program": "fas fa-graduation-cap",
        "academic.AcademicSession": "fas fa-calendar-alt",
        "academic.Term": "fas fa-calendar-week",
        "academic.GradingScale": "fas fa-star",
        "academic.GradePoint": "fas fa-star-half-alt",
        "academic.AssessmentComponent": "fas fa-tasks",
        "academic.ScoreEntry": "fas fa-pencil-ruler",
        "academic.GradeRecord": "fas fa-certificate",
    },
}

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework.authentication.SessionAuthentication',
        'rest_framework.authentication.TokenAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'DEFAULT_RENDERER_CLASSES': [
        'rest_framework.renderers.JSONRenderer',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 25,
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
    # Phase 4 TG-4.3: API throttling (rate limiting)
    'DEFAULT_THROTTLE_CLASSES': [
        'rest_framework.throttling.AnonRateThrottle',
        'rest_framework.throttling.UserRateThrottle',
        'rest_framework.throttling.ScopedRateThrottle',
    ],
    'DEFAULT_THROTTLE_RATES': {
        # Dev stacks run the full Playwright suite, which exhausts the
        # production anon/login budgets within minutes; raise them under DEBUG.
        'anon': ('10000/hour' if DEBUG else '60/hour'),
        'user': '3000/hour',
        'login': ('1000/minute' if DEBUG else '15/minute'),
        'assessment_start': '30/minute',
        'autosave': '120/minute',
        'file_upload': '60/hour',
        'bulk_import': '20/hour',
    },
}

# Phase 4 TG-4.3: CORS configuration
# django-cors-headers must be installed (`pip install django-cors-headers`)
_CORS_ORIGINS = os.getenv('CORS_ALLOWED_ORIGINS')
if _CORS_ORIGINS:
    CORS_ALLOWED_ORIGINS = [h.strip() for h in _CORS_ORIGINS.split(',')]
else:
    CORS_ALLOWED_ORIGINS = [
        'http://localhost:3000',
        'http://127.0.0.1:3000',
        'http://localhost:3001',
    ]
CORS_ALLOW_CREDENTIALS = True
CORS_EXPOSE_HEADERS = [
    'X-Correlation-ID',
    'X-Request-ID',
    'Retry-After',
    'X-RateLimit-Remaining',
    'X-RateLimit-Reset',
]
# Trust origins that can set the X-Correlation-ID header
CORRELATION_ID_RESPONSE_HEADER = 'X-Correlation-ID'

SPECTACULAR_SETTINGS = {
    'TITLE': 'AviatoLMS API',
    'DESCRIPTION': 'Learning Management System — REST API',
    # v1.1.0 — Unified Upgrade Sprint 1: /api/ai-providers/, /api/feature-flags/,
    # examiner role + certificate.* permissions (additive only).
    'VERSION': '1.1.0',
    'SERVE_INCLUDE_SCHEMA': False,
    # API versioning (P3 item 3): /api/v1/ is canonical, /api/ a deprecated
    # alias. The schema publishes v1 paths only — the preprocessing hook
    # drops the alias mount so operations are not duplicated.
    'SCHEMA_PATH_PREFIX': '/api/v1/',
    'PREPROCESSING_HOOKS': [
        'flexicash.api_versioning.exclude_deprecated_api_alias',
    ],
    'COMPONENT_SPLIT_REQUEST': True,
    'SORT_OPERATIONS': True,
}


ROOT_URLCONF = 'flexicash.urls'

# Middleware configuration
MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',               # must be early
    'core_platform.plugins.PluginGateMiddleware',                  # ADR-004: 404 for disabled plugins
    'whitenoise.middleware.WhiteNoiseMiddleware',                  # serve static files in production (after SecurityMiddleware)
    'core_platform.metrics.MetricsMiddleware',                     # DEC-16: HTTP request metrics (count, duration)
    'flexicash.middleware.CorrelationIdMiddleware',                # correlation IDs for distributed tracing
    'flexicash.middleware.SecurityHeadersMiddleware',              # Phase 4 TG-4.3: CSP + additional security headers
    'flexicash.middleware.RateLimitHeadersMiddleware',             # Phase 4 TG-4.3: rate-limit headers on all responses

    'corsheaders.middleware.CorsMiddleware',                       # Phase 4 TG-4.3: CORS (must be high in the stack)
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'academic.middleware.ActivityTrackingMiddleware',  # P2-9: last-access instrumentation (throttled)
    'flexicash.middleware.PreferredLanguageMiddleware',  # i18n: per-user language
    'django_otp.middleware.OTPMiddleware',               # MFA: exposes request.user.is_verified()
    # MFA: block API until verify(). The versioned subclass also allows
    # the /api/v1/auth/... basics (see flexicash/api_versioning.py).
    'flexicash.api_versioning.VersionedMFAEnforcementMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'flexicash.middleware.ZeroTrustAuditMiddleware',     # Sprint 3 §2.2: deny-by-default API gate + audit 403s (must be LAST)
]

AUTHENTICATION_BACKENDS = [
    'django.contrib.auth.backends.ModelBackend',
]

AUTH_USER_MODEL = 'accounts.CustomUser'

LOGIN_URL = '/login/'
LOGIN_REDIRECT_URL = '/'
LOGOUT_REDIRECT_URL = '/login/'

WSGI_APPLICATION = 'flexicash.wsgi.application'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [
            # communications templates first so branded email overrides take priority
            os.path.join(BASE_DIR, 'communications', 'templates'),
            os.path.join(BASE_DIR, 'templates'),
        ],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]


LANGUAGE_CODE = 'en'

# Supported languages — the SPA language switcher and /api/i18n/ stay in sync
# with this list. Translation catalogs live in LOCALE_PATHS.
from django.utils.translation import gettext_lazy as _
LANGUAGES = [
    ('en', _('English')),
    ('es', _('Spanish')),
    ('fr', _('French')),
    ('pt', _('Portuguese')),
    ('ar', _('Arabic')),
]
LOCALE_PATHS = [BASE_DIR / 'locale']

TIME_ZONE = 'UTC'
USE_I18N = True
# USE_L10N removed in Django 5.0 (localized formatting is always on).
# USE_TZ stays explicit: its default flipped to True in 5.0, and the
# explicit value documents that aware datetimes are intended (5.2 prep).
USE_TZ = True
USE_THOUSAND_SEPARATOR = True
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

SITE_URL = os.getenv('SITE_URL', 'https://aviato-lms.herokuapp.com')
BASE_DOMAIN = os.getenv('BASE_DOMAIN', 'aviato-lms.herokuapp.com')
BASE_URL = f"https://{BASE_DOMAIN}"

# Where a printed certificate's QR code points. Left unset, the certificate
# engine derives it from the institution's registered domain. Set it only to
# override that — in development, where the API lives on a port the domain
# does not carry:
#   CERTIFICATE_VERIFY_BASE_URL=http://test.localhost:8000
CERTIFICATE_VERIFY_BASE_URL = os.getenv('CERTIFICATE_VERIFY_BASE_URL', '')

# E-signature bridge (see aviation.services.certificates.get_esign_adapter).
ESIGN_BRIDGE_URL = os.getenv('ESIGN_BRIDGE_URL', '')
ESIGN_BRIDGE_TOKEN = os.getenv('ESIGN_BRIDGE_TOKEN', '')

# Static and media files
STATIC_URL = '/static/'
STATIC_ROOT = os.path.join(BASE_DIR, 'static')
MEDIA_URL = '/media/'

# Media storage: Supabase S3 (S3-compatible)
# Uses django-storages with boto3 backends
AWS_S3_ENDPOINT_URL = os.getenv('AWS_S3_ENDPOINT_URL', 'https://hrguyrpkceunginlhdmu.storage.supabase.co/storage/v1/s3')
AWS_S3_REGION_NAME = os.getenv('AWS_S3_REGION_NAME', 'eu-central-1')
AWS_ACCESS_KEY_ID = os.getenv('AWS_ACCESS_KEY_ID', '')
AWS_SECRET_ACCESS_KEY = os.getenv('AWS_SECRET_ACCESS_KEY', '')
AWS_STORAGE_BUCKET_NAME = os.getenv('AWS_STORAGE_BUCKET_NAME', 'aviatolms-media')
AWS_S3_SIGNATURE_VERSION = 's3v4'
AWS_S3_FILE_OVERWRITE = False
AWS_DEFAULT_ACL = 'private'
AWS_S3_VERIFY = True
AWS_LOCATION = 'media'

# Use S3 for media when credentials are configured AND media storage is
# enabled. Set USE_S3_MEDIA=0 (or clear the AWS keys) for local-file media
# in dev — placeholder credentials otherwise make every upload 500.
_use_s3 = bool(AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY) and os.getenv('USE_S3_MEDIA', '1') not in ('0', 'false', 'False')
if not _use_s3:
    MEDIA_ROOT = os.path.join(BASE_DIR, 'media')
# STORAGES is the only storage configuration (Django 5.2 prep): the legacy
# DEFAULT_FILE_STORAGE / STATICFILES_STORAGE settings were removed in
# Django 5.1, and django-dbbackup >= 5 reads its storage from the
# 'dbbackup' alias here (DBBACKUP_STORAGE* now raise at import).
STORAGES = {
    'default': {
        'BACKEND': 'storages.backends.s3boto3.S3Boto3Storage' if _use_s3
        else 'django.core.files.storage.FileSystemStorage',
    },
    # Use Whitenoise only in production (it's slow with
    # ManifestStaticFilesStorage in dev).
    'staticfiles': {
        'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage' if DEBUG
        else 'whitenoise.storage.CompressedManifestStaticFilesStorage',
    },
    'dbbackup': {
        'BACKEND': 'django.core.files.storage.FileSystemStorage',
        'OPTIONS': {'location': os.path.join(BASE_DIR, 'backups')},
    },
}

# STATICFILES_DIRS: Additional directories Django's collectstatic scans.
# The frontend Vite build outputs here (../staticfiles/react/) on the filesystem
# so collectstatic picks it up alongside any Django app static files.
_STATICFILES_DIR = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [str(_STATICFILES_DIR)] if _STATICFILES_DIR.exists() else []

# Whitenoise configuration for production static file serving.
# In production, Whitenoise sits behind Django's SecurityMiddleware and serves
# all /static/* files with far-future cache headers (via manifest hashing).
# React SPA built files land under /static/react/ after collectstatic.
if not DEBUG:
    # Immutable, hashed files get 1-year cache (JS, CSS, fonts, images with hashes in name)
    WHITENOISE_MAX_AGE = 31536000  # 1 year
    # Mark hashed assets as immutable for CDN caching (Vite fingerprints via [hash] in filenames).
    # Whitenoise calls this with (path, url).
    import re
    WHITENOISE_IMMUTABLE_FILE_TEST = lambda path, url: bool(re.search(r'[-.]\w{8,}\.\w+$', path))

# In DEBUG mode, serve files from the React build output directly
# (default staticfiles storage is already configured via STORAGES above)

# Logging
# Structured JSON in production, readable format in development
_LOGGING_FORMATTER = os.getenv('LOG_FORMAT', 'simple' if DEBUG else 'json')
# Opt-in SQL query logging. Off by default so the dev console is not flooded.
_SQL_QUERY_LOG = os.getenv('SQL_QUERY_LOG', 'false').lower() in ('true', '1', 'yes')
# The audit log handler writes to BASE_DIR/logs/audit.log. Create the
# directory so logging setup does not crash on a fresh checkout or CI runner.
os.makedirs(os.path.join(BASE_DIR, 'logs'), exist_ok=True)
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '{levelname} {asctime} {module} {process:d} {thread:d} {message}',
            'style': '{',
        },
        'simple': {
            'format': '{levelname} {message}',
            'style': '{',
        },
        'json': {
            '()': 'core_platform.observability.JsonFormatter',
        },
    },
    'filters': {
        'require_debug_false': {
            '()': 'django.utils.log.RequireDebugFalse',
        },
        'require_debug_true': {
            '()': 'django.utils.log.RequireDebugTrue',
        },
        # The tenant_schema log filter (core_platform.tenant_telemetry)
        # was removed in the single-tenant cleanup (P3 item 9): it only
        # stamped record.tenant_schema='public' and no formatter read it.
    },
    'handlers': {
        'console': {
            'level': 'DEBUG' if DEBUG else 'INFO',
            'class': 'logging.StreamHandler',
            'formatter': _LOGGING_FORMATTER,
        },
        # Phase 4 TG-4.4: File-based audit log (append-only for security events)
        'audit_file': {
            'level': 'INFO',
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': os.path.join(BASE_DIR, 'logs', 'audit.log'),
            'maxBytes': 10 * 1024 * 1024,  # 10 MB
            'backupCount': 30,
            'formatter': 'json',
        },
    },
    'loggers': {
        'django': {
            'handlers': ['console'],
            'level': 'INFO',
            'propagate': True,
        },
        'django.request': {
            'handlers': ['console'],
            'level': 'WARNING',
            'propagate': False,
        },
        'django.security': {
            'handlers': ['console', 'audit_file'],
            'level': 'WARNING',
            'propagate': False,
        },
        # SQL query logs — emitted only when SQL_QUERY_LOG=1
        # (Django writes them at DEBUG).
        'django.db.backends': {
            'handlers': ['console'],
            'level': 'DEBUG' if _SQL_QUERY_LOG else 'WARNING',
            'propagate': False,
        },
        # Phase 4 TG-4.4: Audit event logger — all security-relevant events go here
        'core_platform.audit': {
            'handlers': ['console', 'audit_file'],
            'level': 'INFO',
            'propagate': False,
        },
    },
}


# Email settings
# In development (DEBUG=True), default to console backend unless explicitly configured.
# In production, SMTP backend is used.
_email_backend = os.getenv('EMAIL_BACKEND')
if _email_backend:
    EMAIL_BACKEND = _email_backend
elif DEBUG:
    EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'
else:
    EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'

EMAIL_HOST = os.getenv('EMAIL_HOST', 'smtp.gmail.com')
EMAIL_HOST_USER = os.getenv('EMAIL_HOST_USER')
EMAIL_HOST_PASSWORD = os.getenv('EMAIL_HOST_PASSWORD')
EMAIL_PORT = int(os.getenv('EMAIL_PORT', 587))
EMAIL_USE_TLS = os.getenv('EMAIL_USE_TLS', 'True').lower() in ('true', '1', 'yes')
SUPPORT_EMAIL = os.getenv('SUPPORT_EMAIL', 'support@aviatolms.com')
DEFAULT_FROM_EMAIL = os.getenv('DEFAULT_FROM_EMAIL', 'AviatoLMS <noreply@aviatolms.com>')
EMAIL_TIMEOUT = int(os.getenv('EMAIL_TIMEOUT', 15))

# SPA base URL used to build links in transactional emails
# (password reset, account activation). No trailing slash.
FRONTEND_URL = os.getenv('FRONTEND_URL', 'http://localhost:3000')

# SMS settings
SMS_API_URL = os.getenv('SMS_API_URL')
SMS_API_KEY = os.getenv('SMS_API_KEY')
SMS_SENDER_NAME = os.getenv('SMS_SENDER_NAME')
SMS_API_USERNAME = os.getenv('SMS_API_USERNAME')

# ── Cache Configuration (DEC-17: required for AI result caching) ───────────
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": os.getenv("REDIS_URL", "redis://127.0.0.1:6379/1"),
        # Django 4.2's RedisCache forwards OPTIONS to redis-py's
        # ConnectionPool.from_url (lowercase kwargs, no CLIENT_CLASS).
        "OPTIONS": {
            "socket_connect_timeout": 5,
        },
    }
}

# Redis and Celery Configuration
REDIS_URL = os.getenv("REDIS_URL")

CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = REDIS_URL
CELERY_TASK_ALWAYS_EAGER = False

# Celery Broker and Transport Options
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_BROKER_CONNECTION_RETRY = True
CELERY_BROKER_CONNECTION_MAX_RETRIES = 10

CELERY_BROKER_POOL_LIMIT = 2
CELERY_REDIS_MAX_CONNECTIONS = 5

CELERY_BROKER_TRANSPORT_OPTIONS = {
    "visibility_timeout": 3600,
    "fanout_prefix": True,
    "fanout_patterns": True,
    "socket_keepalive": True,
    "health_check_interval": 30,
    "retry_on_timeout": True,
    "max_connections": 5,
}

# Task settings
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = 'UTC'
CELERY_TASK_SOFT_TIME_LIMIT = 300
CELERY_TASK_TIME_LIMIT = 600
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_DISABLE_RATE_LIMITS = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1

# Route audio transcoding to a dedicated queue (DEC-15)
# The audio queue is served by celery_worker_audio for CPU isolation.
CELERY_TASK_ROUTES = {
    "language.tasks.audio.transcode_audio": {"queue": "audio"},
    # Heavy/low-frequency ops tasks stay off the interactive queue.
    "core_platform.tasks.validate_backups_nightly": {"queue": "ops"},
}

# Periodic tasks schedule (DEC-15: audio temp file cleanup)
# Suggested-features automation bundle (3.2 / 5.1 / 5.3 / 5.4):
#   freeze-completed-offerings — term-end archive/freeze automation
#   probe-ai-provider-health   — daily AI credential health monitoring
#   verify-audit-chain-nightly — tamper-evidence verification w/ CRITICAL alert
#   validate-backups-nightly   — backup + dry-run restore drill (RPO/RTO proof)
from celery.schedules import crontab
CELERY_BEAT_SCHEDULE = {
    "cleanup-audio-temp-files": {
        "task": "language.tasks.audio.cleanup_temp_files",
        "schedule": crontab(hour=3, minute=0),  # daily at 3:00 AM UTC
    },
    "freeze-completed-offerings": {
        "task": "academic.tasks.freeze_completed_offerings",
        "schedule": crontab(hour=4, minute=15),  # daily, after the audio cleanup
    },
    "probe-ai-provider-health": {
        "task": "ai.tasks.probe_provider_health",
        "schedule": crontab(hour=6, minute=0),  # daily
    },
    # Sprint 27: currency/medical/licence expiry sweep — the scheduled
    # leg of the regulatory deadline alerts (with the API + command).
    "alert-licence-expiry-nightly": {
        "task": "aviation.tasks.alert_licence_expiry_nightly",
        "schedule": crontab(hour=6, minute=30),  # daily, post health probe
    },
    "verify-audit-chain-nightly": {
        "task": "communications.tasks.verify_audit_chain_nightly",
        "schedule": crontab(hour=2, minute=30),  # nightly
    },
    "validate-backups-nightly": {
        "task": "core_platform.tasks.validate_backups_nightly",
        "schedule": crontab(hour=1, minute=0),  # nightly, off-peak
    },
    # P1 F1: scheduled announcements go live + notify within a minute.
    "publish-due-announcements": {
        "task": "academic.tasks.publish_due_announcements",
        "schedule": crontab(minute="*"),
    },
    # P1 F5: drain queued Web Push deliveries.
    "drain-push-queue": {
        "task": "academic.tasks.drain_push_queue",
        "schedule": crontab(minute="*/5"),
    },
}

# TENANT_AUTOMATION_SINGLE_SCHEMA (per-tenant automation lock) was removed
# in the single-tenant cleanup (P3 item 9): nothing read it.

# Supabase / Object storage settings
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")

# Result backend settings
CELERY_RESULT_EXPIRES = 3600
CELERY_TASK_RESULT_EXPIRES = 3600

# Flower settings (optional monitoring)
FLOWER_USERNAME = os.getenv('FLOWER_USERNAME')
FLOWER_PASSWORD = os.getenv('FLOWER_PASSWORD')

PLATFORM_NAME = os.getenv('PLATFORM_NAME', 'AviatoLMS')
THEME_LOGO_URL = os.getenv('THEME_LOGO_URL', '')
BRAND_COLOR = os.getenv('BRAND_COLOR', '')
INSTRUCTOR_COURSE_CREATION_ENABLED = os.getenv('INSTRUCTOR_COURSE_CREATION_ENABLED', 'false').lower() in ('true', '1', 'yes')

# Ultra Course View feature flags (§2.15) — default to existing behavior.
ALLOW_LEVEL_4_NESTING = os.getenv('ALLOW_LEVEL_4_NESTING', 'false').lower() in ('true', '1', 'yes')
PROGRESS_TRACKING_DEFAULT = os.getenv('PROGRESS_TRACKING_DEFAULT', 'false').lower() in ('true', '1', 'yes')
MOBILE_COLLAPSIBLE_SECTIONS = os.getenv('MOBILE_COLLAPSIBLE_SECTIONS', 'true').lower() in ('true', '1', 'yes')

# Vite dev server — when True, the React SPA is served from localhost:3000
# (run `cd frontend && npm run dev`). When False, Django serves the built SPA.
VITE_DEV = os.getenv('VITE_DEV', str(DEBUG)).lower() in ('true', '1', 'yes')

# Sentry (Error Monitoring + Observability)
# Integration is moved to core_platform.sentry_setup
# for PII sanitation and transaction naming.
SENTRY_DSN = os.getenv("SENTRY_DSN", "")
SENTRY_TRACES_SAMPLE_RATE = float(os.getenv("SENTRY_TRACES_SAMPLE_RATE", "0.1"))
SENTRY_PROFILES_SAMPLE_RATE = float(os.getenv("SENTRY_PROFILES_SAMPLE_RATE", "0.1"))
SENTRY_ENVIRONMENT = os.getenv("SENTRY_ENVIRONMENT", "development" if DEBUG else "production")

# ── Phase 4: DB Backup (django-dbbackup) ─────────────────────────────────────
# Storage lives in STORAGES['dbbackup'] above — django-dbbackup >= 5 raises
# if DBBACKUP_STORAGE / DBBACKUP_STORAGE_OPTIONS are defined.
# ({databasename} is the placeholder dbbackup formats; {database} KeyErrored.)
DBBACKUP_FILENAME_TEMPLATE = 'aviatolms_{datetime}_{databasename}.{extension}'
DBBACKUP_GPG_RECIPIENT = os.getenv('DBBACKUP_GPG_RECIPIENT', '')  # optional PGP encryption

# ── AI Provider Configuration (DEC-14) ────────────────────────────────────────
# Provider API keys and base URLs — override via environment variables.
AI_PROVIDERS = {
    "openai": {
        "api_key": os.getenv("OPENAI_API_KEY", ""),
        "base_url": os.getenv("OPENAI_BASE_URL", None),
    },
    "anthropic": {
        "api_key": os.getenv("ANTHROPIC_API_KEY", ""),
        "base_url": os.getenv("ANTHROPIC_BASE_URL", None),
    },
}
AI_DEFAULT_PROVIDER = os.getenv("AI_DEFAULT_PROVIDER", "openai")
AI_CACHE_TTL_MINUTES = int(os.getenv("AI_CACHE_TTL_MINUTES", "60"))
AI_MAX_RETRIES = int(os.getenv("AI_MAX_RETRIES", "3"))
AI_REQUEST_TIMEOUT = int(os.getenv("AI_REQUEST_TIMEOUT", "120"))
AI_REQUEST_TIMEOUT_CONNECT = int(os.getenv("AI_REQUEST_TIMEOUT_CONNECT", "30"))

# Inventory PO escalation threshold in XAF (None = disabled until N-26 ruled).
INVENTORY_PO_ESCALATION_THRESHOLD_XAF = None

# ── DEC-16: Initialize Sentry (after all settings are loaded) ─────────────────
# Called at module bottom so env vars and settings are fully resolved.
# Runs in import guard so it's safe for manage.py, WSGI, and test runners.
from core_platform.sentry_setup import init_sentry
init_sentry()
