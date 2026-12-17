"""
Suggested-feature 3.2 management hook: run the offering auto-freeze from the
CLI (ops/cron friendly and unit-testable without a broker):

    python manage.py freeze_completed_offerings [--grace-days N] [--dry-run]
"""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from academic.tasks import DEFAULT_GRACE_DAYS, freeze_offerings_for_ended_terms


class Command(BaseCommand):
    help = (
        "Transition offerings whose term has ended (plus grace period) into "
        "the 'complete' read-only state. Same logic as the Celery Beat task."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--grace-days",
            type=int,
            default=DEFAULT_GRACE_DAYS,
            help=f"Days after term end_date before freezing (default {DEFAULT_GRACE_DAYS}).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would be frozen without changing anything.",
        )

    def handle(self, **options):
        grace_days: int = options["grace_days"]
        now = timezone.now()
        cutoff = (now - timedelta(days=grace_days)).date()
        if options["dry_run"]:
            from academic.models import CourseOffering

            candidates = CourseOffering.objects.filter(
                status__in=("open", "closed"),
                term__end_date__lt=cutoff,
            ).count()
            self.stdout.write(
                f"Dry run: {candidates} offering(s) would be frozen "
                f"(cutoff {cutoff}, grace {grace_days} days)."
            )
            return

        summary = freeze_offerings_for_ended_terms(grace_days=grace_days, now=now)
        self.stdout.write(
            self.style.SUCCESS(
                f"Froze {summary['frozen_count']} offering(s) "
                f"(cutoff {summary['cutoff_date']}, grace {grace_days} days)."
            )
        )
