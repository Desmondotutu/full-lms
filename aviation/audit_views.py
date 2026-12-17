"""
Audit-readiness API (Phase 2, Sprint 12 — Part V/VI).

  GET  /api/aviation/audit/authorities/            the regulators + requirement counts
  GET  /api/aviation/audit-readiness/               per-pilot readiness matrix
  GET  /api/aviation/audit-readiness/{user_id}/     one pilot, every authority
  GET  /api/aviation/training-records/{id}/export   the package (JSON or PDF)

Authority model: a pilot may always read their **own** package — it is their
training record. Reading anyone else's, and exporting the whole matrix,
needs ``audit.export`` (an inspector or auditor), because the package
carries licence numbers, medical references and flight hours.
"""

from __future__ import annotations

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models.custom_user import CustomUser
from aviation.services import regulatory
from aviation.services.audit_package_pdf import render_audit_package_pdf
from aviation.services.audit_package_xml import render_audit_package_xml
from core_platform.audit import AuditEventSeverity, AuditLogger
from core_platform.rbac import Permission, require_any_perm

#: Pilots whose records an inspector legitimately asks about.
PILOT_ROLES = ("student", "instructor", "chief_flight_instructor")


def _is_pilot(user) -> bool:
    from core_platform.rbac import effective_system_roles

    return any(role in PILOT_ROLES for role in effective_system_roles(user))


def _audit(action, request, **metadata):
    AuditLogger().log(
        actor=request.user,
        action=action,
        target_type="aviation_audit",
        target_id=metadata.pop("target_id", None),
        severity=AuditEventSeverity.WARNING,
        request=request,
        metadata=metadata,
    )


class AuthorityCatalogueView(APIView):
    """GET /api/aviation/audit/authorities/ — who we can produce a package for."""

    def get(self, request):
        return Response({"authorities": regulatory.authority_choices()})


class AuditReadinessView(APIView):
    """GET /api/aviation/audit-readiness/ — the inspector's matrix.

    Needs ``audit.export``: this is the tenant-wide view, not one student's.
    """

    @require_any_perm(Permission.AUDIT_EXPORT, Permission.AUDIT_VIEW)
    def get(self, request):
        codes = [
            c for c in request.query_params.getlist("authority") if c in regulatory.AUTHORITIES
        ]
        unknown = [
            c for c in request.query_params.getlist("authority") if c not in regulatory.AUTHORITIES
        ]
        if unknown:
            return Response(
                {
                    "detail": f"Unknown authority: {', '.join(unknown)}.",
                    "known": list(regulatory.AUTHORITY_CODES),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        students = [user for user in CustomUser.objects.filter(is_active=True) if _is_pilot(user)]
        matrix = regulatory.readiness_matrix(students, codes or None)
        _audit("aviation.audit_readiness_viewed", request, pilots=len(students))
        return Response(matrix)


class StudentAuditReadinessView(APIView):
    """GET /api/aviation/audit-readiness/{user_id}/ — one pilot, every authority."""

    @require_any_perm(Permission.AUDIT_EXPORT, Permission.AUDIT_VIEW)
    def get(self, request, user_id):
        student = get_object_or_404(CustomUser, pk=user_id)
        codes = [
            c for c in request.query_params.getlist("authority") if c in regulatory.AUTHORITIES
        ]
        matrix = regulatory.readiness_matrix([student], codes or list(regulatory.AUTHORITY_CODES))
        _audit(
            "aviation.audit_readiness_viewed", request, target_id=student.id, student=student.email
        )
        return Response(matrix["students"][0])


class TrainingRecordExportView(APIView):
    """
    GET+POST /api/aviation/training-records/{user_id}/export

    ``?authority=easa`` (default EASA) and ``?as=pdf|xml`` render the same
    document as PDF or XML; the default response is the JSON package. A pilot
    may export their own record; anyone else needs ``audit.export``.

    The POST form takes the same choices as a JSON body —
    ``{"authority": "easa", "as": "pdf"}`` — for inspector tooling that
    cannot express query strings. Both verbs run the identical builder.

    The parameter is ``as``, not ``format``: DRF reserves ``format`` for
    content negotiation and answers 404 for a value it does not know, which
    would mask a typo as a missing route.
    """

    def get(self, request, user_id):
        return self._export(
            request,
            user_id,
            authority=request.query_params.get("authority", "easa"),
            fmt=request.query_params.get("as", "json"),
        )

    def post(self, request, user_id):
        body = request.data if isinstance(request.data, dict) else {}
        return self._export(
            request,
            user_id,
            authority=body.get("authority", "easa"),
            fmt=body.get("as", body.get("format", "json")),
        )

    def _export(self, request, user_id, *, authority, fmt):
        student = get_object_or_404(CustomUser, pk=user_id)
        if str(student.pk) != str(request.user.pk) and not _may_read_others(request.user):
            return Response(
                {
                    "detail": "You may export your own training record only; "
                    "reading another pilot's needs audit.export."
                },
                status=status.HTTP_403_FORBIDDEN,
            )
        if authority not in regulatory.AUTHORITIES:
            return Response(
                {
                    "detail": f"Unknown authority '{authority}'.",
                    "known": list(regulatory.AUTHORITY_CODES),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        if fmt not in ("json", "pdf", "xml"):
            return Response(
                {"detail": "as must be 'json', 'pdf' or 'xml'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        package = regulatory.audit_package(student, authority)
        _audit(
            "aviation.training_record_exported",
            request,
            target_id=student.id,
            student=student.email,
            authority=authority,
            export_format=fmt,
            readiness=package["readiness"]["percent"],
        )
        if fmt == "json":
            return Response(package)
        if fmt == "xml":
            try:
                xml_bytes = render_audit_package_xml(package)
            except Exception:  # pragma: no cover - defensive
                import logging

                logging.getLogger(__name__).exception(
                    "Audit package XML rendering failed for %s", student.email
                )
                return Response(
                    {"detail": "The XML could not be rendered."},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                )
            filename = f"audit-package-{authority}-{student.pk}.xml"
            response = HttpResponse(xml_bytes, content_type="application/xml")
            response["Content-Disposition"] = f'attachment; filename="{filename}"'
            return response

        try:
            pdf_bytes = render_audit_package_pdf(package)
        except Exception:  # pragma: no cover - defensive
            import logging

            logging.getLogger(__name__).exception(
                "Audit package PDF rendering failed for %s", student.email
            )
            return Response(
                {"detail": "The PDF could not be rendered."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        filename = f"audit-package-{authority}-{student.pk}.pdf"
        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response


class RegulatoryAuditReportView(APIView):
    """
    POST /api/aviation/reports/regulatory-audit/

    The named, form-driven entry point for regulator submissions: name the
    student, the authority and the format, receive the document. Gated on
    ``audit.export`` — this always renders *someone else's* record, so an
    inspector or auditor calls it, never a student.
    """

    @require_any_perm(Permission.AUDIT_EXPORT)
    def post(self, request):
        body = request.data if isinstance(request.data, dict) else {}
        student_id = body.get("student_id")
        if not student_id:
            return Response(
                {"detail": "student_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        student = get_object_or_404(CustomUser, pk=student_id)
        authority = body.get("authority", "easa")
        if authority not in regulatory.AUTHORITIES:
            return Response(
                {
                    "detail": f"Unknown authority '{authority}'.",
                    "known": list(regulatory.AUTHORITY_CODES),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        fmt = body.get("format", "json")
        if fmt not in ("json", "pdf", "xml"):
            return Response(
                {"detail": "format must be 'json', 'pdf' or 'xml'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        package = regulatory.audit_package(student, authority)
        _audit(
            "aviation.regulatory_audit_report",
            request,
            target_id=student.id,
            student=student.email,
            authority=authority,
            export_format=fmt,
            readiness=package["readiness"]["percent"],
        )
        if fmt == "pdf":
            pdf_bytes = render_audit_package_pdf(package)
            response = HttpResponse(pdf_bytes, content_type="application/pdf")
            response["Content-Disposition"] = (
                f'attachment; filename="audit-package-{authority}-{student.pk}.pdf"'
            )
            return response
        if fmt == "xml":
            xml_bytes = render_audit_package_xml(package)
            response = HttpResponse(xml_bytes, content_type="application/xml")
            response["Content-Disposition"] = (
                f'attachment; filename="audit-package-{authority}-{student.pk}.xml"'
            )
            return response
        return Response(package)


def _may_read_others(user) -> bool:
    from core_platform.rbac import AuthContext, PolicyViolation, authorize

    ctx = AuthContext(user=user)
    try:
        authorize(Permission.AUDIT_EXPORT, ctx)
    except PolicyViolation:
        return False
    return True
