"""
Instructor language-pack control with admin approval (§15.1 gap #1).

Blackboard lets an instructor pick a language pack for their course. In UTOP
the tenant default language is admin-only, so an instructor who teaches a
Spanish-language ground school has no path to a Spanish course UI. This model
is that path, gated the way the gap table asks for: the instructor *requests*
a language for their course offering, and a tenant admin approves or rejects
it. An approved request is the offering's active language pack — no extra
"apply" step, because an approval that needs a second mutation to take effect
is two ways to forget.

A request is per (offering, language): re-requesting an already approved pack
is refused, and a rejected request can be re-requested after the admin has
given a reason (the note field carries it back to the instructor).
"""

from django.conf import settings
from django.db import models


class LanguagePackRequest(models.Model):
    """One instructor request to activate a language pack on an offering."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    offering = models.ForeignKey(
        "academic.CourseOffering",
        on_delete=models.CASCADE,
        related_name="language_pack_requests",
        help_text="The course offering the language pack applies to.",
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="language_pack_requests",
    )
    language = models.CharField(
        max_length=10,
        help_text="Language code from settings.LANGUAGES (e.g. 'es').",
    )
    note = models.CharField(
        max_length=500,
        blank=True,
        help_text="The requester's reason, shown to the deciding admin.",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="language_packs_decided",
    )
    decision_note = models.CharField(
        max_length=500,
        blank=True,
        help_text="Reason the admin approved or rejected the request.",
    )
    decided_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "accounts_language_pack_requests"
        ordering = ["-created_at"]
        constraints = [
            # One live request per (offering, language). Rejected rows are
            # exempt: the docstring's "re-request after a rejection with the
            # admin's reason in hand" needs a second row for the same pair.
            models.UniqueConstraint(
                fields=["offering", "language"],
                condition=~models.Q(status="rejected"),
                name="uniq_live_language_pack_request",
            ),
        ]

    def __str__(self):
        return f"{self.offering_id}:{self.language} ({self.status})"
