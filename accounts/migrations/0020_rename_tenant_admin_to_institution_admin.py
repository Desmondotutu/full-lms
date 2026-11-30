"""
Rename the ``tenant_admin`` role slug to ``institution_admin``.

Part of the single-app naming cleanup: the role formerly called
``tenant_admin`` is now ``institution_admin``, matching the /institution-admin/
admin site path and the ``create_institution_admin`` user-creator.

What this migration rewrites (forward):
- accounts_role: slug "tenant_admin" -> "institution_admin", name updated.
- accounts_customuser.role: "tenant_admin" -> "institution_admin".
- accounts_customrole.base_role: "tenant_admin" -> "institution_admin" (if set).

This migration deliberately does NOT touch the scope enums
(AIFeatureFlag.scope, AIBudget.scope, CertificateTemplate.scope); those
remain "tenant" for now and are deliberately deferred to a separate
data-migration with a rollout window.

Django data migrations must not import app code, so every literal below is
duplicated from core_platform.rbac / accounts.models.custom_user rather than
imported. The companion assertion in tests/security/test_role_model.py keeps
the duplication honest.
"""
from django.db import migrations


#: Forward mapping of old slug -> new slug (role column values).
ROLE_SLUG_RENAME = {
    "tenant_admin": "institution_admin",
}

#: Role catalogue row: old slug -> (new slug, new display name).
ROLE_CATALOGUE_RENAME = {
    "tenant_admin": ("institution_admin", "Institution Administrator"),
}


def rename_roles(apps, schema_editor):
    Role = apps.get_model("accounts", "Role")
    CustomUser = apps.get_model("accounts", "CustomUser")
    CustomRole = apps.get_model("accounts", "CustomRole")

    # 1. Role catalogue row (slug + display name).
    for old_slug, (new_slug, new_name) in ROLE_CATALOGUE_RENAME.items():
        Role.objects.filter(slug=old_slug).update(
            slug=new_slug,
            name=new_name,
        )

    # 2. Every user whose primary role was the old slug.
    for old_slug, new_slug in ROLE_SLUG_RENAME.items():
        updated = CustomUser.objects.filter(role=old_slug).update(role=new_slug)
        if updated == 0:
            # Fresh DB with no seeded users — not an error, just nothing to do.
            pass

    # 3. CustomRole.base_role, if any row still points at the old slug.
    for old_slug, new_slug in ROLE_SLUG_RENAME.items():
        CustomRole.objects.filter(base_role=old_slug).update(base_role=new_slug)


def restore_roles(apps, schema_editor):
    Role = apps.get_model("accounts", "Role")
    CustomUser = apps.get_model("accounts", "CustomUser")
    CustomRole = apps.get_model("accounts", "CustomRole")

    # Reverse the three rewrites. Reversible by construction because the
    # rename is a bijection on the affected rows (there is exactly one Role
    # row for the slug, and the user/customrole updates are symmetric).
    for new_slug, (old_slug, old_name) in {
        new: (old, old_name)
        for old, (new, old_name) in ROLE_CATALOGUE_RENAME.items()
    }.items():
        Role.objects.filter(slug=new_slug, name__startswith="Institution Admin").update(
            slug=old_slug,
            name=old_name,
        )
        # Fallback: if the name was already changed by something else, still
        # re-point the slug for the row that currently holds the new slug.
        # Only do this when there is exactly one such row, to avoid clobbering
        # a genuinely distinct role that happens to share the new slug.
        rows = Role.objects.filter(slug=new_slug)
        if rows.count() == 1 and rows.first().slug == new_slug:
            rows.update(slug=old_slug)

    for old_slug, new_slug in ROLE_SLUG_RENAME.items():
        CustomUser.objects.filter(role=new_slug).update(role=old_slug)
        CustomRole.objects.filter(base_role=new_slug).update(base_role=old_slug)


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0019_alter_languagepackrequest_unique_together_and_more"),
    ]

    operations = [
        migrations.RunPython(rename_roles, restore_roles),
    ]
