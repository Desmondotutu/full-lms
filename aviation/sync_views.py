"""
Sprint 24 — offline flight-record capture sync.

An offline capture device (tablet in a cockpit, simulator console) records
flight log entries with no connectivity and replays them later. The sync
endpoint is the reconciliation desk:

* **Idempotent on ``client_uuid``** — replaying the same capture batch never
  duplicates an entry, because the UUID *is* the identity of the capture.
* **No silent drops** — every capture comes back with a status
  (``accepted`` / ``duplicate`` / ``error``) and a reason. A batch where one
  capture names an unknown aircraft type commits the other captures and
  reports the failure; it does not roll the whole batch into nothing.
* **The pilot owns their own record** — a student syncs only entries for
  themselves; an instructor may sync on behalf of the named student.
"""

from __future__ import annotations

import uuid

from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core_platform.audit import AuditEventSeverity, AuditLogger
from core_platform.rbac import Permission, has_permission

REQUIRED_FIELDS = {
    "client_uuid": "capture id",
    "date": "flight date",
    "duration_minutes": "duration in minutes",
    "aircraft_type": "aircraft type code",
}


class FlightLogSyncView(APIView):
    """POST /api/aviation/flight-log/sync/ — the offline capture replay desk."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        body = request.data if isinstance(request.data, dict) else {}
        captures = body.get("captures")
        if not isinstance(captures, list) or not captures:
            return Response(
                {
                    "detail": "Send a non-empty 'captures' array.",
                    "remediation": {
                        "example": {
                            "captures": [
                                {
                                    "client_uuid": "3f9d…",
                                    "date": "2026-09-30",
                                    "duration_minutes": 65,
                                    "aircraft_type": "C172",
                                    "kind": "flight",
                                    "role": "dual",
                                    "time_of_day": "day",
                                    "conditions": "vfr",
                                    "scenario": "Pattern work",
                                }
                            ]
                        }
                    },
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Instructors log the entries they teach; schedule.manage holders
        # (coordinators, registrars) and staff cover the desk work.
        from core_platform.rbac import effective_system_roles

        can_sync_others = (
            has_permission(request.user, Permission.SCHEDULE_MANAGE)
            or request.user.is_staff
            or any(
                role in {"instructor", "chief_flight_instructor"}
                for role in effective_system_roles(request.user)
            )
        )
        accepted, duplicates, errors = [], [], []
        seen_uuids: set[str] = set()

        for index, capture in enumerate(captures):
            if not isinstance(capture, dict):
                errors.append(
                    {"index": index, "status": "error", "reason": "Capture must be an object."}
                )
                continue
            missing = [f for f in REQUIRED_FIELDS if not capture.get(f)]
            if missing:
                errors.append(
                    {
                        "index": index,
                        "status": "error",
                        "reason": "Missing field(s): " + ", ".join(missing) + ".",
                    }
                )
                continue

            raw_uuid = str(capture["client_uuid"])
            try:
                capture_uuid = uuid.UUID(raw_uuid)
            except (ValueError, AttributeError):
                errors.append(
                    {
                        "index": index,
                        "client_uuid": raw_uuid,
                        "status": "error",
                        "reason": "client_uuid is not a UUID.",
                    }
                )
                continue

            if capture_uuid in seen_uuids:
                duplicates.append(
                    {
                        "index": index,
                        "client_uuid": raw_uuid,
                        "reason": "Repeated within this batch.",
                    }
                )
                continue
            seen_uuids.add(capture_uuid)

            target_student = request.user
            if capture.get("student_email"):
                if not can_sync_others:
                    errors.append(
                        {
                            "index": index,
                            "client_uuid": raw_uuid,
                            "status": "error",
                            "reason": "Syncing for another pilot needs the "
                            "instructor role or schedule.manage.",
                        }
                    )
                    continue
                from accounts.models import CustomUser

                student = CustomUser.objects.filter(email=capture["student_email"]).first()
                if student is None:
                    errors.append(
                        {
                            "index": index,
                            "client_uuid": raw_uuid,
                            "status": "error",
                            "reason": f"No pilot account for {capture['student_email']}.",
                        }
                    )
                    continue
                target_student = student

            from aviation.models import AircraftType, FlightLogEntry

            aircraft = AircraftType.objects.filter(code=capture["aircraft_type"]).first()
            if aircraft is None:
                errors.append(
                    {
                        "index": index,
                        "client_uuid": raw_uuid,
                        "status": "error",
                        "reason": f"Unknown aircraft type '{capture['aircraft_type']}'.",
                        "remediation": "Create the type, or correct the code, "
                        "then replay this capture.",
                    }
                )
                continue

            try:
                duration = int(capture["duration_minutes"])
                if duration <= 0:
                    raise ValueError
            except (TypeError, ValueError):
                errors.append(
                    {
                        "index": index,
                        "client_uuid": raw_uuid,
                        "status": "error",
                        "reason": "duration_minutes must be a positive integer.",
                    }
                )
                continue

            entry, created = FlightLogEntry.objects.get_or_create(
                client_uuid=capture_uuid,
                defaults={
                    "student": target_student,
                    "aircraft_type": aircraft,
                    "kind": capture.get("kind", "flight"),
                    "date": capture["date"],
                    "duration_minutes": duration,
                    "role": capture.get("role", "dual"),
                    "time_of_day": capture.get("time_of_day", "day"),
                    "conditions": capture.get("conditions", "vfr"),
                    "scenario": capture.get("scenario", ""),
                    "source": "offline",  # SOURCE_CHOICES['offline']
                },
            )
            if created:
                accepted.append({"index": index, "client_uuid": raw_uuid, "entry_id": entry.pk})
            else:
                duplicates.append(
                    {
                        "index": index,
                        "client_uuid": raw_uuid,
                        "entry_id": entry.pk,
                        "reason": "Already synced — idempotent on client_uuid.",
                    }
                )

        report = {
            "summary": {
                "received": len(captures),
                "accepted": len(accepted),
                "duplicates": len(duplicates),
                "errors": len(errors),
            },
            "accepted": accepted,
            "duplicates": duplicates,
            "errors": errors,
        }
        # A batch that lost captures is worth an audit line even when it
        # succeeded for everyone else — the drops must be visible somewhere
        # other than the response body the device may never deliver.
        if errors:
            AuditLogger().log(
                actor=request.user,
                action="aviation.flight_log_sync_partial",
                target_type="flight_log_sync",
                target_id=None,
                severity=AuditEventSeverity.WARNING,
                request=request,
                metadata={
                    "received": report["summary"]["received"],
                    "errors": report["summary"]["errors"],
                    "reasons": [e["reason"] for e in errors][:10],
                },
            )
        return Response(report, status=status.HTTP_200_OK)
