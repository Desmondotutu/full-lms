"""Seed the TOE system roles into the role catalogue (P3 D1).

Idempotent: run it as often as needed (deploys, fresh databases that
skipped data migrations, catalogue repair). It upserts the eight TOE
posts — Accountable Manager, Head of Training, Quality Manager,
Examination Manager, Chief Instructor, Assessor, Invigilator, Auditor —
and ensures Instructor, Examiner and Learner (``student``) exist.
Permissions come from ``core_platform.rbac.ROLE_PERMISSIONS``; this
command only maintains the catalogue rows the Roles panel lists.
"""
from django.core.management.base import BaseCommand

from accounts.services.role_catalogue import seed_toe_roles


class Command(BaseCommand):
    help = "Seed TOE system roles (idempotent)."

    def handle(self, *args, **options):
        result = seed_toe_roles()
        self.stdout.write(
            "TOE roles seeded: {created} created, {updated} updated, "
            "{total} total.".format(**result)
        )
