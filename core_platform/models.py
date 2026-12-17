"""
Admin-configurable system settings (D3/D5 rulings).
Settings are stored in the database, not code, so admins can adjust them without deployment.
"""

from django.conf import settings
from django.db import models


class AdminSetting(models.Model):
    """
    Key-value store for admin-configurable system rules.
    Use for D3/D5 decisions and similar configuration that may change.
    """

    KEY_CHOICES = [
        ("course_map_covered_rule", "Course Map Covered Rule (D5)"),
        ("workflow_authoring_roles", "Workflow Authoring Roles (D3)"),
        ("workflow_custom_events_allowed", "Allow Custom Workflow Events (D3)"),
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
