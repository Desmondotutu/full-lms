"""Hospitality & Property models (Module 07, Phase 6).

No tenant id: the platform is single-tenant. No billing, invoice or payment
model: hospitality billing is out of scope (proposal N-06). Assets live here
until the shared inventory asset model (N-05) is built; bookings continue to
use this model through the API, so a later move does not change the API shape.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


def generate_booking_no() -> str:
    return f"BKG-{uuid.uuid4().hex[:10].upper()}"


class Contact(models.Model):
    SEGMENT_CHOICES = [
        ("guest", "Guest"),
        ("vip", "VIP"),
        ("corporate", "Corporate"),
        ("group", "Group"),
        ("trainee", "Trainee"),
        ("other", "Other"),
    ]

    full_name = models.CharField(max_length=200)
    guest_segment = models.CharField(
        max_length=20,
        choices=SEGMENT_CHOICES,
        default="guest",
    )
    phone = models.CharField(max_length=40, blank=True)
    email = models.EmailField(blank=True)
    organization = models.CharField(max_length=160, blank=True)
    nationality = models.CharField(max_length=80, blank=True)
    identity_doc_type = models.CharField(max_length=60, blank=True)
    identity_doc_number = models.CharField(max_length=120, blank=True)
    identity_verified = models.BooleanField(default=False)
    identity_verified_at = models.DateTimeField(null=True, blank=True)
    identity_verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="hospitality_verifications",
    )
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="hospitality_contacts_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "hospitality_contact"
        ordering = ["full_name", "id"]
        indexes = [
            models.Index(fields=["email"]),
            models.Index(fields=["phone"]),
        ]

    def __str__(self):
        return self.full_name

    def clean(self):
        if not (self.full_name or "").strip():
            raise ValidationError({"full_name": "Full name is required."})


class Inquiry(models.Model):
    CHANNEL_CHOICES = [
        ("web", "Website"),
        ("phone", "Phone"),
        ("email", "Email"),
        ("walk_in", "Walk-in"),
    ]
    STAGE_CHOICES = [
        ("new", "New inquiry"),
        ("in_progress", "In progress"),
        ("wants_to_book", "Wants to book"),
        ("resolved_closed", "Resolved / closed"),
    ]

    channel = models.CharField(max_length=12, choices=CHANNEL_CHOICES, default="web")
    subject = models.CharField(max_length=200)
    notes = models.TextField(blank=True)
    received_at = models.DateTimeField(default=timezone.now)
    contact = models.ForeignKey(
        Contact,
        on_delete=models.PROTECT,
        related_name="inquiries",
    )
    stage = models.CharField(
        max_length=20,
        choices=STAGE_CHOICES,
        default="new",
    )
    action_required = models.BooleanField(default=True)
    closed_reason = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="hospitality_inquiries_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "hospitality_inquiry"
        ordering = ["-received_at", "-id"]
        indexes = [
            models.Index(fields=["stage", "action_required"]),
        ]

    def __str__(self):
        return f"{self.subject} ({self.get_stage_display()})"

    def clean(self):
        if not (self.subject or "").strip():
            raise ValidationError({"subject": "Subject is required."})


class HospitalityAsset(models.Model):
    CATEGORY_CHOICES = [
        ("room", "Room"),
        ("suite", "Suite"),
        ("conference", "Conference space"),
        ("av", "Audio-visual equipment"),
        ("equipment", "Equipment"),
    ]
    STATUS_CHOICES = [
        ("available", "Available"),
        ("reserved", "Reserved"),
        ("occupied", "Occupied"),
        ("maintenance", "Maintenance"),
    ]

    name = models.CharField(max_length=200)
    category = models.CharField(
        max_length=20,
        choices=CATEGORY_CHOICES,
        default="room",
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="available",
    )
    rate = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text="Nightly or daily rate in XAF.",
    )
    location = models.CharField(max_length=200, blank=True)
    capacity = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "hospitality_asset"
        ordering = ["category", "name", "id"]
        indexes = [
            models.Index(fields=["status", "category"]),
        ]

    def __str__(self):
        return self.name

    def clean(self):
        if not (self.name or "").strip():
            raise ValidationError({"name": "Asset name is required."})
        if self.rate is not None and self.rate < 0:
            raise ValidationError({"rate": "Rate cannot be negative."})



class Booking(models.Model):
    STAGE_CHOICES = [
        ("pending", "Pending"),
        ("confirmed", "Confirmed"),
        ("checked_in", "Checked in"),
        ("checked_out", "Checked out"),
        ("no_show", "No-show"),
        ("cancelled", "Cancelled"),
    ]
    ARRIVAL_CHOICES = [
        ("pending", "Pending arrival"),
        ("arrived", "Arrived"),
        ("no_show", "No-show"),
    ]
    ACTIVE_STAGES = ("pending", "confirmed", "checked_in")

    booking_no = models.CharField(
        max_length=24,
        unique=True,
        default=generate_booking_no,
        editable=False,
    )
    contact = models.ForeignKey(
        Contact,
        on_delete=models.PROTECT,
        related_name="bookings",
    )
    asset = models.ForeignKey(
        HospitalityAsset,
        on_delete=models.PROTECT,
        related_name="bookings",
    )
    checkin_window_start = models.DateTimeField()
    checkin_window_end = models.DateTimeField()
    arrival_status = models.CharField(
        max_length=12,
        choices=ARRIVAL_CHOICES,
        default="pending",
    )
    stage = models.CharField(
        max_length=16,
        choices=STAGE_CHOICES,
        default="pending",
    )
    training_session_ref = models.CharField(
        max_length=120,
        blank=True,
        help_text="Optional reference to a training session or venue booking (no duplicate session record).",
    )
    trainee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="hospitality_bookings",
    )
    identity_verified = models.BooleanField(default=False)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    checked_in_at = models.DateTimeField(null=True, blank=True)
    checked_out_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    damage_found = models.BooleanField(default=False)
    audit_notes = models.TextField(blank=True)
    audit_recorded_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="hospitality_bookings_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "hospitality_booking"
        ordering = ["-checkin_window_start", "-id"]
        indexes = [
            models.Index(fields=["asset", "stage"], name="hosp_booking_asset_stage"),
            models.Index(fields=["stage", "checkin_window_start"], name="hosp_booking_when"),
        ]

    def __str__(self):
        return self.booking_no or f"Booking #{self.pk}"

    def clean(self):
        if self.checkin_window_end <= self.checkin_window_start:
            raise ValidationError({"checkin_window_end": "Check-out must be after check-in."})

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)



class HousekeepingTask(models.Model):
    TASK_TYPE_CHOICES = [
        ("turnover", "Room turnover"),
        ("maintenance", "Maintenance"),
    ]
    STATUS_CHOICES = [
        ("open", "Open"),
        ("in_progress", "In progress"),
        ("done", "Done"),
    ]

    asset = models.ForeignKey(
        HospitalityAsset,
        on_delete=models.CASCADE,
        related_name="tasks",
    )
    booking = models.ForeignKey(
        Booking,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="tasks",
    )
    task_type = models.CharField(
        max_length=16,
        choices=TASK_TYPE_CHOICES,
        default="turnover",
    )
    status = models.CharField(
        max_length=12,
        choices=STATUS_CHOICES,
        default="open",
    )
    notes = models.TextField(blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="hospitality_tasks_completed",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "hospitality_housekeeping_task"
        ordering = ["status", "-created_at", "-id"]

    def __str__(self):
        return f"{self.get_task_type_display()} — {self.asset.name}"
