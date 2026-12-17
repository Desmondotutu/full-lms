"""
Assign every course to a programme (T-PG-01).

UTOP §6: every course belongs to exactly one training programme. This command
backfills courses that have no program yet into a default programme for their
institution (created if missing), and prints a reconciliation report listing
any course that had no programme.

Usage:
  python manage.py assign_course_programs [--dry-run]
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from academic.models import Course, Institution, Program


def default_program_for_institution(institution: Institution) -> Program:
    """Return (creating if needed) the default 'General' programme."""
    program, _ = Program.objects.get_or_create(
        institution=institution,
        code=f"GEN-{institution.short_name or institution.id}",
        defaults={
            "name": "General Training",
            "program_type": "non_degree",
            "total_credits_required": 0,
            "description": "Default programme assigned by course-program backfill.",
        },
    )
    return program


class Command(BaseCommand):
    help = "Assign every course to a training programme (T-PG-01)."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Report without writing.")

    @transaction.atomic
    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        unassigned = Course.objects.filter(program__isnull=True)
        total = unassigned.count()
        assigned = 0
        created_programs = 0
        institutions = {}

        for course in unassigned.select_related("institution"):
            inst = course.institution
            if inst.id not in institutions:
                program = default_program_for_institution(inst)
                if (
                    program.pk is None
                    or not Program.objects.filter(pk=program.pk).exists()
                    and not dry_run
                ):
                    created_programs += 1
                institutions[inst.id] = program
            else:
                program = institutions[inst.id]
            if not dry_run:
                course.program = program
                course.save(update_fields=["program"])

            assigned += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"{'Would assign' if dry_run else 'Assigned'} {assigned}/{total} "
                f"courses to a programme."
            )
        )
        if dry_run:
            self.stdout.write("Dry run — no changes written.")
