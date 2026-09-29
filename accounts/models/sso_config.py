"""
Per-tenant OIDC SSO configuration.

This table is created in BOTH the public schema and every tenant schema
(accounts is registered in SHARED_APPS and TENANT_APPS, like the
django-otp device tables). Each schema holds at most one configuration row:

- In a tenant schema, the row is that tenant's identity provider config.
  The schema itself is the tenant boundary — no FK to tenants.Tenant is
  needed (and would be unresolvable during tenant-schema migrations, since
  tenants_tenant only exists in public while search_path excludes it).
- In the public schema the table exists but is unused (public is the
  platform schema; SSO sign-in targets institutions).
"""
from django.db import models


class SsoConfig(models.Model):
    """OIDC identity provider configuration for the current schema's tenant."""

    enabled = models.BooleanField(default=False)
    label = models.CharField(
        max_length=100, blank=True,
        help_text="Button text, e.g. 'Sign in with University SSO'.",
    )
    issuer = models.URLField(
        max_length=500,
        help_text="OIDC issuer identifier, e.g. https://idp.university.edu",
    )
    client_id = models.CharField(max_length=255, blank=True)
    client_secret = models.CharField(max_length=500, blank=True)
    # Optional: discovered automatically from {issuer}/.well-known/openid-configuration
    authorization_endpoint = models.URLField(max_length=500, blank=True)
    token_endpoint = models.URLField(max_length=500, blank=True)
    userinfo_endpoint = models.URLField(max_length=500, blank=True)
    jwks_uri = models.URLField(max_length=500, blank=True)
    scopes = models.CharField(
        max_length=255, default="openid profile email",
        help_text="Space-separated OIDC scopes.",
    )
    default_role = models.CharField(max_length=20, default="student")
    # When False, sign-in only matches existing users (no auto-provisioning).
    allow_jit_provisioning = models.BooleanField(default=True)
    restrict_email_domain = models.CharField(
        max_length=255, blank=True,
        help_text="If set (e.g. 'university.edu'), only identities at this domain may sign in.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "SSO Configuration"
        verbose_name_plural = "SSO Configurations"

    def __str__(self):
        return f"{self.issuer} ({self.client_id})"
