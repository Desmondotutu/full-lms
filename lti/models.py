"""
LTI 1.3 platform support — AviatoLMS acts as the **platform** and launches
external **tools** (publishers, labs, proctoring) from inside a course.

Standards implemented (1EdTech LTI 1.3 core + services):
- Core launch: OIDC third-party-initiated login (login initiation endpoint →
  tool authorization request → platform-signed id_token via form_post),
  platform JWKS for tool-side validation.
- Deep Linking 2.0: instructors pick content in the tool; the returned
  signed content-items message is validated and stored per deployment.
- AGS (Assignment and Grade Services): platform exposes lineitems + scores
  so tools can send grades back; tool obtains an access token via
  client_credentials with private_key_jwt.
- NRPS (Names and Role Provisioning Services): platform exposes the
  membership of the launched offering so tools can roster students.

Placement: external tools are institution-scoped (a tool registered in one
institution must not launch from another); tool registrations carry the
institution linkage at the data level.
"""

import secrets
import uuid

from django.db import models
from django.utils import timezone


def _default_tool_client_id() -> str:
    return f"tool-{uuid.uuid4().hex[:12]}"


def _default_deployment_id() -> str:
    return uuid.uuid4().hex


def _generate_key_pair() -> tuple[str, str]:
    """Generate an RSA keypair for signing platform id_tokens.

    Returns (private_pem, public_pem). Stored in plaintext in dev; in
    production the private key should live in a secrets manager — swap the
    storage here without touching consumers.
    """
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()
    public_pem = (
        private_key.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode()
    )
    return private_pem, public_pem


class LtiPlatformConfig(models.Model):
    """Per-tenant platform identity used when launching tools.

    One row per schema. The RSA keypair signs this tenant's LTI id_tokens;
    the key_id (kid) lets tools select the right key from the JWKS endpoint
    when keys rotate.
    """

    issuer = models.CharField(
        max_length=255, blank=True, help_text="Platform issuer (defaults to the tenant origin)."
    )
    client_id = models.CharField(
        max_length=255,
        blank=True,
        help_text="Platform client_id presented to tools (defaults to the tenant subdomain).",
    )
    key_id = models.CharField(max_length=64, unique=True, editable=False)
    private_key = models.TextField(editable=False)
    public_key = models.TextField(editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    rotated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "LTI platform configuration"
        verbose_name_plural = "LTI platform configurations"

    def __str__(self):
        return f"LTI platform {self.client_id or '(default)'}"

    def save(self, *args, **kwargs):
        if not self.key_id:
            self.key_id = uuid.uuid4().hex[:16]
        if not self.private_key or not self.public_key:
            self.private_key, self.public_key = _generate_key_pair()
        super().save(*args, **kwargs)

    @classmethod
    def get_solo(cls):
        config = cls.objects.first()
        if config is None:
            config = cls.objects.create()
        return config


class LtiTool(models.Model):
    """An external tool registered with this tenant's platform."""

    name = models.CharField(max_length=255)
    # The tool's identifiers for this platform (issued during registration)
    client_id = models.CharField(
        max_length=255,
        unique=True,
        default=_default_tool_client_id,
        help_text="OAuth2 client_id the tool uses for service tokens.",
    )
    # OIDC login initiation on the TOOL side
    oidc_initiation_url = models.URLField(max_length=500)
    # Where the tool expects launch id_tokens POSTed (form_post target)
    launch_url = models.URLField(max_length=500)
    # Tool's public keys (JWKS URL preferred; inline PEM fallback for static keys)
    jwks_url = models.URLField(max_length=500, blank=True)
    public_key = models.TextField(blank=True)
    # Deep Linking: where the tool POSTs its content selection back
    deep_linking_url = models.URLField(max_length=500, blank=True)
    # Services the tool may call on the platform
    allow_ags = models.BooleanField(
        default=True, help_text="Assignment & Grade Service (grade passback)."
    )
    allow_nrps = models.BooleanField(default=True, help_text="Names & Roles service (roster).")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "LTI tool"
        verbose_name_plural = "LTI tools"

    def __str__(self):
        return self.name


class LtiDeployment(models.Model):
    """A tool placed into a specific course offering (a 'deployment')."""

    tool = models.ForeignKey(LtiTool, on_delete=models.CASCADE, related_name="deployments")
    course_offering = models.ForeignKey(
        "academic.CourseOffering", on_delete=models.CASCADE, related_name="lti_deployments"
    )
    deployment_id = models.CharField(max_length=255, default=_default_deployment_id)
    created_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="lti_deployments_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "LTI deployment"
        verbose_name_plural = "LTI deployments"
        unique_together = [("tool", "course_offering")]

    def __str__(self):
        return f"{self.tool.name} @ offering {self.course_offering_id}"


class LtiLineItem(models.Model):
    """AGS lineitem: a gradebook column the tool may write scores into.

    Optionally linked to an internal AssessmentComponent so tool scores flow
    into the gradebook; unlinked lineitems only record tool-side data.
    """

    deployment = models.ForeignKey(
        LtiDeployment, on_delete=models.CASCADE, related_name="line_items"
    )
    assessment_component = models.ForeignKey(
        "academic.AssessmentComponent",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="lti_line_items",
    )
    score_maximum = models.DecimalField(max_digits=7, decimal_places=2, default=100)
    label = models.CharField(max_length=255, blank=True)
    resource_id = models.CharField(max_length=255, blank=True)
    resource_link_id = models.CharField(max_length=255, blank=True)
    tag = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "LTI line item"
        verbose_name_plural = "LTI line items"

    def __str__(self):
        return self.label or f"lineitem {self.id}"


class LtiResourceLink(models.Model):
    """A piece of content launched by students — either direct (tool launch)
    or created via Deep Linking and stored for reuse."""

    CONTENT_TYPES = [
        ("ltiResourceLink", "LTI resource link"),
        ("link", "External link"),
        ("html", "HTML fragment"),
        ("file", "File"),
    ]

    deployment = models.ForeignKey(
        LtiDeployment, on_delete=models.CASCADE, related_name="resource_links"
    )
    content_type = models.CharField(max_length=30, choices=CONTENT_TYPES, default="ltiResourceLink")
    title = models.CharField(max_length=255, blank=True)
    url = models.CharField(max_length=1000, blank=True)
    html = models.TextField(blank=True)
    # The tool's own identifier for deep-linked content (resource_link.id in launches)
    tool_resource_id = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "LTI resource link"
        verbose_name_plural = "LTI resource links"
        ordering = ["-created_at"]

    def __str__(self):
        return self.title or self.url or f"resource {self.id}"


class LtiLaunchRecord(models.Model):
    """Audit trail of every launch (who, which tool, when, which role)."""

    tool = models.ForeignKey(LtiTool, on_delete=models.CASCADE, related_name="launches")
    user = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="lti_launches",
    )
    course_offering = models.ForeignKey(
        "academic.CourseOffering",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="lti_launches",
    )
    lti_roles = models.JSONField(default=list)
    context_label = models.CharField(max_length=255, blank=True)
    launched_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "LTI launch record"
        verbose_name_plural = "LTI launch records"
        ordering = ["-launched_at"]

    def __str__(self):
        return f"{self.tool.name} launch by {self.user}"


# OpenID state/nonce storage for the login-initiation dance (short TTL rows
# rather than cache, so multi-worker dev is correct without sticky sessions).
class Lti_oidc_state(models.Model):
    state = models.CharField(max_length=128, unique=True)
    nonce = models.CharField(max_length=128)
    tool = models.ForeignKey(LtiTool, on_delete=models.CASCADE, related_name="oidc_states")
    user = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.CASCADE, related_name="lti_oidc_states"
    )
    deployment = models.ForeignKey(
        LtiDeployment, on_delete=models.CASCADE, related_name="oidc_states"
    )
    deep_linking = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "LTI OIDC state"
        verbose_name_plural = "LTI OIDC states"

    def is_expired(self) -> bool:
        return timezone.now() - self.created_at > timezone.timedelta(minutes=10)

    @staticmethod
    def new_token(nbytes: int = 32) -> str:
        return secrets.token_urlsafe(nbytes)


# ---------------------------------------------------------------------------
# Live classroom (Phase 3, Sprint 17). Imported for Django's model registry,
# not for re-export convenience — a model Django cannot see is a migration
# that silently does not exist.
# ---------------------------------------------------------------------------

from .models_live import (  # noqa: E402,F401
    LiveAttendance,
    LiveProvider,
    LiveRecording,
    LiveSession,
)

__all__ = [
    "LtiPlatformConfig",
    "LtiTool",
    "LtiDeployment",
    "LtiLineItem",
    "LtiResourceLink",
    "LtiLaunchRecord",
    "Lti_oidc_state",
    "LiveProvider",
    "LiveSession",
    "LiveAttendance",
    "LiveRecording",
]
