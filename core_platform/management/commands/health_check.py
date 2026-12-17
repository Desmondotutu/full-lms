"""
Phase 4 TG-4.4: Health check management command.

Usage:
    python manage.py health_check          # full health check, exits 0 or 1
    python manage.py health_check --json   # machine-readable JSON output

Designed for use in container readiness probes and CI pipeline checks.
Exits 0 if all components healthy/degraded, 1 if any unhealthy.
"""

import json
import sys

from django.core.management.base import BaseCommand

from core_platform.observability import health_check as run_health_check


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument("--json", action="store_true", help="Output as JSON")

    def handle(self, **options):
        result = run_health_check()

        if options["json"]:
            self.stdout.write(json.dumps(result, indent=2, default=str))
        else:
            overall = result["status"].upper()
            if result["status"] == "healthy":
                self.stdout.write(self.style.SUCCESS(f"Overall: {overall}"))
            elif result["status"] == "degraded":
                self.stdout.write(self.style.WARNING(f"Overall: {overall}"))
            else:
                self.stdout.write(self.style.ERROR(f"Overall: {overall}"))

            for comp_name, comp_data in result["components"].items():
                s = comp_data.get("status", "unknown")
                style = (
                    self.style.SUCCESS
                    if s == "healthy"
                    else self.style.WARNING
                    if s in ("degraded", "unknown")
                    else self.style.ERROR
                )
                self.stdout.write(
                    f"  {comp_name:12s} → {style(s)}"
                    + (f" ({comp_data.get('error', '')})" if s != "healthy" else "")
                )

        sys.exit(0 if result["status"] != "unhealthy" else 1)
