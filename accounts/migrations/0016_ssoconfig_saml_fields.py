from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0015_alter_customrole_base_role"),
    ]

    operations = [
        migrations.AddField(
            model_name="ssoconfig",
            name="saml_enabled",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="ssoconfig",
            name="saml_sp_entity_id",
            field=models.CharField(
                blank=True,
                help_text="SP entity ID (our metadata entityID). Defaults to the ACS origin.",
                max_length=255,
            ),
        ),
        migrations.AddField(
            model_name="ssoconfig",
            name="saml_idp_entity_id",
            field=models.CharField(
                blank=True,
                help_text="IdP entity ID (must match the Issuer in assertions).",
                max_length=255,
            ),
        ),
        migrations.AddField(
            model_name="ssoconfig",
            name="saml_sso_url",
            field=models.URLField(
                blank=True,
                help_text="IdP Single Sign-On Service URL (HTTP-Redirect binding).",
                max_length=500,
            ),
        ),
        migrations.AddField(
            model_name="ssoconfig",
            name="saml_idp_certificate",
            field=models.TextField(
                blank=True,
                help_text="IdP X.509 signing certificate (PEM). Public material, not a secret.",
            ),
        ),
        migrations.AddField(
            model_name="ssoconfig",
            name="saml_sp_private_key",
            field=models.TextField(
                blank=True,
                help_text="SP RSA private key (PEM) used to sign AuthnRequests. Optional.",
            ),
        ),
    ]
