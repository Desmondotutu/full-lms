"""
GDPR/FERPA privacy models.

These tables live in BOTH the public schema and every tenant schema
(accounts is registered in SHARED_APPS and TENANT_APPS, like the
django-otp device tables and SsoConfig), so every tenant manages its own
consent records and subject requests.
"""
from django.conf import settings
from django.db import models


class ConsentRecord(models.Model):
    """One consent purpose per row, with who/when/how captured."""

    PURPOSES = [
        ("terms", "Terms of service"),
        ("marketing", "Marketing communications"),
        ("analytics", "Product analytics"),
        ("third_party_sharing", "Sharing with third-party tools"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="consent_records",
    )
    purpose = models.CharField(max_length=50, choices=PURPOSES)
    granted = models.BooleanField()
    granted_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    source = models.CharField(
        max_length=50, default="web",
        help_text="Where consent was captured: web, signup, admin, import…",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Consent record"
        verbose_name_plural = "Consent records"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["user", "purpose"], name="uniq_consent_user_purpose"),
        ]

    def __str__(self):
        return f"{self.user} — {self.purpose}: {'granted' if self.granted else 'revoked'}"


class PrivacyRequest(models.Model):
    """Data subject request (export or erasure) with admin approval workflow."""

    REQUEST_TYPES = [
        ("export", "Data export (DSAR access)"),
        ("education_record", "Education record export (FERPA)"),
        ("erasure", "Erasure / right to be forgotten"),
    ]
    STATUS_CHOICES = [
        ("pending", "Pending review"),
        ("in_progress", "Processing"),
        ("completed", "Completed"),
        ("rejected", "Rejected"),
        ("cancelled", "Cancelled by user"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="privacy_requests",
    )
    request_type = models.CharField(max_length=20, choices=REQUEST_TYPES)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    reason = models.TextField(blank=True)

    # Admin review
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="reviewed_privacy_requests",
    )
    review_note = models.TextField(blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    result_path = models.CharField(
        max_length=500, blank=True,
        help_text="Media path of the generated export file (export requests only).",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Privacy request"
        verbose_name_plural = "Privacy requests"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.user} — {self.request_type} ({self.status})"
