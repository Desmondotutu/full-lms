"""URL routing for the aviation training module (Sprints 7–8)."""

from django.urls import path
from rest_framework.routers import DefaultRouter

from aviation.api_views import (
    AircraftTypeViewSet,
    CompetencyAssessmentViewSet,
    CompetencyFrameworkViewSet,
    FlightLogEntryViewSet,
    InstructorEndorsementViewSet,
    ProgressionViewSet,
    StageWaiverViewSet,
    SyllabusVersionViewSet,
    SyllabusViewSet,
    TrainingCheckViewSet,
    TrainingRecordViewSet,
    TrainingStageViewSet,
    TypeCertificateViewSet,
)
from aviation.audit_views import (
    AuditReadinessView,
    AuthorityCatalogueView,
    RegulatoryAuditReportView,
    StudentAuditReadinessView,
    TrainingRecordExportView,
)
from aviation.certificate_views import (
    CertificateDashboardView,
    CertificateRunViewSet,
    CertificateTemplateViewSet,
    CertificateViewSet,
    public_verify,
)
from aviation.compliance_views import (
    ComplianceAuditViewSet,
    ComplianceCoverageView,
    ComplianceFindingViewSet,
    ComplianceRequirementViewSet,
    CorrectiveActionViewSet,
    CurrencyView,
    ExpiryAlertsView,
    MedicalCertificateViewSet,
    PilotLicenseViewSet,
    RequirementEvidenceViewSet,
    SafetyRiskViewSet,
    TypeRatingViewSet,
)
from aviation.report_views import (
    FlightHoursReportView,
    RegulatoryComplianceDashboardView,
    SimulatorUsageReportView,
)
from aviation.scheduling_views import (
    DutyStatusView,
    DutyTimePolicyViewSet,
    ResourceBookingViewSet,
    SchedulePeopleView,
)
from aviation.security_incident_views import SecurityIncidentViewSet
from aviation.simulator_views import (
    SimulatorComplianceView,
    SimulatorMaintenanceViewSet,
    SimulatorSessionViewSet,
    SimulatorViewSet,
)
from aviation.sync_views import FlightLogSyncView

router = DefaultRouter()
router.register(r"aviation/syllabi", SyllabusViewSet, basename="aviation-syllabus")
router.register(
    r"aviation/syllabus-versions",
    SyllabusVersionViewSet,
    basename="aviation-syllabus-version",
)
router.register(r"aviation/stages", TrainingStageViewSet, basename="aviation-stage")
router.register(r"aviation/progressions", ProgressionViewSet, basename="aviation-progression")
router.register(r"aviation/stage-waivers", StageWaiverViewSet, basename="aviation-stage-waiver")
router.register(r"aviation/aircraft-types", AircraftTypeViewSet, basename="aviation-aircraft-type")
router.register(
    r"aviation/type-certificates",
    TypeCertificateViewSet,
    basename="aviation-type-certificate",
)
router.register(
    r"aviation/flight-logs",
    FlightLogEntryViewSet,
    basename="aviation-flight-log",
)
router.register(
    r"aviation/training-checks",
    TrainingCheckViewSet,
    basename="aviation-training-check",
)
router.register(
    r"aviation/endorsements",
    InstructorEndorsementViewSet,
    basename="aviation-endorsement",
)
router.register(
    r"aviation/training-records",
    TrainingRecordViewSet,
    basename="aviation-training-record",
)
router.register(
    r"aviation/competency-frameworks",
    CompetencyFrameworkViewSet,
    basename="aviation-competency-framework",
)
router.register(
    r"aviation/competency-assessments",
    CompetencyAssessmentViewSet,
    basename="aviation-competency-assessment",
)

# Sprint 10 — scheduling & resource management.
router.register(r"aviation/bookings", ResourceBookingViewSet, basename="aviation-booking")
router.register(r"aviation/duty-policies", DutyTimePolicyViewSet, basename="aviation-duty-policy")

# Sprint 15 — simulator fleet, maintenance & session logging.
router.register(r"aviation/simulators", SimulatorViewSet, basename="aviation-simulator")
router.register(
    r"aviation/simulator-sessions", SimulatorSessionViewSet, basename="aviation-simulator-session"
)
router.register(
    r"aviation/simulator-maintenance",
    SimulatorMaintenanceViewSet,
    basename="aviation-simulator-maintenance",
)

# Sprint 16 — the six-stage certificate lifecycle.
router.register(
    r"aviation/certificate-templates",
    CertificateTemplateViewSet,
    basename="aviation-certificate-template",
)
router.register(
    r"aviation/certificate-runs", CertificateRunViewSet, basename="aviation-certificate-run"
)
router.register(r"aviation/certificates", CertificateViewSet, basename="aviation-certificate")

# Sprint 11 — QMS/SMS, licensing & Part-IS compliance.
router.register(
    r"aviation/compliance-audits",
    ComplianceAuditViewSet,
    basename="aviation-compliance-audit",
)
router.register(
    r"aviation/compliance-findings",
    ComplianceFindingViewSet,
    basename="aviation-compliance-finding",
)
router.register(
    r"aviation/corrective-actions",
    CorrectiveActionViewSet,
    basename="aviation-corrective-action",
)
router.register(r"aviation/safety-risks", SafetyRiskViewSet, basename="aviation-safety-risk")
router.register(r"aviation/pilot-licences", PilotLicenseViewSet, basename="aviation-pilot-licence")
router.register(
    r"aviation/medical-certificates",
    MedicalCertificateViewSet,
    basename="aviation-medical-certificate",
)
router.register(r"aviation/type-ratings", TypeRatingViewSet, basename="aviation-type-rating")
router.register(
    r"aviation/compliance-requirements",
    ComplianceRequirementViewSet,
    basename="aviation-compliance-requirement",
)
router.register(
    r"aviation/requirement-evidence",
    RequirementEvidenceViewSet,
    basename="aviation-requirement-evidence",
)

# Security incidents (T-ISO-02) — detection → containment → notification → closure.
router.register(
    r"aviation/security-incidents",
    SecurityIncidentViewSet,
    basename="aviation-security-incident",
)

urlpatterns = [
    path(
        "aviation/simulator-compliance/",
        SimulatorComplianceView.as_view(),
        name="aviation-simulator-compliance",
    ),
    # Sprint 24 — offline flight-record capture replay (idempotent on
    # client_uuid) and the regulator-facing audit report form.
    path("aviation/flight-log/sync/", FlightLogSyncView.as_view(), name="aviation-flight-log-sync"),
    path(
        "aviation/reports/regulatory-audit/",
        RegulatoryAuditReportView.as_view(),
        name="aviation-regulatory-audit-report",
    ),
    # Sprint 27 — Blackboard-mapping aggregate reports (rows #27–33):
    # own-record flight-hours chart, tenant simulator usage, and the
    # credential-expiry / readiness dashboard behind audit rights.
    path(
        "aviation/reports/flight-hours/",
        FlightHoursReportView.as_view(),
        name="aviation-report-flight-hours",
    ),
    path(
        "aviation/reports/simulator-usage/",
        SimulatorUsageReportView.as_view(),
        name="aviation-report-simulator-usage",
    ),
    path(
        "aviation/reports/regulatory-compliance/",
        RegulatoryComplianceDashboardView.as_view(),
        name="aviation-report-regulatory-compliance",
    ),
    # Phase 3 Sprint 16: the QR's destination. No authentication — a stranger
    # verifying a certificate is the entire use case, and the answer is
    # deliberately thin (holder, course, issuer, status; never a score).
    path("certificates/verify/<str:code>", public_verify, name="certificate-verify"),
    path(
        "aviation/certificate-dashboard/",
        CertificateDashboardView.as_view(),
        name="aviation-certificate-dashboard",
    ),
    path("aviation/duty-status/", DutyStatusView.as_view(), name="aviation-duty-status"),
    path(
        "aviation/schedule-people/", SchedulePeopleView.as_view(), name="aviation-schedule-people"
    ),
    path("aviation/currency/", CurrencyView.as_view(), name="aviation-currency"),
    path("aviation/currency/alerts/", ExpiryAlertsView.as_view(), name="aviation-expiry-alerts"),
    path(
        "aviation/compliance-coverage/",
        ComplianceCoverageView.as_view(),
        name="aviation-compliance-coverage",
    ),
    # Phase 2 Sprint 12: one-click audit readiness (Part V/VI).
    path(
        "aviation/audit/authorities/",
        AuthorityCatalogueView.as_view(),
        name="aviation-audit-authorities",
    ),
    path(
        "aviation/audit-readiness/", AuditReadinessView.as_view(), name="aviation-audit-readiness"
    ),
    path(
        "aviation/audit-readiness/<int:user_id>/",
        StudentAuditReadinessView.as_view(),
        name="aviation-audit-readiness-student",
    ),
    path(
        "aviation/training-records/<int:user_id>/export/",
        TrainingRecordExportView.as_view(),
        name="aviation-training-record-export",
    ),
] + router.urls
