# Generated for AviatoLMS accessibility checker (WCAG 2.2 AA / Ally parity)

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("academic", "0016_coursefavorite"),
    ]

    operations = [
        migrations.CreateModel(
            name="ContentAccessibilityReport",
            fields=[
                (
                    "id",
                    models.AutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "check_type",
                    models.CharField(
                        choices=[("html", "Rich Text / HTML"), ("document", "Uploaded Document")],
                        max_length=20,
                    ),
                ),
                (
                    "score",
                    models.PositiveSmallIntegerField(
                        default=0, help_text="0–100 accessibility score (100 = perfect)."
                    ),
                ),
                (
                    "issues",
                    models.JSONField(
                        blank=True,
                        default=list,
                        help_text="[{severity, code, message, selector?, line?, fix?}]",
                    ),
                ),
                (
                    "suggestions",
                    models.JSONField(
                        blank=True,
                        default=list,
                        help_text="[{severity, code, message, selector?, fix?} — Ally-style tips.]",
                    ),
                ),
                ("checked_at", models.DateTimeField(auto_now_add=True)),
                (
                    "content_item",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="accessibility_reports",
                        to="academic.contentitem",
                    ),
                ),
                (
                    "checked_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="accessibility_checks_performed",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "ordering": ["-checked_at"],
                "indexes": [
                    models.Index(
                        fields=["content_item", "check_type", "-checked_at"],
                        name="content_acc_content_item_id_53a54d_idx",
                    )
                ],
            },
        ),
    ]
