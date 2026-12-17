"""
Certificate lifecycle API (Phase 3, Sprint 16 — Part III §3.4).

Endpoints (tenant-scoped, mounted under /api/):

  GET/POST             /api/aviation/certificate-runs/
  GET                  /api/aviation/certificate-runs/desk/
  GET                  /api/aviation/certificate-runs/{id}/
  POST                 /api/aviation/certificate-runs/{id}/mark-delivered/
  POST                 /api/aviation/certificate-runs/{id}/record-result/
  POST                 /api/aviation/certificate-runs/{id}/verify/
  POST                 /api/aviation/certificate-runs/{id}/approve/
  POST                 /api/aviation/certificate-runs/{id}/generate/
  POST                 /api/aviation/certificate-runs/{id}/release/
  POST                 /api/aviation/certificate-runs/{id}/remediate/
  GET/POST             /api/aviation/certificate-templates/
  GET/PATCH/DELETE     /api/aviation/certificate-templates/{id}/
  GET                  /api/aviation/certificates/mine/           (student)
  GET                  /api/aviation/certificates/{id}/download/?as=pdf|docx
  POST                 /api/aviation/certificates/{id}/revoke/
  GET                  /certificates/verify/{code}                (public, no auth)

Authority model, which is the whole point of the sprint:

- reading a run you own, or the desk, needs ``certificate.view``;
- requesting and remediating needs ``certificate.request``;
- recording a result needs ``certificate.record_results`` — held by
  **examiners**, who deliberately do not hold ``certificate.approve``;
- approving, generating, releasing and revoking need ``certificate.approve``,
  which only admins hold.

An instructor cannot approve. An examiner cannot release. A student cannot see
a certificate before release. Each of those returns 403 **and writes an audit
row**, because "somebody tried to release their own certificate" is a fact an
auditor wants.

The download endpoint is gated on ``state=completed`` *in the service*, not
only in the viewset, so there is one rule for "released" rather than two that
can drift.

The artefact is selected with ``?as=``, not ``?format=``. ``format`` is
DRF's reserved renderer-override parameter: with only ``JSONRenderer``
registered, ``?format=pdf`` is not a bad request — it is an unmatched renderer
and the framework answers **404**, which is indistinguishable from a broken
link. Same convention as ``aviation.audit_views``.
"""

from __future__ import annotations

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import status, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from aviation.api_views import RequireSystemPerm
from aviation.certificate_models import (
    Certificate,
    CertificateRun,
    CertificateTemplate,
)
from aviation.certificate_serializers import (
    CertificateApproveSerializer,
    CertificateGenerateSerializer,
    CertificateRunRequestSerializer,
    CertificateRunSerializer,
    CertificateTemplateSerializer,
    CertificateVerifySerializer,
    ExaminerResultRequestSerializer,
    RevokeSerializer,
)
from aviation.services import certificates as cert_service
from core_platform.rbac import Permission


def _refusal(exc) -> Response:
    """A service refusal is 403 when it is about the actor, 409 when it is
    about the run. Getting this backwards tells a client to retry something
    that will never succeed."""
    if isinstance(exc, cert_service.CertificateForbidden):
        return Response(exc.as_dict(), status=status.HTTP_403_FORBIDDEN)
    return Response(exc.as_dict(), status=status.HTTP_409_CONFLICT)


def _run(payload, request) -> Response:
    """Map a service call's outcome to a response, refusals included."""
    try:
        result = payload()
    except (cert_service.CertificateRefused, cert_service.CertificateForbidden) as exc:
        return _refusal(exc)
    if isinstance(result, CertificateRun):
        return Response(
            cert_service.run_view(result),
            status=status.HTTP_200_OK,
        )
    if isinstance(result, Certificate):
        return Response(
            cert_service.run_view(result.run),
            status=status.HTTP_200_OK,
        )
    return Response(result, status=status.HTTP_200_OK)


class CertificateTemplateViewSet(viewsets.ModelViewSet):
    """Templates are admin surface (Admin → Course Settings)."""

    queryset = CertificateTemplate.objects.select_related("institution", "course").all()
    serializer_class = CertificateTemplateSerializer

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [RequireSystemPerm(Permission.CERTIFICATE_VIEW)]
        return [RequireSystemPerm(Permission.CERTIFICATE_APPROVE)]

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)

    @action(detail=True, methods=["get"])
    def preview(self, request, pk=None):
        """The placeholders this template will resolve, and their values.

        Useful before issuing anything: an admin can see what a certificate
        will actually say for a real student without creating a run.
        """
        template = self.get_object()
        from academic.models.enrollment import Enrollment

        enrollment_id = request.query_params.get("enrollment")
        if not enrollment_id:
            return Response(
                {
                    "code": "enrollment_required",
                    "detail": "Pass ?enrollment=<id> to preview against a student.",
                    "fields": [],
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        enrollment = get_object_or_404(
            Enrollment.objects.select_related(
                "student",
                "course_offering__course",
            ),
            pk=enrollment_id,
        )
        fields = cert_service.render_fields(_FakeRun(enrollment))
        return Response(
            {
                "template": template.pk,
                "enrollment": enrollment.pk,
                "fields": fields,
                "body": cert_service._render_body(template.body_template, fields),
            }
        )


class _FakeRun:
    """Enough of a run to resolve template placeholders for a preview."""

    def __init__(self, enrollment):
        self.enrollment = enrollment
        self.institution = enrollment.course_offering.course.institution
        self.results = []
        self.attempt = 1


class CertificateRunViewSet(viewsets.ReadOnlyModelViewSet):
    """
    The workflow. Writes are actions, not a generic PATCH.

    There is deliberately no ``update``/``partial_update``: a run's stage and
    state are not fields a client may set, so the only way to move one is to
    perform the stage. Adding a writable field here would be the easiest way
    to break the sprint's central guarantee.
    """

    queryset = CertificateRun.objects.select_related(
        "enrollment__student",
        "enrollment__course_offering__course",
        "institution",
        "template",
    ).prefetch_related("results__examiner", "events__actor")
    serializer_class = CertificateRunSerializer

    def retrieve(self, request, *args, **kwargs):
        """One run, in the same shape every action answers with.

        Returning the DRF serializer here would mean the response to "do the
        next thing" and the response to "show me that thing" disagree — and
        the desk needs the ``certificate`` block, which only ``run_view``
        (via ``visible_certificate``) is allowed to produce.
        """
        return Response(cert_service.run_view(self.get_object()))

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [RequireSystemPerm(Permission.CERTIFICATE_VIEW)]
        if self.action == "desk":
            # ``?mine=1`` is scoped to the caller by the service, so a student
            # may have their own desk. The whole-tent view needs certificate.view.
            if self.request.query_params.get("mine") == "1":
                return [IsAuthenticated()]
            return [RequireSystemPerm(Permission.CERTIFICATE_VIEW)]
        # The stage itself re-checks the actor; this is the coarse gate that
        # stops a student sending a release request at all.
        return [IsAuthenticated()]

    @action(detail=False, methods=["get", "post"])
    def desk(self, request):
        """The workflow desk, exceptions first."""
        if request.method == "GET":
            instructor = None
            student = None
            if request.query_params.get("mine") == "1":
                if not request.user.is_staff and request.user.role == "student":
                    student = request.user
                else:
                    instructor = request.user
            return Response(cert_service.desk(instructor=instructor, student=student))

        body = CertificateRunRequestSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        from academic.models.enrollment import Enrollment

        enrollment = get_object_or_404(
            Enrollment.objects.select_related(
                "student",
                "course_offering__course",
            ),
            pk=body.validated_data["enrollment"],
        )
        template = None
        if template_id := body.validated_data.get("template"):
            template = get_object_or_404(CertificateTemplate, pk=template_id)

        return _run(
            lambda: cert_service.request_run(
                enrollment=enrollment,
                actor=request.user,
                template=template,
                pass_threshold=body.validated_data["pass_threshold"],
            ),
            request,
        )

    @action(detail=True, methods=["post"], url_path="mark-delivered")
    def mark_delivered(self, request, pk=None):
        run = self.get_object()
        note = str(request.data.get("note", ""))
        return _run(
            lambda: cert_service.mark_delivered(run=run, actor=request.user, note=note),
            request,
        )

    @action(detail=True, methods=["post"], url_path="record-result")
    def record_result(self, request, pk=None):
        run = self.get_object()
        body = ExaminerResultRequestSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return _run(
            lambda: cert_service.record_result(
                run=run,
                actor=request.user,
                outcome=body.validated_data["outcome"],
                score=body.validated_data.get("score"),
                notes=body.validated_data.get("notes", ""),
            ),
            request,
        )

    @action(detail=True, methods=["post"])
    def verify(self, request, pk=None):
        run = self.get_object()
        return _run(lambda: cert_service.verify_pass_mark(run=run, actor=request.user), request)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        run = self.get_object()
        body = CertificateApproveSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return _run(
            lambda: cert_service.approve(
                run=run,
                actor=request.user,
                note=body.validated_data["note"],
            ),
            request,
        )

    @action(detail=True, methods=["post"])
    def generate(self, request, pk=None):
        run = self.get_object()
        body = CertificateGenerateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return _run(
            lambda: cert_service.generate(
                run=run,
                actor=request.user,
                use_esign_bridge=body.validated_data["use_esign_bridge"],
            ),
            request,
        )

    @action(detail=True, methods=["post"])
    def release(self, request, pk=None):
        run = self.get_object()
        return _run(lambda: cert_service.release(run=run, actor=request.user), request)

    @action(detail=True, methods=["post"])
    def remediate(self, request, pk=None):
        run = self.get_object()
        return _run(
            lambda: cert_service.start_remediation(run=run, actor=request.user),
            request,
        )


class CertificateViewSet(viewsets.ReadOnlyModelViewSet):
    """Released certificates, the student's own list, and download."""

    queryset = Certificate.objects.select_related(
        "run__enrollment__student",
        "run__institution",
        "run__enrollment__course_offering__course",
    )
    serializer_class = None

    def get_permissions(self):
        if self.action in ("mine",):
            return [IsAuthenticated()]
        if self.action == "download":
            return [IsAuthenticated()]
        return [RequireSystemPerm(Permission.CERTIFICATE_VIEW)]

    def list(self, request, *args, **kwargs):
        return Response({"count": 0, "results": []})

    @action(detail=False, methods=["get"])
    def mine(self, request):
        """
        What the signed-in student has.

        A run that has not been released contributes its *stage* and the words
        "Pending approval" — never a number, never a download link. That
        distinction lives in ``services.certificates.visible_certificate``, so
        it cannot be forgotten at another call site.
        """
        runs = (
            CertificateRun.objects.filter(enrollment__student=request.user)
            .select_related(
                "enrollment__course_offering__course",
                "institution",
            )
            .prefetch_related("results__examiner")
            .order_by("-created_at")
        )
        return Response(
            {
                "runs": [cert_service.run_view(r, for_student=True) for r in runs],
                "certificates": [
                    cert_service.run_view(r)
                    for r in runs
                    if cert_service.visible_certificate(r) is not None
                ],
            }
        )

    @action(detail=True, methods=["get"])
    def download(self, request, pk=None):
        """
        Fetch the artefact.

        Refused before release with a 409 that says why, **not** a 404: the
        student is entitled to know their certificate exists and is awaiting
        approval, and a silent 404 is indistinguishable from a broken link.
        """
        certificate = get_object_or_404(self.get_queryset(), pk=pk)
        fmt = (request.query_params.get("as") or "pdf").lower()
        if fmt not in ("pdf", "docx"):
            return Response(
                {"code": "bad_format", "detail": "format must be pdf or docx."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        run = certificate.run
        from core_platform.rbac import has_permission

        allowed = run.enrollment.student_id == request.user.pk or has_permission(
            request.user, Permission.CERTIFICATE_APPROVE
        )

        released = cert_service.visible_certificate(run) is not None
        if not allowed or not released:
            from aviation.services.certificates import CertificateRefused

            detail = (
                "This certificate has not been released yet."
                if allowed
                else "You may only download your own certificates."
            )
            return Response(
                CertificateRefused(
                    detail,
                    code="not_released" if allowed else "forbidden",
                ).as_dict(),
                status=status.HTTP_403_FORBIDDEN if not allowed else status.HTTP_409_CONFLICT,
            )

        payload = certificate.pdf if fmt == "pdf" else certificate.docx
        if not payload:
            return Response(
                {"code": "artefact_missing", "detail": f"The {fmt.upper()} has not been rendered."},
                status=status.HTTP_404_NOT_FOUND,
            )
        content_type = (
            "application/pdf"
            if fmt == "pdf"
            else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
        response = HttpResponse(bytes(payload), content_type=content_type)
        response["Content-Disposition"] = (
            f'attachment; filename="{certificate.certificate_number}.{fmt}"'
        )
        return response

    @action(detail=True, methods=["post"])
    def revoke(self, request, pk=None):
        certificate = get_object_or_404(self.get_queryset(), pk=pk)
        body = RevokeSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            cert_service.revoke(
                certificate=certificate,
                actor=request.user,
                reason=body.validated_data["reason"],
            )
        except (cert_service.CertificateRefused, cert_service.CertificateForbidden) as exc:
            return _refusal(exc)
        return Response(cert_service.run_view(certificate.run))


@api_view(["GET"])
@permission_classes([AllowAny])
def public_verify(request, code: str):
    """
    The QR's destination. Unauthenticated on purpose — that is the point of a
    verification code, and a stranger verifying a certificate is not a user of
    this tenant.

    Deliberately thin: holder, course, issuer, status. No scores, no internal
    ids, no template body. A public endpoint that leaked the grade behind a
    certificate would be a new finding every time someone shared a link.
    """
    result = cert_service.verify(code)
    return Response(
        CertificateVerifySerializer(result).data,
        status=status.HTTP_200_OK,
    )


class CertificateDashboardView(APIView):
    """A student's certificates, as the dashboard shows them."""

    def get(self, request):
        runs = (
            CertificateRun.objects.filter(enrollment__student=request.user)
            .select_related("enrollment__course_offering__course", "institution")
            .prefetch_related("results__examiner")
            .order_by("-created_at")
        )
        return Response(
            {
                "pending": [
                    cert_service.run_view(r, for_student=True)
                    for r in runs
                    if cert_service.visible_certificate(r) is None
                ],
                "certificates": [
                    cert_service.run_view(r)
                    for r in runs
                    if cert_service.visible_certificate(r) is not None
                ],
            }
        )
