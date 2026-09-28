#!/bin/bash
set -e  # Exit immediately if any command fails

echo "🔧 Running shared schema migrations..."
python manage.py migrate_schemas --shared

echo "🎯 Collecting static files..."
python manage.py collectstatic --noinput

# NOTE: Celery and Flower are started via the Procfile, not here.
# Do NOT put 'worker:' or 'flower:' commands in this script.

echo "✅ Release process completed successfully."
