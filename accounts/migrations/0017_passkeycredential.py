import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0016_ssoconfig_saml_fields"),
    ]

    operations = [
        migrations.CreateModel(
            name="PasskeyCredential",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "name",
                    models.CharField(
                        default="Passkey",
                        help_text="User-chosen label, e.g. 'MacBook Touch ID'.",
                        max_length=100,
                    ),
                ),
                ("credential_id", models.CharField(db_index=True, max_length=1024, unique=True)),
                ("public_key", models.BinaryField()),
                ("sign_count", models.BigIntegerField(default=0)),
                ("transports", models.CharField(blank=True, max_length=200)),
                ("backed_up", models.BooleanField(default=False)),
                ("device_type", models.CharField(blank=True, max_length=50)),
                ("last_used_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="passkey_credentials",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at"],
                "verbose_name": "passkey credential",
                "verbose_name_plural": "passkey credentials",
            },
        ),
    ]
