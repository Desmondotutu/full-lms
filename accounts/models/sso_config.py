"""
OIDC SSO configuration for the single institution.

The app is single-app: every table lives in the one 'public' schema, and
this table holds at most one row — the institution's identity provider
config. There is no tenants.Tenant model (single-app installation).
"""

from django.db import models


class SsoConfig(models.Model):
    """OIDC identity provider configuration for the current schema's tenant."""

    enabled = models.BooleanField(default=False)
    label = models.CharField(
        max_length=100,
        blank=True,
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
        max_length=255,
        default="openid profile email",
        help_text="Space-separated OIDC scopes.",
    )
    default_role = models.CharField(max_length=20, default="student")
    # When False, sign-in only matches existing users (no auto-provisioning).
    allow_jit_provisioning = models.BooleanField(default=True)
    restrict_email_domain = models.CharField(
        max_length=255,
        blank=True,
        help_text="If set (e.g. 'university.edu'), only identities at this domain may sign in.",
    )

    # ── SAML 2.0 binding (Phase 5 §5.3.8 Enterprise Integrations) ──
    # SAML lives on the same per-tenant singleton: a tenant federates through
    # OIDC or SAML, never both at once. All fields are optional so existing
    # OIDC rows are unaffected; saml_enabled gates the SAML flow.
    saml_enabled = models.BooleanField(default=False)
    saml_sp_entity_id = models.CharField(
        max_length=255,
        blank=True,
        help_text="SP entity ID (our metadata entityID). Defaults to the ACS origin.",
    )
    saml_idp_entity_id = models.CharField(
        max_length=255,
        blank=True,
        help_text="IdP entity ID (must match the Issuer in assertions).",
    )
    saml_sso_url = models.URLField(
        max_length=500,
        blank=True,
        help_text="IdP Single Sign-On Service URL (HTTP-Redirect binding).",
    )
    saml_idp_certificate = models.TextField(
        blank=True,
        help_text="IdP X.509 signing certificate (PEM). Public material, not a secret.",
    )
    saml_sp_private_key = models.TextField(
        blank=True,
        help_text="SP RSA private key (PEM) used to sign AuthnRequests. Optional.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "SSO Configuration"
        verbose_name_plural = "SSO Configurations"

    def __str__(self):
        return f"{self.issuer} ({self.client_id})"
