"""
Sprint 11 — QMS/SMS, licensing & Part-IS compliance API (Phase 2).

Endpoints (tenant-scoped, mounted under /api/):

  GET/POST              /api/aviation/compliance-audits/
  GET                   /api/aviation/compliance-audits/{id}/report/
  GET/POST              /api/aviation/compliance-audits/{id}/findings/
  POST                  /api/aviation/compliance-audits/{id}/close/
  GET/POST              /api/aviation/compliance-findings/
  POST                  /api/aviation/compliance-findings/{id}/close/
  GET/POST              /api/aviation/corrective-actions/
  POST                  /api/aviation/corrective-actions/{id}/transition/
  GET/POST              /api/aviation/safety-risks/
  GET                   /api/aviation/safety-risks/summary/
  POST                  /api/aviation/safety-risks/{id}/mitigate|accept|close/
  GET/POST              /api/aviation/pilot-licences/
  GET/POST              /api/aviation/medical-certificates/
  GET/POST              /api/aviation/type-ratings/
  GET                   /api/aviation/currency/?user=&horizon_days=
  POST                  /api/aviation/currency/alerts/   (scan + fan out)
  GET/POST              /api/aviation/compliance-requirements/
  POST                  /api/aviation/compliance-requirements/import_part_is/
  GET/POST              /api/aviation/requirement-evidence/
  GET                   /api/aviation/compliance-coverage/?authority=

Authority model: QMS/compliance authoring needs ``schedule.manage``
(coordinators, admins) **or** ``audit.export`` (compliance officers);
students and instructors read only what concerns them — their own
currency, and the corrective actions they own. Workflow refusals are
**409** with ``{code, detail}`` (the action cannot legally happen now);
validation problems stay 400.
"""

import datetime
import logging

from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from aviation.compliance_serializers import (
    ComplianceAuditSerializer,
    ComplianceFindingSerializer,
    ComplianceRequirementSerializer,
    CorrectiveActionSerializer,
    MedicalCertificateSerializer,
    PilotLicenseSerializer,
    RequirementEvidenceSerializer,
    SafetyRiskSerializer,
    TypeRatingSerializer,
)
from aviation.models import (
    ComplianceAudit,
    ComplianceFinding,
    ComplianceRequirement,
    CorrectiveAction,
    MedicalCertificate,
    PilotLicense,
    RequirementEvidence,
    SafetyRiskEntry,
    TypeRating,
)
from aviation.services.institutions import resolve_write_institution
from aviation.services.licensing import (
    currency_report,
    send_expiry_alerts,
)
from aviation.services.part_is import import_part_is
from aviation.services.qms import (
    QmsTransitionError,
    audit_report,
    close_audit,
    close_finding,
    create_corrective_action,
    risk_summary,
    transition_corrective_action,
)
from core_platform.rbac import Permission, has_permission

logger = logging.getLogger(__name__)


def _audit(action: str, target_type: str, target_id, actor, **metadata) -> None:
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
        pass


def _emit(event_key: str, payload: dict, event_id: str) -> None:
    """Fire a §4.7 outbound webhook (best-effort: a webhook fault must
    never roll back a compliance write)."""
    try:
        from connectors.dispatch import emit

        emit(event_key, payload, event_id=event_id)
    except Exception:
        logger.exception("webhook emit failed for %s", event_key)


def _risk_payload(entry) -> dict:
    """The §4.7 risk event body — shared by created and closed."""
    return {
        "risk_id": entry.pk,
        "reference": entry.reference,
        "hazard": entry.hazard,
        "area": entry.area,
        "status": entry.status,
        "risk_band": entry.risk_band,
        "residual_band": entry.residual_band,
        "owner": entry.owner.email if entry.owner_id else None,
        "identified_on": entry.identified_on.isoformat(),
        "review_due": entry.review_due.isoformat() if entry.review_due else None,
    }


def _refusal(exc: QmsTransitionError) -> Response:
    return Response(
        {"code": exc.code, "detail": exc.detail},
        status=status.HTTP_409_CONFLICT,
    )


def may_write_compliance(user) -> bool:
    """QMS authoring authority: schedule.manage OR audit.export, plus the
    chief flight instructor (the Part VII training oversight role, who
    holds neither of those permissions)."""
    if not (user and user.is_authenticated):
        return False
    if has_permission(user, Permission.SCHEDULE_MANAGE):
        return True
    if has_permission(user, Permission.AUDIT_EXPORT):
        return True
    return getattr(user, "role", None) in (
        "chief_flight_instructor",
        "platform_admin",
    )


class ComplianceWriter(BasePermission):
    """DRF permission-class form of :func:`may_write_compliance`."""

    message = (
        "Only training coordinators, compliance officers or chief flight "
        "instructors may write to the QMS/compliance records."
    )

    def has_permission(self, request, view) -> bool:
        return may_write_compliance(request.user)


# ---------------------------------------------------------------------------
# Audits, findings, corrective actions
# ---------------------------------------------------------------------------


class ComplianceAuditViewSet(viewsets.ModelViewSet):
    """Compliance monitoring audits + the QMS roll-up an auditor reads."""

    queryset = ComplianceAudit.objects.select_related(
        "institution", "conducted_by", "closed_by"
    ).all()
    serializer_class = ComplianceAuditSerializer
    permission_classes = [IsAuthenticated, ComplianceWriter]

    def perform_create(self, serializer):
        institution = resolve_write_institution(refusal="No institution exists to audit.")
        audit = serializer.save(institution=institution, created_by=self.request.user)
        _audit(
            "aviation.compliance_audit_created",
            "compliance_audit",
            audit.id,
            self.request.user,
            standard=audit.standard,
            tier=audit.tier,
        )
        _emit(
            "compliance.audit.created",
            {
                "audit_id": audit.pk,
                "reference": audit.reference,
                "title": audit.title,
                "tier": audit.tier,
                "standard": audit.standard,
                "status": audit.status,
                "scheduled_for": (audit.scheduled_for.isoformat() if audit.scheduled_for else None),
                "created_by": audit.created_by.email if audit.created_by_id else None,
            },
            event_id=f"compliance-audit-{audit.pk}",
        )

    def perform_update(self, serializer):
        audit = serializer.save()
        _audit(
            "aviation.compliance_audit_updated",
            "compliance_audit",
            audit.id,
            self.request.user,
            status=audit.status,
        )

    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        """POST /compliance-audits/{id}/close/ — refused while findings are open."""
        audit = self.get_object()
        try:
            close_audit(audit, request.user)
        except QmsTransitionError as exc:
            return _refusal(exc)
        return Response(self.get_serializer(audit).data)

    @action(detail=True, methods=["get"])
    def report(self, request, pk=None):
        """GET /compliance-audits/{id}/report/ — findings, actions, overdue work."""
        audit = self.get_object()
        payload = audit_report(audit)
        _audit("aviation.compliance_audit_exported", "compliance_audit", audit.id, request.user)
        return Response(payload)

    @action(detail=True, methods=["get", "post"])
    def findings(self, request, pk=None):
        """GET/POST /compliance-audits/{id}/findings/"""
        audit = self.get_object()
        if request.method == "GET":
            rows = audit.findings.select_related("closed_by").all()
            return Response(ComplianceFindingSerializer(rows, many=True).data)
        serializer = ComplianceFindingSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        finding = serializer.save(audit=audit, created_by=request.user)
        _audit(
            "aviation.compliance_finding_created",
            "compliance_finding",
            finding.id,
            request.user,
            audit_id=audit.id,
            severity=finding.severity,
        )
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class ComplianceFindingViewSet(viewsets.ModelViewSet):
    """Findings, with closure gated on their corrective actions."""

    queryset = ComplianceFinding.objects.select_related("audit", "closed_by").all()
    serializer_class = ComplianceFindingSerializer
    permission_classes = [IsAuthenticated, ComplianceWriter]

    def perform_create(self, serializer):
        finding = serializer.save(created_by=self.request.user)
        _audit(
            "aviation.compliance_finding_created",
            "compliance_finding",
            finding.id,
            self.request.user,
            audit_id=finding.audit_id,
            severity=finding.severity,
        )

    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        """POST /compliance-findings/{id}/close/"""
        finding = self.get_object()
        try:
            close_finding(finding, request.user)
        except QmsTransitionError as exc:
            return _refusal(exc)
        return Response(self.get_serializer(finding).data)

    @action(detail=True, methods=["get", "post"])
    def actions(self, request, pk=None):
        """GET/POST /compliance-findings/{id}/actions/ — raise corrective work."""
        finding = self.get_object()
        if request.method == "GET":
            return Response(
                CorrectiveActionSerializer(
                    finding.corrective_actions.select_related("owner").all(),
                    many=True,
                ).data
            )
        title = (request.data.get("title") or "").strip()
        owner_id = request.data.get("owner")
        owner = None
        if owner_id:
            from accounts.models.custom_user import CustomUser

            owner = get_object_or_404(CustomUser, pk=owner_id)
        due_on = request.data.get("due_on")
        if isinstance(due_on, str) and due_on.strip():
            try:
                due_on = datetime.date.fromisoformat(due_on)
            except ValueError:
                return Response(
                    {"detail": "due_on must be ISO format (YYYY-MM-DD)."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        else:
            due_on = None
        try:
            action_row = create_corrective_action(
                finding=finding,
                actor=request.user,
                owner=owner,
                title=title,
                description=request.data.get("description", ""),
                due_on=due_on,
            )
        except QmsTransitionError as exc:
            return _refusal(exc)
        return Response(
            CorrectiveActionSerializer(action_row).data,
            status=status.HTTP_201_CREATED,
        )


class CorrectiveActionViewSet(viewsets.ModelViewSet):
    """Corrective actions: writers see all, owners see their own.

    An owner who is not a compliance writer may still move their own
    action forward (``in_progress`` / ``evidence_submitted``) — the work
    is theirs; verification and closure stay with compliance.
    """

    queryset = CorrectiveAction.objects.select_related(
        "finding", "finding__audit", "owner", "verified_by", "closed_by"
    ).all()
    serializer_class = CorrectiveActionSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.action in ("list", "retrieve", "transition"):
            return [IsAuthenticated()]
        return [IsAuthenticated(), ComplianceWriter()]

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if may_write_compliance(user):
            return qs
        return qs.filter(owner=user)

    def perform_create(self, serializer):
        finding = serializer.validated_data["finding"]
        action_row = create_corrective_action(
            finding=finding,
            actor=self.request.user,
            owner=serializer.validated_data.get("owner"),
            title=serializer.validated_data["title"],
            description=serializer.validated_data.get("description", ""),
            due_on=serializer.validated_data.get("due_on"),
        )
        serializer.instance = action_row

    @action(detail=True, methods=["post"])
    def transition(self, request, pk=None):
        """POST /corrective-actions/{id}/transition/

        Body: {"to_status": "in_progress", "evidence": "...",
               "verification_notes": "...", "notes": "..."}
        """
        action_row = self.get_object()
        to_status = (request.data.get("to_status") or "").strip()
        user = request.user

        owner_may_progress = (
            not may_write_compliance(user)
            and action_row.owner_id == user.id
            and to_status in ("in_progress", "evidence_submitted")
        )
        if not (may_write_compliance(user) or owner_may_progress):
            return Response(
                {
                    "detail": "Only compliance staff may move this action "
                    "beyond in-progress/evidence."
                },
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            transition_corrective_action(
                action_row,
                to_status,
                user,
                notes=request.data.get("notes", ""),
                evidence=request.data.get("evidence"),
                verification_notes=request.data.get("verification_notes", ""),
            )
        except QmsTransitionError as exc:
            return _refusal(exc)
        return Response(self.get_serializer(action_row).data)


# ---------------------------------------------------------------------------
# Safety risk register
# ---------------------------------------------------------------------------


class SafetyRiskViewSet(viewsets.ModelViewSet):
    """SMS risk register — likelihood × severity, controls, residual risk."""

    queryset = SafetyRiskEntry.objects.select_related("institution", "owner", "accepted_by").all()
    serializer_class = SafetyRiskSerializer
    permission_classes = [IsAuthenticated, ComplianceWriter]

    def perform_create(self, serializer):
        institution = resolve_write_institution(
            refusal="No institution exists to register risks in."
        )
        entry = serializer.save(institution=institution, created_by=self.request.user)
        _audit(
            "aviation.safety_risk_registered",
            "safety_risk_entry",
            entry.id,
            self.request.user,
            band=entry.risk_band,
            score=entry.initial_risk,
        )
        _emit("risk.created", _risk_payload(entry), event_id=f"risk-created-{entry.pk}")

    def perform_update(self, serializer):
        previous = serializer.instance.status
        entry = serializer.save()
        _audit(
            "aviation.safety_risk_updated",
            "safety_risk_entry",
            entry.id,
            self.request.user,
            status=entry.status,
            residual_band=entry.residual_band,
        )
        if entry.status == "closed" and previous != "closed":
            self._emit_risk_closed(entry)

    @staticmethod
    def _emit_risk_closed(entry) -> None:
        """A closure carries its own moment: risks may be re-mitigated and
        closed again, so the event id is unique per closure."""
        when = entry.closed_at or timezone.now()
        payload = _risk_payload(entry)
        payload["closed_at"] = entry.closed_at.isoformat() if entry.closed_at else None
        payload["closed_by"] = entry.closed_by.email if entry.closed_by_id else None
        _emit(
            "risk.closed",
            payload,
            event_id=(f"risk-closed-{entry.pk}-{when.strftime('%Y%m%d%H%M%S%f')}"),
        )

    def _set_status(self, request, status_value, **extra):
        entry = self.get_object()
        previous = entry.status
        entry.status = status_value
        for field, value in extra.items():
            setattr(entry, field, value)
        entry.save()
        _audit(
            f"aviation.safety_risk_{status_value}",
            "safety_risk_entry",
            entry.id,
            request.user,
            residual_band=entry.residual_band,
        )
        if status_value == "closed" and previous != "closed":
            self._emit_risk_closed(entry)
        return Response(self.get_serializer(entry).data)

    @action(detail=True, methods=["post"])
    def mitigate(self, request, pk=None):
        """POST /safety-risks/{id}/mitigate/ — controls in place."""
        return self._set_status(request, "mitigated")

    @action(detail=True, methods=["post"])
    def accept(self, request, pk=None):
        """POST /safety-risks/{id}/accept/ — a named person accepts the risk."""
        return self._set_status(
            request,
            "accepted",
            accepted_by=request.user,
            accepted_at=timezone.now(),
        )

    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        """POST /safety-risks/{id}/close/"""
        return self._set_status(request, "closed", closed_by=request.user, closed_at=timezone.now())

    @action(detail=False, methods=["get"])
    def summary(self, request):
        """GET /safety-risks/summary/ — register health by risk band."""
        return Response(risk_summary())


# ---------------------------------------------------------------------------
# Licensing & currency
# ---------------------------------------------------------------------------


class _CredentialViewSet(viewsets.ModelViewSet):
    """Shared behaviour for licence / medical / rating rows.

    Reads: your own rows always; writers see everyone. Writes: compliance
    staff (recording somebody's credential is staff work).
    """

    permission_classes = [IsAuthenticated]
    pilot_field = "pilot"

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated()]
        return [IsAuthenticated(), ComplianceWriter()]

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if not may_write_compliance(user):
            qs = qs.filter(**{self.pilot_field: user})
        else:
            pilot_id = self.request.query_params.get("pilot")
            if pilot_id:
                qs = qs.filter(**{f"{self.pilot_field}_id": pilot_id})
        state = self.request.query_params.get("state")
        if state:
            # ``expiry_state`` is derived per row (not a column), so match
            # in Python and hand the ids back to the queryset — returning a
            # list here would break pagination.
            matching = [row.pk for row in qs if row.expiry_state() == state]
            qs = qs.filter(pk__in=matching)
        return qs

    def perform_create(self, serializer):
        row = serializer.save(recorded_by=self.request.user)
        _audit(
            f"aviation.{self.audit_prefix}_recorded",
            self.target_type,
            row.id,
            self.request.user,
            pilot_id=getattr(row, "pilot_id", None),
            expires_on=str(row.expires_on or ""),
        )


class PilotLicenseViewSet(_CredentialViewSet):
    queryset = PilotLicense.objects.select_related("pilot", "recorded_by").all()
    serializer_class = PilotLicenseSerializer
    audit_prefix = "licence"
    target_type = "pilot_licence"


class MedicalCertificateViewSet(_CredentialViewSet):
    queryset = MedicalCertificate.objects.select_related("pilot", "recorded_by").all()
    serializer_class = MedicalCertificateSerializer
    audit_prefix = "medical_certificate"
    target_type = "medical_certificate"


class TypeRatingViewSet(_CredentialViewSet):
    queryset = TypeRating.objects.select_related("pilot", "aircraft_type", "recorded_by").all()
    serializer_class = TypeRatingSerializer
    audit_prefix = "type_rating"
    target_type = "type_rating"


class CurrencyView(APIView):
    """GET /api/aviation/currency/?user=&horizon_days=

    Your own currency ledger by default; another pilot's requires QMS
    authority. Each credential reports one state and days-to-expiry, and
    ``can_fly`` is the dispatcher's go/no-go for booking a slot today.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from accounts.models.custom_user import CustomUser

        user = request.user
        target_param = request.query_params.get("user")
        if target_param and str(target_param) != str(user.pk):
            if not may_write_compliance(user):
                return Response(
                    {"detail": "Only compliance staff may read another pilot's currency."},
                    status=status.HTTP_403_FORBIDDEN,
                )
            target = get_object_or_404(CustomUser, pk=target_param)
        else:
            target = user
        horizon = request.query_params.get("horizon_days")
        try:
            horizon_days = int(horizon) if horizon else 30
        except ValueError:
            return Response(
                {"detail": "horizon_days must be an integer."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        report = currency_report(target, horizon_days)
        _audit(
            "aviation.currency_viewed", "user", target.id, request.user, horizon_days=horizon_days
        )
        return Response(report)


class ExpiryAlertsView(APIView):
    """POST /api/aviation/currency/alerts/

    Body: {"horizon_days": 30, "dry_run": false} — scans every pilot and
    alerts the pilot, their instructors and the coordinators. The same
    code path runs from the ``alert_licence_expiry`` management command.
    """

    permission_classes = [IsAuthenticated, ComplianceWriter]

    def post(self, request):
        horizon = request.data.get("horizon_days", 30)
        try:
            horizon_days = int(horizon)
        except (TypeError, ValueError):
            return Response(
                {"detail": "horizon_days must be an integer."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        summary = send_expiry_alerts(
            horizon_days=horizon_days,
            actor=request.user,
            dry_run=bool(request.data.get("dry_run")),
        )
        return Response(summary)


# ---------------------------------------------------------------------------
# Part-IS requirement mapping
# ---------------------------------------------------------------------------


class ComplianceRequirementViewSet(viewsets.ModelViewSet):
    """The requirement catalogue (reference subset of Part-IS, extensible)."""

    queryset = ComplianceRequirement.objects.prefetch_related("evidence").all()
    serializer_class = ComplianceRequirementSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated()]
        return [IsAuthenticated(), ComplianceWriter()]

    def get_queryset(self):
        qs = super().get_queryset()
        authority = self.request.query_params.get("authority")
        if authority:
            qs = qs.filter(authority=authority)
        category = self.request.query_params.get("category")
        if category:
            qs = qs.filter(category=category)
        return qs

    @action(detail=False, methods=["post"], url_path="import_part_is")
    def import_part_is_view(self, request):
        """POST /compliance-requirements/import_part_is/ — idempotent."""
        authority = request.data.get("authority") or "part_is"
        summary = import_part_is(authority=authority, actor=request.user)
        return Response(summary, status=status.HTTP_201_CREATED)


class RequirementEvidenceViewSet(viewsets.ModelViewSet):
    queryset = RequirementEvidence.objects.select_related(
        "requirement", "verified_by", "recorded_by"
    ).all()
    serializer_class = RequirementEvidenceSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated()]
        return [IsAuthenticated(), ComplianceWriter()]

    def get_queryset(self):
        qs = super().get_queryset()
        requirement = self.request.query_params.get("requirement")
        if requirement:
            qs = qs.filter(requirement_id=requirement)
        return qs

    def perform_create(self, serializer):
        evidence = serializer.save(recorded_by=self.request.user)
        _audit(
            "aviation.requirement_evidence_recorded",
            "requirement_evidence",
            evidence.id,
            self.request.user,
            requirement=evidence.requirement.code,
        )


class ComplianceCoverageView(APIView):
    """GET /api/aviation/compliance-coverage/?authority=part_is

    Coverage per authority: how many requirements are met, partial or a
    gap — the one number an ISO 27001 / Part-IS conversation needs.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        authority = request.query_params.get("authority")
        qs = ComplianceRequirement.objects.prefetch_related("evidence")
        if authority:
            qs = qs.filter(authority=authority)
        requirements = list(qs)
        met = [r for r in requirements if r.coverage_state == "met"]
        partial = [r for r in requirements if r.coverage_state == "partial"]
        gaps = [r for r in requirements if r.coverage_state == "gap"]
        mandatory_gaps = [r for r in gaps if r.mandatory]
        return Response(
            {
                "authority": authority,
                "total": len(requirements),
                "met": len(met),
                "partial": len(partial),
                "gap": len(gaps),
                "mandatory_gaps": len(mandatory_gaps),
                "coverage_percent": (
                    round(len(met) / len(requirements) * 100, 1) if requirements else 0.0
                ),
                "gaps": [
                    {
                        "code": r.code,
                        "title": r.title,
                        "category": r.category,
                        "authority": r.authority,
                        "mandatory": r.mandatory,
                    }
                    for r in mandatory_gaps
                ],
            }
        )
