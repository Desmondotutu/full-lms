"""Seed the grading-scale presets for an institution (idempotent).

Creates/updates the Standard 4.0 letter scale (passing from the TOE
70% pass mark, set as the institution default), the CBTA/DG 80%
pass/fail preset, and the Competence schema. Safe to re-run: preset
rows are updated in place, never duplicated.

Usage:
    python manage.py seed_grading_scales [--institution-id N]
"""
from django.core.management.base import BaseCommand, CommandError

from academic.models import Institution
from academic.services.grading_scale_presets import ensure_grading_scale_presets


class Command(BaseCommand):
    help = "Seed grading-scale presets (letter @70, CBTA/DG 80%, competence)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--institution-id", type=int, default=None,
            help="Institution to seed (default: the first institution).",
        )

    def handle(self, *args, **options):
        institution_id = options["institution_id"]
        if institution_id is not None:
            institution = Institution.objects.filter(pk=institution_id).first()
            if institution is None:
                raise CommandError(f"No institution with id {institution_id}.")
        else:
            institution = Institution.objects.order_by("id").first()
            if institution is None:
                raise CommandError(
                    "No institution exists yet; seed the institution first "
                    "(e.g. seed_tenant_data)."
                )
        scales = ensure_grading_scale_presets(institution)
        for scale in scales.values():
            self.stdout.write(
                f"  {scale.name} ({scale.scale_type}, "
                f"{scale.grade_points.count()} bands"
                f"{', default' if scale.is_default else ''})"
            )
        self.stdout.write(self.style.SUCCESS(
            f"Grading-scale presets seeded for {institution.name}."
        ))
