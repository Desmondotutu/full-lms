"""Scheduled SIS flat-file sync: import users/courses/enrolments CSVs.

Cron example (nightly 02:15):
    15 2 * * *  cd /app && python manage.py sync_sis_flatfile --dir /srv/sis/in

Prints the JSON import report. Exits non-zero when any row errored
(unless --allow-errors) so schedulers/alerting notice partial imports;
rows that succeeded stay imported (the import is idempotent, so fixing
the file and re-running is safe).
"""

import json

from django.core.management.base import BaseCommand, CommandError

from connectors.sis_flatfile import import_sis_directory


class Command(BaseCommand):
    help = "Import SIS flat-files (users.csv, courses.csv, enrolments.csv) from a directory."

    def add_arguments(self, parser):
        parser.add_argument("--dir", required=True,
                            help="Directory containing the SIS CSV files.")
        parser.add_argument("--dry-run", action="store_true",
                            help="Validate and report without writing.")
        parser.add_argument("--allow-errors", action="store_true",
                            help="Exit 0 even if some rows errored.")

    def handle(self, *args, **options):
        try:
            report = import_sis_directory(options["dir"],
                                          dry_run=options["dry_run"])
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(report, indent=2, default=str))
        errors = report["totals"]["error_count"]
        if errors and not options["allow_errors"]:
            raise CommandError(
                f"SIS import finished with {errors} row error(s); "
                "see report above.")
