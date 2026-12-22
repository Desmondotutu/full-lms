"""Promote scheduled announcements whose publish_at has arrived.

    python manage.py publish_due_announcements

Run every minute from cron / Celery beat for punctual go-live; the
announcement API also promotes check-on-read as a safety net, and the
promotion claim is atomic, so overlapping runs cannot double-notify.
"""
from django.core.management.base import BaseCommand

from academic.services.announcement_service import promote_due_announcements


class Command(BaseCommand):
    help = "Publish due scheduled announcements and dispatch their notifications."

    def handle(self, **options):
        count = promote_due_announcements()
        self.stdout.write(self.style.SUCCESS(
            f"Promoted {count} due announcement(s)."))
