"""Hospitality & Property services (Module 07).

The service layer owns every state transition so the API, the admin and a
future workflow rule share one implementation. All transitions are audited.
Booking writes lock the asset row, so two confirmations cannot both reserve
the same asset.
"""

from __future__ import annotations

import datetime

from django.db import transaction
from django.utils import timezone

from hospitality.models import (
    Booking,
    Contact,
    HospitalityAsset,
    HousekeepingTask,
    Inquiry,
)

ACTIVE_STAGES = ("pending", "confirmed", "checked_in")


def _audit(action, target_type, target_id, actor, **metadata):
    try:
        from core_platform.audit import AuditLogger

        AuditLogger().log(
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=target_id,
            metadata=metadata,
        )
    except Exception:
        # Audit failure must never roll back a hospitality write.
        pass


def upsert_contact(*, full_name, email="", phone="", actor=None, **fields):
    """Return an existing contact for the same email/phone, else create one."""
    email = (email or "").strip().lower()
    phone = (phone or "").strip()
    existing = None
    if email:
        existing = Contact.objects.filter(email__iexact=email).first()
    if existing is None and phone:
        existing = Contact.objects.filter(phone=phone).first()
    if existing is not None:
        changed = []
        if full_name.strip() and existing.full_name != full_name.strip():
            existing.full_name = full_name.strip()
            changed.append("full_name")
        for key, value in fields.items():
            if value not in (None, "") and getattr(existing, key) != value:
                setattr(existing, key, value)
                changed.append(key)
        if changed:
            existing.save(update_fields=changed + ["updated_at"])
        return existing, False
    create_fields = dict(fields)
    create_fields.pop("created_by", None)
    contact = Contact.objects.create(
        full_name=full_name.strip(),
        email=email,
        phone=phone,
        created_by=actor,
        **create_fields,
    )
    return contact, True


def verify_contact_identity(contact, *, doc_type, doc_number, actor, now=None):
    doc_type = (doc_type or "").strip()
    doc_number = (doc_number or "").strip()
    if not doc_type or not doc_number:
        raise ValueError("Record the identity document type and number.")
    with transaction.atomic():
        contact = Contact.objects.select_for_update().get(pk=contact.pk)
        contact.identity_doc_type = doc_type
        contact.identity_doc_number = doc_number
        contact.identity_verified = True
        contact.identity_verified_at = now or timezone.now()
        contact.identity_verified_by = actor
        contact.save(
            update_fields=[
                "identity_doc_type",
                "identity_doc_number",
                "identity_verified",
                "identity_verified_at",
                "identity_verified_by",
                "updated_at",
            ]
        )
    _audit(
        "hospitality.identity_verified",
        "contact",
        contact.id,
        actor,
        doc_type=doc_type,
    )
    return contact


INQUIRY_TRANSITIONS = {
    "new": {"in_progress", "resolved_closed"},
    "in_progress": {"wants_to_book", "resolved_closed"},
    "wants_to_book": {"resolved_closed"},
    "resolved_closed": set(),
}


def create_inquiry(*, contact, subject, channel="web", notes="", actor=None):
    subject = (subject or "").strip()
    if not subject:
        raise ValueError("Subject is required.")
    inquiry = Inquiry.objects.create(
        contact=contact,
        subject=subject,
        channel=channel,
        notes=notes,
        created_by=actor,
    )
    _audit(
        "hospitality.inquiry_created",
        "inquiry",
        inquiry.id,
        actor,
        channel=channel,
        contact_id=contact.id,
    )
    return inquiry


def triage_inquiry(inquiry, *, stage, actor, closed_reason="", now=None):
    with transaction.atomic():
        inquiry = Inquiry.objects.select_for_update().get(pk=inquiry.pk)
        if stage not in INQUIRY_TRANSITIONS.get(inquiry.stage, set()):
            raise ValueError(f"Cannot move an inquiry from {inquiry.stage} to {stage}.")
        inquiry.stage = stage
        inquiry.action_required = stage in ("in_progress", "wants_to_book")
        if stage == "resolved_closed":
            inquiry.closed_reason = closed_reason
            inquiry.action_required = False
        inquiry.save(
            update_fields=[
                "stage",
                "action_required",
                "closed_reason",
                "updated_at",
            ]
        )
    _audit(
        "hospitality.inquiry_triaged",
        "inquiry",
        inquiry.id,
        actor,
        stage=stage,
        closed_reason=closed_reason,
    )
    return inquiry


def _overlapping_bookings(asset, start, end, exclude_id=None):
    qs = Booking.objects.filter(
        asset=asset,
        stage__in=ACTIVE_STAGES,
        checkin_window_start__lt=end,
        checkin_window_end__gt=start,
    )
    if exclude_id is not None:
        qs = qs.exclude(pk=exclude_id)
    return qs


def create_booking(
    *,
    contact,
    asset,
    checkin_window_start,
    checkin_window_end,
    actor,
    training_session_ref="",
    trainee=None,
    notes="",
):
    if checkin_window_end <= checkin_window_start:
        raise ValueError("Check-out must be after check-in.")
    with transaction.atomic():
        asset = HospitalityAsset.objects.select_for_update().get(pk=asset.pk)
        if not asset.is_active:
            raise ValueError("This asset is not active.")
        if asset.status == "maintenance":
            raise ValueError("This asset is under maintenance.")
        if _overlapping_bookings(
            asset,
            checkin_window_start,
            checkin_window_end,
        ).exists():
            raise ValueError("This asset is already booked for an overlapping date.")
        booking = Booking.objects.create(
            contact=contact,
            asset=asset,
            checkin_window_start=checkin_window_start,
            checkin_window_end=checkin_window_end,
            training_session_ref=training_session_ref,
            trainee=trainee,
            notes=notes,
            created_by=actor,
        )
    _audit(
        "hospitality.booking_created",
        "booking",
        booking.id,
        actor,
        asset=asset.name,
        contact_id=contact.id,
    )
    return booking


def confirm_booking(booking, actor, now=None):
    now = now or timezone.now()
    with transaction.atomic():
        booking = Booking.objects.select_for_update().get(pk=booking.pk)
        if booking.stage != "pending":
            raise ValueError("Only a pending booking can be confirmed.")
        asset = HospitalityAsset.objects.select_for_update().get(
            pk=booking.asset_id,
        )
        if asset.status == "maintenance":
            raise ValueError("This asset is under maintenance.")
        if _overlapping_bookings(
            asset,
            booking.checkin_window_start,
            booking.checkin_window_end,
            exclude_id=booking.id,
        ).exists():
            raise ValueError("This asset is already booked for an overlapping date.")
        if asset.status not in ("available", "reserved"):
            raise ValueError(f"Asset is not available ({asset.status}).")
        booking.stage = "confirmed"
        booking.confirmed_at = now
        booking.save(update_fields=["stage", "confirmed_at", "updated_at"])
        asset.status = "reserved"
        asset.save(update_fields=["status", "updated_at"])
    _audit(
        "hospitality.booking_confirmed",
        "booking",
        booking.id,
        actor,
        asset=asset.name,
    )
    return booking


def checkin_booking(booking, actor, now=None):
    now = now or timezone.now()
    with transaction.atomic():
        booking = Booking.objects.select_for_update().get(pk=booking.pk)
        if booking.stage != "confirmed":
            raise ValueError("Only a confirmed booking can be checked in.")
        contact = booking.contact
        if not contact.identity_verified:
            raise ValueError(
                "Identity verification is required before check-in. "
                "Record the government photo ID, or escalate to the Duty Manager."
            )
        asset = HospitalityAsset.objects.select_for_update().get(
            pk=booking.asset_id,
        )
        booking.stage = "checked_in"
        booking.arrival_status = "arrived"
        booking.identity_verified = True
        booking.checked_in_at = now
        booking.save(
            update_fields=[
                "stage",
                "arrival_status",
                "identity_verified",
                "checked_in_at",
                "updated_at",
            ]
        )
        asset.status = "occupied"
        asset.save(update_fields=["status", "updated_at"])
    _audit(
        "hospitality.booking_checked_in",
        "booking",
        booking.id,
        actor,
        asset=asset.name,
        identity_doc_type=contact.identity_doc_type,
    )
    return booking


def checkout_booking(
    booking,
    actor,
    *,
    damage_found=False,
    audit_notes="",
    now=None,
):
    now = now or timezone.now()
    if damage_found and not (audit_notes or "").strip():
        raise ValueError("Describe the damage or missing item.")
    with transaction.atomic():
        booking = Booking.objects.select_for_update().get(pk=booking.pk)
        if booking.stage != "checked_in":
            raise ValueError("Only a checked-in booking can be checked out.")
        asset = HospitalityAsset.objects.select_for_update().get(
            pk=booking.asset_id,
        )
        booking.stage = "checked_out"
        booking.damage_found = damage_found
        booking.audit_notes = audit_notes
        booking.audit_recorded_at = now
        booking.checked_out_at = now
        booking.save(
            update_fields=[
                "stage",
                "damage_found",
                "audit_notes",
                "audit_recorded_at",
                "checked_out_at",
                "updated_at",
            ]
        )
        asset.status = "maintenance" if damage_found else "available"
        asset.save(update_fields=["status", "updated_at"])
        HousekeepingTask.objects.create(
            asset=asset,
            booking=booking,
            task_type="maintenance" if damage_found else "turnover",
            notes=audit_notes if damage_found else "Post-checkout turnover and damage audit.",
        )
    _audit(
        "hospitality.booking_checked_out",
        "booking",
        booking.id,
        actor,
        asset=asset.name,
        damage_found=damage_found,
    )
    return booking


def no_show_booking(booking, actor, now=None):
    now = now or timezone.now()
    with transaction.atomic():
        booking = Booking.objects.select_for_update().get(pk=booking.pk)
        if booking.stage != "confirmed":
            raise ValueError("Only a confirmed booking can become a no-show.")
        if booking.checkin_window_end > now:
            raise ValueError("The check-in window has not ended yet.")
        asset = HospitalityAsset.objects.select_for_update().get(
            pk=booking.asset_id,
        )
        booking.stage = "no_show"
        booking.arrival_status = "no_show"
        booking.save(update_fields=["stage", "arrival_status", "updated_at"])
        if asset.status == "reserved":
            asset.status = "available"
            asset.save(update_fields=["status", "updated_at"])
    _audit(
        "hospitality.booking_no_show",
        "booking",
        booking.id,
        actor,
        asset=asset.name,
    )
    return booking


def cancel_booking(booking, actor, reason="", now=None):
    now = now or timezone.now()
    with transaction.atomic():
        booking = Booking.objects.select_for_update().get(pk=booking.pk)
        if booking.stage not in ("pending", "confirmed"):
            raise ValueError("Only a pending or confirmed booking can be cancelled.")
        asset = HospitalityAsset.objects.select_for_update().get(
            pk=booking.asset_id,
        )
        booking.stage = "cancelled"
        booking.cancelled_at = now
        booking.notes = f"{booking.notes}\nCancelled: {reason}".strip() if reason else booking.notes
        booking.save(update_fields=["stage", "cancelled_at", "notes", "updated_at"])
        if asset.status == "reserved":
            asset.status = "available"
            asset.save(update_fields=["status", "updated_at"])
    _audit(
        "hospitality.booking_cancelled",
        "booking",
        booking.id,
        actor,
        reason=reason,
    )
    return booking


def reserve_asset(asset, actor):
    with transaction.atomic():
        asset = HospitalityAsset.objects.select_for_update().get(pk=asset.pk)
        if asset.status != "available":
            raise ValueError(f"Asset is not available ({asset.status}).")
        asset.status = "reserved"
        asset.save(update_fields=["status", "updated_at"])
    _audit("hospitality.asset_reserved", "asset", asset.id, actor)
    return asset


def release_asset(asset, actor):
    with transaction.atomic():
        asset = HospitalityAsset.objects.select_for_update().get(pk=asset.pk)
        if asset.status == "occupied":
            raise ValueError("Check the booking out before releasing the asset.")
        if asset.status == "available":
            return asset
        asset.status = "available"
        asset.save(update_fields=["status", "updated_at"])
    _audit("hospitality.asset_released", "asset", asset.id, actor)
    return asset



def complete_task(task, actor, now=None):
    with transaction.atomic():
        task = HousekeepingTask.objects.select_for_update().get(pk=task.pk)
        if task.status == "done":
            raise ValueError("This task is already done.")
        task.status = "done"
        task.completed_at = now or timezone.now()
        task.completed_by = actor
        task.save(
            update_fields=[
                "status",
                "completed_at",
                "completed_by",
                "updated_at",
            ]
        )
    _audit("hospitality.task_completed", "housekeeping_task", task.id, actor)
    return task


def frontdesk_board(now=None):
    """Arrivals, in-house, departures and open tasks for today."""
    now = now or timezone.now()
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = day_start + datetime.timedelta(days=1)
    arrivals = Booking.objects.filter(
        stage="confirmed",
        checkin_window_start__lt=day_end,
        checkin_window_end__gt=day_start,
    ).select_related("contact", "asset")
    in_house = Booking.objects.filter(
        stage="checked_in",
    ).select_related("contact", "asset")
    departures = Booking.objects.filter(
        stage__in=("confirmed", "checked_in"),
        checkin_window_end__lt=day_end,
        checkin_window_end__gte=day_start,
    ).select_related("contact", "asset")
    return {
        "date": day_start.date().isoformat(),
        "arrivals": arrivals,
        "in_house": in_house,
        "departures": departures,
        "open_tasks": HousekeepingTask.objects.filter(
            status__in=("open", "in_progress"),
        ).select_related("asset", "booking"),
    }
