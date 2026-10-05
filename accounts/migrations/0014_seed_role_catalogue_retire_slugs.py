"""
Seed the built-in system-role catalogue and retire four role slugs.

Role model alignment per docs/role_extract_for_reference.txt Part VII:
`registrar`, `observer`, `authority_inspector` and
`training_center_director` are folded into `transcript_officer`, `guest`,
`compliance_officer` and `tenant_admin`. Each replacement is a permission
superset of what it replaced, so no user loses access — that is the whole
reason these four could be merged at all.

The literals below are deliberately duplicated from
``core_platform.rbac`` rather than imported. Django's rule for data
migrations is that they must not reference app code, because app code
moves and the migration must replay identically years later. The
companion test in tests/security/test_role_model.py asserts these
literals still agree with the live ROLE_PERMISSIONS / RETIRED_ROLE_MAP,
so the duplication cannot drift silently.

``accounts`` is in both SHARED_APPS and TENANT_APPS, so django-tenants
runs this once per schema — the public table and every tenant table each
get their own rows.
"""

from django.db import migrations

# slug -> (display name, scope)
ROLE_CATALOGUE = [
    ("platform_admin", "System Administrator", "system"),
    ("tenant_admin", "Tenant Administrator", "system"),
    ("compliance_officer", "Compliance Officer", "system"),
    ("ai_administrator", "AI Administrator", "system"),
    ("transcript_officer", "Transcript Officer", "system"),
    ("training_coordinator", "Training Coordinator", "system"),
    ("course_admin", "Course Admin", "system"),
    ("user_admin", "User Admin", "system"),
    ("chief_flight_instructor", "Chief Flight Instructor", "system"),
    ("examiner", "Examiner", "system"),
    ("instructor", "Instructor", "system"),
    ("student", "Student", "system"),
    ("guest", "Guest", "system"),
    # Course-scope roles live on academic.TeachingAssignment, not on the
    # user. Recorded so the admin UI can present the full catalogue and
    # label each entry's scope correctly.
    ("course_builder", "Course Builder", "course"),
    ("facilitator", "Facilitator", "course"),
    ("grader", "Grader", "course"),
    ("ta", "Teaching Assistant", "course"),
    ("live_session_host", "Live Session Host", "course"),
    ("assistant", "Assistant (legacy)", "course"),
]

RETIRED = {
    "registrar": "transcript_officer",
    "observer": "guest",
    "authority_inspector": "compliance_officer",
    "training_center_director": "tenant_admin",
}


def seed_catalogue(apps, schema_editor):
    Role = apps.get_model("accounts", "Role")
    for slug, name, scope in ROLE_CATALOGUE:
        Role.objects.update_or_create(
            slug=slug, defaults={"name": name, "scope": scope},
        )


def unseed_catalogue(apps, schema_editor):
    Role = apps.get_model("accounts", "Role")
    Role.objects.filter(slug__in=[s for s, _, _ in ROLE_CATALOGUE]).delete()


def retires_slugs(apps, schema_editor):
    CustomUser = apps.get_model("accounts", "CustomUser")
    for old, new in RETIRED.items():
        # .update() skips save(), which is correct: no signals should
        # fire for a bulk re-point, and nothing here changes passwords.
        CustomUser.objects.filter(role=old).update(role=new)


def restore_slugs(apps, schema_editor):
    """Reverse is lossy by design — four roles merged into four others
    cannot be told apart afterwards. Re-point back to the retired slug
    only where the target is unambiguous, which is every case except
    `tenant_admin` (a real tenant admin and a former training center
    director are indistinguishable). Those rows are left alone rather
    than guessed at; the pre-migration backup is the recovery path."""
    CustomUser = apps.get_model("accounts", "CustomUser")
    unambiguous = {
        "transcript_officer": "registrar",
        "guest": "observer",
    }
    for current, old in unambiguous.items():
        CustomUser.objects.filter(role=current).update(role=old)


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0013_role_catalogue_and_user_roles"),
    ]

    operations = [
        # Not elidable: the catalogue is read by the admin UI, so a
        # squashed history that skipped it would leave a fresh database
        # with an empty role list.
        migrations.RunPython(seed_catalogue, unseed_catalogue),
        migrations.RunPython(retires_slugs, restore_slugs),
    ]
