import os
import ssl

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "flexicash.settings")

app = Celery("flexicash")

# Load basic settings (timezone, serializers, etc.)
app.config_from_object("django.conf:settings", namespace="CELERY")

# Handle Redis SSL (Heroku uses rediss://)
REDIS_URL = os.getenv("REDIS_URL", "")

broker_use_ssl = None
backend_use_ssl = None

if REDIS_URL.startswith("rediss://"):
    broker_use_ssl = {"ssl_cert_reqs": ssl.CERT_NONE}
    backend_use_ssl = {"ssl_cert_reqs": ssl.CERT_NONE}

# Manually set these to ensure proper SSL config
app.conf.update(
    broker_url=REDIS_URL,
    result_backend=REDIS_URL,
    broker_use_ssl=broker_use_ssl,
    redis_backend_use_ssl=backend_use_ssl,
)

# Autodiscover tasks from installed apps
app.autodiscover_tasks()
