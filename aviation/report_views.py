"""
Sprint 27 — the aviation reports the Blackboard mapping files as *new*
features (rows #27–34): flight-hours progression, simulator usage, and
the regulatory compliance dashboard.

Why these exist as reports rather than screens: every number here is
already in the tables (flight log, simulator sessions, currency ledger,
readiness matrix) — what an instructor, a chief flight instructor or an
authority actually lacks is the *aggregate*. A pilot's hours in a table
is a record; twelve months of hours as a series is a progression a
training officer can act on.

Conventions kept: own-record-by-default reads (a pilot may chart their
own hours), staff gates on the tenant-wide views, loud 400s naming the
known parameters, and an audit line on every tenant-wide export.
"""

from __future__ import annotations

import csv
import io

from django.http import HttpResponse
from rest_framework.response import Response
from rest_framework.views import APIView

from core_platform.audit import AuditEventSeverity, AuditLogger
from core_platform.rbac import Permission, require_any_perm

#: How many months each series covers unless told otherwise.
DEFAULT_MONTHS = 12


def _parse_months(raw, *, maximum: int = 36) -> int | None:
    """Months query param → int, or None when the caller sent nonsense."""
    try:
        months = int(raw or DEFAULT_MONTHS)
    except (TypeError, ValueError):
        return None
    if months < 1 or months > maximum:
        return None
    return months


def _month_labels(months: int) -> list[str]:
    """Last N 'YYYY-MM' labels, oldest first, ending on the current month."""
    import datetime

    today = datetime.date.today().replace(day=1)
    labels = []
    for offset in range(months - 1, -1, -1):
        year = today.year + (today.month - 1 - offset) // 12
        month = (today.month - 1 - offset) % 12 + 1
        labels.append(f"{year:04d}-{month:02d}")
    return labels


def _csv_response(header: list[str], rows: list[list], filename: str):
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(header)
    writer.writerows(rows)
    response = HttpResponse(buffer.getvalue(), content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def _audit(request, action: str, **metadata) -> None:
    AuditLogger().log(
        actor=request.user,
        action=action,
        target_type="aviation_report",
        target_id=None,
        severity=AuditEventSeverity.WARNING,
        request=request,
        metadata=metadata,
    )


class FlightHoursReportView(APIView):
    """
    GET /api/aviation/reports/flight-hours/

    Monthly flight vs simulator hours with a cumulative line — the
    "Flight Hours Progression Chart" (mapping rows #27/#30).

    Query: ``student_id`` (default: yourself), ``months`` (default 12),
    ``as`` = json (default) | csv.
    """

    def get(self, request):
        from aviation.models import FlightLogEntry

        months = _parse_months(request.query_params.get("months"))
        if months is None:
            return Response(
                {
                    "detail": "months must be an integer between 1 and 36.",
                    "known": {"default": DEFAULT_MONTHS},
                },
                status=400,
            )

        student_id = request.query_params.get("student_id")
        if student_id and str(student_id) != str(request.user.pk):
            if not _may_read_others(request.user):
                return Response(
                    {
                        "detail": "Charting another pilot's hours needs "
                        "enrollment.view (instructor) or audit rights."
                    },
                    status=403,
                )
            target = get_object_or_404_user(student_id)
        else:
            target = request.user

        labels = _month_labels(months)
        cutoff = f"{labels[0]}-01"

        entries = FlightLogEntry.objects.filter(student=target, date__gte=cutoff)
        by_month: dict[str, dict[str, int]] = {
            label: {"flight": 0, "simulator": 0} for label in labels
        }
        for entry in entries.iterator():
            label = f"{entry.date.year:04d}-{entry.date.month:02d}"
            bucket = by_month.get(label)
            if bucket is None:
                continue
            kind = "simulator" if entry.kind == "simulator" else "flight"
            bucket[kind] += entry.duration_minutes

        series = []
        cumulative = 0.0
        totals = {"flight": 0.0, "simulator": 0.0}
        for label in labels:
            flight = round(by_month[label]["flight"] / 60.0, 2)
            simulator = round(by_month[label]["simulator"] / 60.0, 2)
            total = round(flight + simulator, 2)
            cumulative = round(cumulative + total, 2)
            totals["flight"] = round(totals["flight"] + flight, 2)
            totals["simulator"] = round(totals["simulator"] + simulator, 2)
            series.append(
                {
                    "month": label,
                    "flight_hours": flight,
                    "simulator_hours": simulator,
                    "total_hours": total,
                    "cumulative_hours": cumulative,
                }
            )
        totals["total"] = round(totals["flight"] + totals["simulator"], 2)

        if request.query_params.get("as") == "csv":
            rows = [
                [
                    s["month"],
                    s["flight_hours"],
                    s["simulator_hours"],
                    s["total_hours"],
                    s["cumulative_hours"],
                ]
                for s in series
            ]
            rows.append(["TOTAL", totals["flight"], totals["simulator"], totals["total"], ""])
            return _csv_response(
                ["month", "flight_hours", "simulator_hours", "total_hours", "cumulative_hours"],
                rows,
                f"flight-hours-{target.pk}.csv",
            )

        return Response(
            {
                "student": {"id": target.pk, "name": target.get_full_name() or target.email},
                "months": months,
                "series": series,
                "totals": totals,
            }
        )


class SimulatorUsageReportView(APIView):
    """
    GET /api/aviation/reports/simulator-usage/ — sessions and hours per
    simulator per month (mapping rows #28/#31).

    Tenant-wide, so it sits behind schedule.manage / audit rights.
    Query: ``months`` (default 12), ``as`` = json | csv.
    """

    @require_any_perm(Permission.SCHEDULE_MANAGE, Permission.AUDIT_EXPORT)
    def get(self, request):
        from aviation.simulator_models import SimulatorSession

        months = _parse_months(request.query_params.get("months"))
        if months is None:
            return Response({"detail": "months must be an integer between 1 and 36."}, status=400)
        labels = _month_labels(months)
        cutoff = f"{labels[0]}-01"

        buckets: dict[tuple[str, str], dict[str, int]] = {}
        sessions = SimulatorSession.objects.select_related("simulator", "log_entry").filter(
            log_entry__date__gte=cutoff
        )
        for session in sessions.iterator():
            date = session.log_entry.date
            label = f"{date.year:04d}-{date.month:02d}"
            if label not in labels:
                continue
            key = (label, session.simulator.code)
            bucket = buckets.setdefault(key, {"sessions": 0, "minutes": 0})
            bucket["sessions"] += 1
            bucket["minutes"] += session.log_entry.duration_minutes

        rows = []
        for (label, code), value in sorted(buckets.items()):
            rows.append(
                {
                    "month": label,
                    "simulator": code,
                    "sessions": value["sessions"],
                    "hours": round(value["minutes"] / 60.0, 2),
                }
            )
        totals = {
            "sessions": sum(r["sessions"] for r in rows),
            "hours": round(sum(r["hours"] for r in rows), 2),
        }

        _audit(request, "aviation.simulator_usage_reported", months=months, rows=len(rows))

        if request.query_params.get("as") == "csv":
            return _csv_response(
                ["month", "simulator", "sessions", "hours"],
                [[r["month"], r["simulator"], r["sessions"], r["hours"]] for r in rows],
                "simulator-usage.csv",
            )

        return Response(
            {
                "months": months,
                "series": rows,
                "totals": totals,
            }
        )


class RegulatoryComplianceDashboardView(APIView):
    """
    GET /api/aviation/reports/regulatory-compliance/ — the overview an
    authority-facing dashboard needs (mapping rows #10, #29, #32–33):
    credential expiry buckets across every pilot plus per-authority
    readiness percentages.

    Query: ``horizon_days`` (default 30), ``authority`` (repeatable,
    default: all eight), ``as`` = json | csv.
    """

    @require_any_perm(Permission.AUDIT_EXPORT, Permission.AUDIT_VIEW)
    def get(self, request):
        from accounts.models.custom_user import CustomUser
        from aviation.licensing_models import (
            MedicalCertificate,
            PilotLicense,
            TypeRating,
        )
        from aviation.services import regulatory
        from aviation.services.licensing import currency_items

        try:
            horizon = int(request.query_params.get("horizon_days") or 30)
        except (TypeError, ValueError):
            horizon = -1
        if horizon < 0 or horizon > 365:
            return Response(
                {"detail": "horizon_days must be an integer 0–365.", "known": {"default": 30}},
                status=400,
            )

        # Authority codes are stored lowercase (`faa`); accept the
        # uppercase spelling a regulator would naturally type too.
        raw_authorities = request.query_params.getlist("authority")
        codes = [c.lower() for c in raw_authorities if c.lower() in regulatory.AUTHORITIES]
        unknown = [c for c in raw_authorities if c.lower() not in regulatory.AUTHORITIES]
        if unknown:
            return Response(
                {
                    "detail": f"Unknown authority: {', '.join(unknown)}.",
                    "known": list(regulatory.AUTHORITY_CODES),
                },
                status=400,
            )

        pilot_ids = (
            set(PilotLicense.objects.values_list("pilot_id", flat=True))
            | set(MedicalCertificate.objects.values_list("pilot_id", flat=True))
            | set(TypeRating.objects.values_list("pilot_id", flat=True))
        )
        pilots = list(CustomUser.objects.filter(id__in=pilot_ids, is_active=True).order_by("pk"))

        credentials: dict[str, dict[str, int]] = {}
        pilots_with_blockers = []
        for pilot in pilots:
            blocked = False
            for item in currency_items(pilot, horizon):
                bucket = credentials.setdefault(
                    item["kind"], {"expired": 0, "expiring": 0, "valid": 0}
                )
                if item["state"] == "expired":
                    bucket["expired"] += 1
                    blocked = True
                elif item["state"] == "expiring":
                    bucket["expiring"] += 1
                    blocked = True
                else:
                    bucket["valid"] += 1
            if blocked:
                pilots_with_blockers.append(
                    {"id": pilot.pk, "name": pilot.get_full_name() or pilot.email}
                )

        matrix = regulatory.readiness_matrix(pilots, codes or None)
        readiness = []
        for code in codes or regulatory.AUTHORITY_CODES:
            ready_count = sum(1 for row in matrix["students"] if code in row["ready_for"])
            total = len(matrix["students"])
            readiness.append(
                {
                    "code": code,
                    "name": regulatory.AUTHORITIES[code]["name"],
                    "ready": ready_count,
                    "of_total": total,
                    "percent": round(100 * ready_count / total, 1) if total else 0.0,
                }
            )

        _audit(
            request,
            "aviation.regulatory_compliance_reported",
            horizon_days=horizon,
            pilots=len(pilots),
            authorities=[r["code"] for r in readiness],
        )

        if request.query_params.get("as") == "csv":
            rows = [
                [r["code"], r["name"], r["ready"], r["of_total"], r["percent"]] for r in readiness
            ]
            return _csv_response(
                ["authority", "name", "ready", "of_total", "percent"],
                rows,
                "regulatory-compliance.csv",
            )

        return Response(
            {
                "horizon_days": horizon,
                "credentials": credentials,
                "pilots_scanned": len(pilots),
                "pilots_with_expired_or_expiring": pilots_with_blockers,
                "readiness": readiness,
                "matrix_summary": matrix["summary"],
            }
        )


def get_object_or_404_user(user_id):
    from django.http import Http404
    from django.shortcuts import get_object_or_404

    from accounts.models.custom_user import CustomUser

    try:
        pk = int(user_id)
    except (TypeError, ValueError):
        # "student_id=abc" is a bad request, not a server error.
        raise Http404(f"No active user matches id {user_id!r}.")
    return get_object_or_404(CustomUser, pk=pk, is_active=True)


def _may_read_others(user) -> bool:
    """Another pilot's hours: instructors (enrollment.view) or auditors.

    Students hold ``enrollment.view`` too — it is how they see their own
    enrolments — so a *pure* student role is excluded explicitly: a
    student may chart their own hours, never someone else's.
    """
    from core_platform.rbac import effective_system_roles, has_permission

    if user.is_superuser or user.is_staff:
        return True
    roles = set(effective_system_roles(user))
    if roles and roles <= {"student"}:
        return False
    return (
        has_permission(user, Permission.ENROLLMENT_VIEW)
        or has_permission(user, Permission.AUDIT_EXPORT)
        or has_permission(user, Permission.AUDIT_VIEW)
    )
