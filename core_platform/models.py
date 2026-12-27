"""
Admin-configurable system settings (D3/D5 rulings).
Settings are stored in the database, not code, so admins can adjust them without deployment.
"""
import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

BRAND_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


class AdminSetting(models.Model):
    """
    Key-value store for admin-configurable system rules.
    Use for D3/D5 decisions and similar configuration that may change.
    """
    KEY_CHOICES = [
        ('course_map_covered_rule', 'Course Map Covered Rule (D5)'),
        ('workflow_authoring_roles', 'Workflow Authoring Roles (D3)'),
        ('workflow_custom_events_allowed', 'Allow Custom Workflow Events (D3)'),
        ('virtual_classroom_enabled', 'Virtual Classroom Enabled (D8)'),
        ('migration_mode', 'Migration Mode (D1/D2)'),
        ('blackboard_parity_features', 'Blackboard Parity Features (D9)'),
        ('upload_quotas', 'Upload & Course Storage Quotas (P3 H10)'),
    ]

    key = models.CharField(max_length=100, choices=KEY_CHOICES, unique=True)
    value = models.JSONField(default=dict)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Admin Setting"

    def __str__(self):
        return self.get_key_display()


def get_setting(key: str, default=None):
    """Get a setting value by key."""
    try:
        setting = AdminSetting.objects.get(key=key)
        return setting.value
    except AdminSetting.DoesNotExist:
        return default


def set_setting(key: str, value: dict, user=None):
    """Set or update a setting value."""
    setting, _ = AdminSetting.objects.get_or_create(key=key)
    setting.value = value
    setting.updated_by = user
    setting.save()
    return setting


class PlatformBranding(models.Model):
    """Admin-editable deployment branding (P3 H6) — a singleton row.

    Before this model, branding came only from the ``PLATFORM_NAME`` /
    ``THEME_LOGO_URL`` / ``BRAND_COLOR`` environment variables and the admin
    Branding panel was read-only. The row is seeded from those env defaults
    (data migration + :meth:`load`) and ``/api/platform-info/`` serves the
    DB values, falling back to the env values for any field left blank, so
    an untouched deployment renders exactly as before.
    """

    platform_name = models.CharField(max_length=120, blank=True)
    logo = models.ImageField(upload_to="branding/", null=True, blank=True)
    brand_color = models.CharField(max_length=7, blank=True)
    login_heading = models.CharField(max_length=160, blank=True)
    login_text = models.TextField(blank=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Platform Branding"
        verbose_name_plural = "Platform Branding"

    def __str__(self):
        return self.platform_name or "Platform branding"

    def clean(self):
        super().clean()
        if self.brand_color and not BRAND_COLOR_RE.match(self.brand_color):
            raise ValidationError({
                "brand_color": "Brand colour must be a #rrggbb hex value.",
            })

    def save(self, *args, **kwargs):
        # Singleton: every save lands on pk=1, so a second row can never
        # shadow the live branding.
        self.pk = 1
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        # The singleton is reset by clearing fields, never removed — a
        # missing row would silently revert the deployment to env branding.
        raise ValidationError("Platform branding cannot be deleted; clear its fields instead.")

    @classmethod
    def env_defaults(cls) -> dict:
        """The deployment-env branding this row is seeded from."""
        return {
            "platform_name": getattr(settings, "PLATFORM_NAME", "") or "",
            "brand_color": getattr(settings, "BRAND_COLOR", "") or "",
            "login_heading": "",
            "login_text": "",
        }

    @classmethod
    def load(cls) -> "PlatformBranding":
        """The singleton, created (seeded from env) on first admin access."""
        obj, _ = cls.objects.get_or_create(pk=1, defaults=cls.env_defaults())
        return obj

    @classmethod
    def current(cls) -> "PlatformBranding | None":
        """The singleton if it exists, else None — never writes.

        Public readers (platform-info) use this so a GET cannot create
        rows; they fall back to env values when it returns None.
        """
        try:
            return cls.objects.filter(pk=1).first()
        except Exception:
            # Table not migrated yet (pre-deploy schema) — env fallback.
            return None
