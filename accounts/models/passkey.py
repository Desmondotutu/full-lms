"""
Passkey (WebAuthn/FIDO2) credentials — Sprint 29.

Complements TOTP MFA (django-otp devices): a user may hold passkeys, a
confirmed TOTP device, or both. Passkey assertions are accepted as the
second factor during an mfa_pending login session (same trust level as a
TOTP verify), and enrollment is gated behind an already-verified session.

Single-app installation: this table lives in the one 'public' schema
alongside everything else.

public_key stores the raw COSE key bytes returned by the webauthn library's
verify_registration_response; verify_authentication_response consumes the
same bytes, so we never need to convert to/from SPKI.
"""

from django.conf import settings
from django.db import models


class PasskeyCredential(models.Model):
    """A single WebAuthn credential registered by a user."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="passkey_credentials",
    )
    name = models.CharField(
        max_length=100,
        default="Passkey",
        help_text="User-chosen label, e.g. 'MacBook Touch ID'.",
    )
    # base64url-encoded credential ID (raw IDs are ≤1023 bytes per spec)
    credential_id = models.CharField(max_length=1024, unique=True, db_index=True)
    # Raw COSE public key bytes as returned by verify_registration_response
    public_key = models.BinaryField()
    # Single-use assertion replay protection: bump on each successful use
    sign_count = models.BigIntegerField(default=0)
    # Comma-separated transports reported at registration (usb, nfc, ble,
    # internal, hybrid)
    transports = models.CharField(max_length=200, blank=True)
    # True when the authenticator reports the credential is synced to a
    # cloud backup (multi-device credentials)
    backed_up = models.BooleanField(default=False)
    # webauthn-lib's reported credential device type, e.g. "singleDevice"
    device_type = models.CharField(max_length=50, blank=True)
    # Legacy USB/NFC devices only: last assertion timestamp
    last_used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "passkey credential"
        verbose_name_plural = "passkey credentials"

    def __str__(self) -> str:
        return f"{self.user.email}: {self.name}"
