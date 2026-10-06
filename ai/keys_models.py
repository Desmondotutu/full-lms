"""
Phase 4 Sprint 23 — multi-key storage, rotation and provider health.

Keys are **never** stored in plaintext: ``_ciphertext`` holds the output
of ``ai.crypto``'s tenant-scoped envelope encryption, exactly as the
Sprint 1 provider registry does. The ``label`` and ``fingerprint``
(prefix + last four) are the only things a human reads; a rotated-out
key is kept ``retired`` for the audit trail, never deleted.
"""

from django.db import models


class ProviderKey(models.Model):
    """One API key for one provider — several may serve at once."""

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        RETIRED = "retired", "Retired"

    provider = models.CharField(max_length=40, db_index=True)
    label = models.CharField(max_length=80, blank=True)
    _ciphertext = models.BinaryField(db_column="ciphertext")
    fingerprint = models.CharField(max_length=20)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.ACTIVE)
    #: Load balancing: keys are tried in ``priority`` order, then round-robin
    #: within the same priority. A key with priority 0 sits out.
    priority = models.PositiveIntegerField(default=1)
    created_by = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.SET_NULL, null=True,
        related_name="ai_provider_keys")
    created_at = models.DateTimeField(auto_now_add=True)
    rotated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["provider", "priority", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "fingerprint"],
                name="uniq_provider_key_fingerprint"),
        ]

    def __str__(self):
        return f"{self.provider} …{self.fingerprint[-4:]} ({self.status})"


class KeyRotationEvent(models.Model):
    """One rotation: which key retired, which took over, and whether any
    request failed in the window. Zero failed requests is the gate."""

    provider = models.CharField(max_length=40, db_index=True)
    old_key = models.ForeignKey(
        ProviderKey, on_delete=models.SET_NULL, null=True,
        related_name="+")
    new_key = models.ForeignKey(
        ProviderKey, on_delete=models.SET_NULL, null=True,
        related_name="+")
    trigger = models.CharField(max_length=40, default="scheduled")
    failed_requests = models.PositiveIntegerField(default=0)
    performed_by = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.SET_NULL, null=True,
        related_name="ai_key_rotations")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class ProviderHealthCheck(models.Model):
    """One probe of one provider: latency and error, for the dashboard."""

    provider = models.CharField(max_length=40, db_index=True)
    ok = models.BooleanField()
    latency_ms = models.PositiveIntegerField(default=0)
    error = models.CharField(max_length=255, blank=True)
    checked_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-checked_at"]
