"""
Alert pilots whose licence, medical, type rating or proficiency check
expires soon (Phase 2, Sprint 11 — certification/licensing).

Runs from Celery beat or cron; the scan itself lives in
``aviation.services.licensing.send_expiry_alerts`` so the API endpoint
and this command can never drift apart.

Usage:
    python manage.py alert_licence_expiry --horizon-days=30
    python manage.py alert_licence_expiry --dry-run
"""

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = (
        "Alert pilots, their instructors and the coordinators about "
        "licence/medical/type-rating expiries inside the horizon."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--horizon-days",
            type=int,
            default=30,
            help="Warn this many days before expiry (default 30).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would be sent without sending.",
        )

    def handle(self, *args, **options):
        from aviation.services.licensing import send_expiry_alerts

        summary = send_expiry_alerts(
            horizon_days=options["horizon_days"],
            actor=None,
            dry_run=options["dry_run"],
        )
        verb = "would alert" if options["dry_run"] else "alerted"
        self.stdout.write(
            self.style.SUCCESS(
                f"Scanned currency: {summary['pilots']} pilot(s) with expiries "
                f"within {summary['horizon_days']} days — {verb} "
                f"{summary['alerts']} recipient(s)."
            )
        )
