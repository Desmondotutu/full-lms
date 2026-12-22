"""Drain queued web-push deliveries.

    python manage.py drain_push_queue [--limit N]

The notify dispatcher drains inline after queueing; this command covers
deliveries queued while no sender ran. When VAPID is unconfigured the
deliveries are marked skipped with the reason — never fake-sent.
"""
from django.core.management.base import BaseCommand

from collaboration.push import drain_push_queue


class Command(BaseCommand):
    help = "Send queued Web Push deliveries (skipped with reason if unconfigured)."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=500)

    def handle(self, **options):
        result = drain_push_queue(limit=options["limit"])
        self.stdout.write(self.style.SUCCESS(
            "Push drain: sent={sent} failed={failed} skipped={skipped} "
            "remaining_non_web={remaining_non_web}".format(**result)))
