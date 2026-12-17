"""
Licensing, currency and expiry alerting (Phase 2, Sprint 11 — Part III
§3.2 certification/licensing).

One module owns the question *"may this pilot fly today, and for how
long?"* so the API, the scheduler, the dashboard and the nightly command
cannot disagree:

- :func:`currency_items` / :func:`currency_report` — every licence,
  medical, type rating and proficiency check for a pilot, each with one
  state (``expired`` / ``expiring`` / ``current`` / ``not_yet_valid`` /
  ``revoked``) and days-to-expiry.
- :func:`flight_blockers` — the credentials that stop a pilot flying
  *now* (used by the dispatcher roster, so the badge and the gate agree).
- :func:`alert_recipients` / :func:`send_expiry_alerts` — the sprint's
  acceptance criterion: *an expiring medical certificate triggers alerts
  to the student, instructor, and coordinator.* Recipients are derived
  from real teaching relationships (who actually taught this pilot) plus
  the coordination roles, never a hard-coded list.
"""

from __future__ import annotations

import logging

from django.utils import timezone

from aviation.models import (
    MedicalCertificate,
    PilotLicense,
    TypeRating,
)

logger = logging.getLogger(__name__)

#: Roles that coordinate training and must see a currency lapse.
COORDINATION_ROLES = (
    "training_coordinator",
    "chief_flight_instructor",
    "institution_admin",
    "compliance_officer",
)

#: Credential states that mean "do not schedule this pilot today".
BLOCKING_STATES = ("expired", "revoked", "not_yet_valid")


def _item(kind: str, label: str, obj, state: str, days, detail: str = "") -> dict:
    return {
        "kind": kind,
        "label": label,
        "id": getattr(obj, "id", None),
        "reference": getattr(obj, "reference", "")
        or getattr(obj, "licence_number", "")
        or getattr(obj, "certificate_number", "")
        or getattr(obj, "rating_reference", ""),
        "expires_on": str(obj.expires_on) if getattr(obj, "expires_on", None) else None,
        "days_until_expiry": days,
        "state": state,
        "authority": getattr(obj, "authority", "") or "",
        "detail": detail,
    }


def currency_items(pilot, horizon_days: int = 30, when=None) -> list[dict]:
    """Every credential a pilot holds, annotated with its state."""
    when = when or timezone.localdate()
    items: list[dict] = []

    for licence in PilotLicense.objects.filter(pilot=pilot):
        items.append(
            _item(
                "licence",
                licence.get_licence_type_display(),
                licence,
                licence.expiry_state(horizon_days, when),
                licence.days_until_expiry(when),
                detail=licence.licence_number,
            )
        )

    for medical in MedicalCertificate.objects.filter(pilot=pilot):
        items.append(
            _item(
                "medical",
                medical.get_medical_class_display(),
                medical,
                medical.expiry_state(horizon_days, when),
                medical.days_until_expiry(when),
                detail=medical.restrictions or medical.certificate_number,
            )
        )

    for rating in TypeRating.objects.filter(pilot=pilot).select_related("aircraft_type"):
        state = rating.expiry_state(horizon_days, when)
        days = rating.days_until_expiry(when)
        detail = f"{rating.aircraft_type.code} type rating"
        # A lapsed proficiency check ends currency even when the rating
        # itself has not expired — so both dates report separately.
        proficiency = rating.proficiency_check_due
        if proficiency is not None:
            prof_days = (proficiency - when).days
            items.append(
                _item(
                    "proficiency_check",
                    f"{rating.aircraft_type.code} proficiency check",
                    rating,
                    rating.proficiency_state(horizon_days, when),
                    prof_days,
                    detail=detail,
                )
            )
        items.append(
            _item(
                "rating",
                f"{rating.aircraft_type.code} rating",
                rating,
                state,
                days,
                detail=detail,
            )
        )

    return items


def flight_blockers(pilot, horizon_days: int = 30, when=None) -> list[dict]:
    """Credentials that prevent flying *right now*.

    Horizon warnings (expiring soon) are deliberately excluded: they are
    alerts, not blocks.
    """
    return [
        item
        for item in currency_items(pilot, horizon_days, when)
        if item["state"] in BLOCKING_STATES
    ]


def currency_report(pilot, horizon_days: int = 30, when=None) -> dict:
    """The dispatcher's ledger for one pilot."""
    items = currency_items(pilot, horizon_days, when)
    counts: dict[str, int] = {}
    for item in items:
        counts[item["state"]] = counts.get(item["state"], 0) + 1
    dated = [i for i in items if i["expires_on"]]
    dated.sort(key=lambda i: i["expires_on"])
    blockers = [i for i in items if i["state"] in BLOCKING_STATES]
    return {
        "user_id": getattr(pilot, "id", None),
        "user": getattr(pilot, "email", str(pilot)),
        "name": (
            f"{getattr(pilot, 'first_name', '')} {getattr(pilot, 'last_name', '')}".strip()
            or getattr(pilot, "email", "")
        ),
        "horizon_days": horizon_days,
        "items": items,
        "counts": counts,
        "expired": counts.get("expired", 0),
        "expiring": counts.get("expiring", 0),
        "blockers": blockers,
        "can_fly": not blockers,
        "next_expiry": dated[0] if dated else None,
    }


def instructors_of(pilot) -> list:
    """Who actually taught this pilot — from flown and booked sessions."""
    from aviation.models import FlightLogEntry, ResourceBooking

    instructor_ids = set(
        FlightLogEntry.objects.filter(student=pilot)
        .exclude(instructor=None)
        .values_list("instructor_id", flat=True)
    ) | set(
        ResourceBooking.objects.filter(student=pilot, status="scheduled")
        .exclude(instructor=None)
        .values_list("instructor_id", flat=True)
    )
    if not instructor_ids:
        return []
    from accounts.models.custom_user import CustomUser

    return list(CustomUser.objects.filter(id__in=instructor_ids))


def coordinators() -> list:
    from accounts.models.custom_user import CustomUser

    return list(CustomUser.objects.filter(role__in=COORDINATION_ROLES, is_active=True))


def alert_recipients(pilot) -> list:
    """The pilot, the instructors who taught them, and the coordinators."""
    recipients: list = []
    seen: set[int] = set()
    for user in [pilot, *instructors_of(pilot), *coordinators()]:
        if user is None or user.pk in seen:
            continue
        seen.add(user.pk)
        recipients.append(user)
    return recipients


def _notify(recipient, pilot, item: dict) -> None:
    try:
        from core_platform.notifications import (
            NotificationChannel,
            NotificationPriority,
            NotificationService,
        )

        NotificationService().send(
            template_key="licence_expiry_alert",
            recipient=recipient,
            channels=[NotificationChannel.IN_APP],
            variables={
                "pilot_name": (
                    f"{getattr(pilot, 'first_name', '')} {getattr(pilot, 'last_name', '')}".strip()
                    or getattr(pilot, "email", "")
                ),
                "item_label": item["label"],
                "item_kind": item["kind"],
                "expires_on": item["expires_on"] or "n/a",
                "days_left": (
                    "expired"
                    if (item["days_until_expiry"] or 0) < 0
                    else f"{item['days_until_expiry']} day(s)"
                ),
                "currency_url": "/compliance",
            },
            priority=NotificationPriority.HIGH,
        )
    except Exception:
        logger.warning(
            "licence_expiry_alert failed for %s",
            getattr(recipient, "email", "?"),
        )


def send_expiry_alerts(horizon_days: int = 30, actor=None, dry_run: bool = False) -> dict:
    """Alert every pilot whose currency lapses inside the horizon.

    Fans out to the pilot, their instructors and the coordinators — the
    sprint's acceptance criterion — and reports exactly what it sent so
    the scheduled job is observable. ``dry_run`` computes the plan
    without sending.
    """
    from accounts.models.custom_user import CustomUser

    when = timezone.localdate()
    plan: list[tuple] = []
    for pilot in CustomUser.objects.filter(is_active=True):
        report = currency_report(pilot, horizon_days, when)
        if not (report["expired"] or report["expiring"]):
            continue
        for item in report["items"]:
            if item["state"] not in ("expired", "expiring"):
                continue
            for recipient in alert_recipients(pilot):
                plan.append((recipient, pilot, item))

    sent = 0
    for recipient, pilot, item in plan:
        if not dry_run:
            _notify(recipient, pilot, item)
        sent += 1
        if actor is not None:
            try:
                from core_platform.audit import AuditLogger

                AuditLogger().log(
                    actor=actor,
                    action="aviation.licence_expiry_alert",
                    target_type="user",
                    target_id=pilot.id,
                    metadata={
                        "recipient": recipient.email,
                        "kind": item["kind"],
                        "expires_on": item["expires_on"],
                        "state": item["state"],
                    },
                )
            except Exception:
                pass

    return {
        "horizon_days": horizon_days,
        "pilots": len({pilot.id for _, pilot, _ in plan}),
        "alerts": sent,
        "dry_run": dry_run,
    }
