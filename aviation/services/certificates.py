"""
Certificate workflow engine (Phase 3, Sprint 16 — Part III §3.4).

The six stages, in the order the blueprint fixes them:

    Course Completion → Examiner Assessment → Pass Mark Verification
    → Admin Approval → Certificate Generation → Student Dashboard Release

Two rules make this a workflow rather than a set of booleans:

1. **A stage is entered by doing the stage, not by flipping a flag.** The only
   way ``run.stage`` changes is through the functions in this module, and each
   one checks that the run is *at* the stage it is being asked to leave.
2. **The actor is part of the transition, not part of the record.** Every
   function takes the actor, checks what the actor may do, and writes a
   :class:`~aviation.certificate_models.CertificateStageEvent` whether the
   attempt succeeded or was refused. A refused transition is the interesting
   one — "examiner tried to approve their own certificate" is a fact an auditor
   wants to find, so it is recorded rather than swallowed.

Refusals come in two kinds and the distinction matters to a client:

- :class:`CertificateForbidden` — *who you are* is wrong (403). An examiner
  approving, an instructor self-approving, a student reading someone else's
  certificate before release.
- :class:`CertificateRefused` — *where the run is* is wrong (409). Approving
  before the examiner has recorded a result, generating twice, logging a result
  for a run already verified.

Rendering (reportlab / python-docx), signing (X.509 via ``cryptography``) and
the e-signature bridge all live here too, because the guarantee that a released
certificate's bytes match the run that produced them is only true if one module
produces them.
"""

from __future__ import annotations

import base64
import contextlib
import io
import logging
import secrets
from decimal import Decimal, InvalidOperation
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from core_platform.audit import AuditLogger
from core_platform.rbac import AuthContext, Permission, has_permission

# --------------------------------------------------------------------------
# Refusals
# --------------------------------------------------------------------------


class CertificateRefused(Exception):
    """The run is not in a state that allows this. 409."""

    def __init__(
        self, detail: str, *, code: str = "workflow_conflict", remediation: dict | None = None
    ):
        self.detail = detail
        self.code = code
        self.remediation = remediation
        super().__init__(detail)

    def as_dict(self) -> dict:
        return {"code": self.code, "detail": self.detail, "remediation": self.remediation}


class CertificateForbidden(Exception):
    """The actor may not do this. 403. Always audited."""

    def __init__(self, detail: str, *, code: str = "forbidden"):
        self.detail = detail
        self.code = code
        super().__init__(detail)

    def as_dict(self) -> dict:
        return {"code": self.code, "detail": self.detail}


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------


def _audit(event: str, target_type: str, target_id, actor, **metadata) -> None:
    """Write one audit row.

    The parameter is ``event`` rather than ``action`` so that a caller can put
    ``action="mark_delivered"`` into the *metadata* dict without colliding with
    it — which it does, every time it wants to name the step that was refused.
    """
    with contextlib.suppress(Exception):
        AuditLogger().log(
            actor=actor,
            action=event,
            target_type=target_type,
            target_id=target_id,
            metadata=metadata,
        )


def _examiner_result(run):
    """The result on a run, or ``None``.

    A template preview has no run row yet and stands in a bare sequence, so this
    accepts a manager *or* a list rather than assuming a queryset.
    """
    results = getattr(run, "results", None)
    if results is None:
        return None
    first = getattr(results, "first", None)
    if callable(first):
        return first()
    return results[0] if results else None


def _name(user: Any) -> str:
    if user is None:
        return ""
    return (
        (getattr(user, "get_full_name", lambda: "")() or "").strip()
        or getattr(user, "email", "")
        or ""
    )


def _ctx(user) -> AuthContext:
    return AuthContext(user=user)


def _require(user, permission: Permission, what: str) -> None:
    """
    Permission check that always leaves a trace when it fails.

    **The rule this module follows everywhere:** a refusal is raised *outside*
    any open transaction, so the audit row it writes is not rolled back with it.
    Decorating a stage function with ``@transaction.atomic`` and then raising
    from it silently erases the very evidence the blueprint asks for — the
    attempt looks like it never happened. Each stage function therefore opens
    ``with transaction.atomic():`` around its *writes* only.
    """
    if not (user and user.is_authenticated and has_permission(user, permission)):
        _audit(
            "certificate.forbidden",
            "certificate_run",
            None,
            user,
            attempted=permission.value,
            action=what,
        )
        raise CertificateForbidden(
            f"You do not have permission to {what}.",
            code=permission.value,
        )


def _record(run, action: str, to_stage: str, actor, note: str = "") -> None:
    """Append a stage event. The only writer of CertificateStageEvent."""
    from aviation.certificate_models import CertificateStageEvent

    CertificateStageEvent.objects.create(
        run=run,
        from_stage=run.stage,
        to_stage=to_stage,
        action=action,
        actor=actor,
        note=note[:255],
    )


def _advance(run, to_stage: str, action: str, actor, note: str = "") -> None:
    _record(run, action, to_stage, actor, note)
    run.stage = to_stage
    run.state = run.STATE_IN_PROGRESS
    run.save(update_fields=["stage", "state", "updated_at"])


def _at(run, stage: str, action: str) -> None:
    if run.stage != stage:
        _audit(
            "certificate.stage_rejected",
            "certificate_run",
            run.pk,
            None,
            action=action,
            at_stage=run.stage,
            expected=stage,
        )
        raise CertificateRefused(
            f"This run is at {run.get_stage_display()}, not {dict(run.STAGE_CHOICES)[stage]}.",
            code="wrong_stage",
        )
    if run.state == run.STATE_CANCELLED:
        raise CertificateRefused(
            "This run was cancelled.",
            code="run_cancelled",
        )


# --------------------------------------------------------------------------
# Stage 0 — request a run
# --------------------------------------------------------------------------


def request_run(
    *, enrollment, actor, template=None, pass_threshold: Decimal | str = Decimal("70")
) -> Any:
    """Open a run. The first attempt for an enrollment."""
    from aviation.certificate_models import CertificateRun

    _require(actor, Permission.CERTIFICATE_REQUEST, "request a certificate")

    course = enrollment.course_offering.course
    institution = enrollment.course_offering.course.institution
    previous = CertificateRun.objects.filter(enrollment=enrollment).order_by("-attempt").first()
    attempt = (previous.attempt + 1) if previous else 1

    with transaction.atomic():
        run = CertificateRun.objects.create(
            enrollment=enrollment,
            institution=institution,
            template=template,
            attempt=attempt,
            pass_threshold=Decimal(str(pass_threshold)),
            requested_by=actor,
            remediation_of=previous
            if (previous and previous.state == previous.STATE_BLOCKED)
            else None,
        )
        _record(run, "requested", run.stage, actor, f"attempt {attempt}")
        _audit(
            "certificate.run_requested",
            "certificate_run",
            run.pk,
            actor,
            enrollment=enrollment.pk,
            attempt=attempt,
            course=course.pk if course else None,
        )
    return run


# --------------------------------------------------------------------------
# Stage 1 — course completion (the delivering instructor)
# --------------------------------------------------------------------------


def mark_delivered(*, run, actor, note: str = "") -> Any:
    """The instructor who taught it says the course is complete."""
    from aviation.certificate_models import CertificateRun

    instructor = getattr(run.enrollment.course_offering, "instructor", None)
    is_the_instructor = instructor is not None and instructor.pk == actor.pk
    # The override is for course *administration*, not for instructors at large:
    # ``course.edit`` is held by every instructor in the tenant, so using it here
    # would let any instructor sign off somebody else's course. Staff is the set
    # that administers courses for the tenant (coordinator, course admin,
    # tenant admin) — and it is recorded as an override, not the normal path.
    may_override = bool(getattr(actor, "is_staff", False))
    #
    # The authority check comes *before* the stage check on purpose: somebody
    # who may not do this at all should not learn which stage the run is at.
    if not is_the_instructor and not may_override:
        _audit(
            "certificate.forbidden",
            "certificate_run",
            run.pk,
            actor,
            attempted="mark_delivered",
            reason="not the delivering instructor",
        )
        raise CertificateForbidden(
            "Only the instructor who delivered this course (or a course "
            "administrator) may mark it complete.",
            code="not_delivering_instructor",
        )
    _at(run, CertificateRun.STAGE_COMPLETION, "mark_delivered")

    with transaction.atomic():
        _advance(run, CertificateRun.STAGE_EXAMINER, "mark_delivered", actor, note)
        if not is_the_instructor:
            _record(run, "override", run.stage, actor, "marked complete on the instructor's behalf")
        _audit(
            "certificate.marked_delivered",
            "certificate_run",
            run.pk,
            actor,
            enrollment=run.enrollment_id,
        )
    return run


# --------------------------------------------------------------------------
# Stage 2 — examiner assessment
# --------------------------------------------------------------------------


def record_result(*, run, actor, outcome: str, score=None, notes: str = "") -> Any:
    """
    The examiner records a verdict. Examiners hold
    ``certificate.record_results`` and deliberately do **not** hold
    ``certificate.approve`` — this function is the whole of their authority.

    Returns the **run**, like every other stage. Returning the ``ExaminerResult``
    here made one call site's ``run.stage`` blow up, which is how the seeded demo
    discovered that this function did not match the rest of the engine's shape.
    """
    from aviation.certificate_models import CertificateRun, ExaminerResult

    _require(actor, Permission.CERTIFICATE_RECORD_RESULTS, "record an examiner result")
    # "There is already a result" is the truer reason than "wrong stage" once a
    # result has been recorded, and it holds whatever the stage says.
    if ExaminerResult.objects.filter(run=run).exists():
        raise CertificateRefused(
            "A result is already recorded for this run. Start a remediation "
            "attempt instead of rewriting the record.",
            code="result_already_recorded",
        )
    _at(run, CertificateRun.STAGE_EXAMINER, "record_result")

    if outcome not in dict(ExaminerResult.OUTCOME_CHOICES):
        raise CertificateRefused(
            f"'{outcome}' is not an outcome.",
            code="bad_outcome",
        )
    parsed = None
    if score is not None:
        try:
            parsed = Decimal(str(score))
        except (InvalidOperation, ValueError):
            raise CertificateRefused(
                f"'{score}' is not a score.",
                code="bad_score",
            )
        if parsed < 0 or parsed > 100:
            raise CertificateRefused(
                "A score is a percentage between 0 and 100.",
                code="bad_score",
            )
    if outcome == ExaminerResult.OUTCOME_FAIL and parsed is None:
        raise CertificateRefused(
            "A fail needs the score that was not reached.",
            code="bad_score",
        )

    with transaction.atomic():
        ExaminerResult.objects.create(
            run=run,
            examiner=actor,
            outcome=outcome,
            score=parsed,
            notes=notes,
        )
        run.final_score = parsed
        run.save(update_fields=["final_score", "updated_at"])
        _advance(run, CertificateRun.STAGE_VERIFICATION, "result_recorded", actor, outcome)
        _audit(
            "certificate.result_recorded",
            "certificate_run",
            run.pk,
            actor,
            outcome=outcome,
            score=str(parsed) if parsed is not None else None,
        )
    return run


# --------------------------------------------------------------------------
# Stage 3 — pass mark verification
# --------------------------------------------------------------------------


def verify_pass_mark(*, run, actor) -> Any:
    """
    Compare the recorded score with the threshold.

    This is where a fail stops. The run is blocked and the refusal carries the
    remediation that is actually available — a new attempt — rather than just
    saying no.

    The block is *committed before* the refusal is raised. Raising out of an
    ``atomic`` block rolls back everything it wrote, so a naive version leaves
    the run un-blocked and then refuses the very remediation it just promised
    ("Only a blocked run needs remediation"). Hence the refusal is returned
    from the transaction rather than raised inside it.

    Who may verify: ``certificate.request`` holders — the coordinator or an
    admin. Not the examiner, who recorded the result being checked, and not a
    student. It is the pair-of-eyes step between recording and approving.
    """
    from aviation.certificate_models import CertificateRun, ExaminerResult

    _require(actor, Permission.CERTIFICATE_REQUEST, "verify a pass mark")

    refusal = None
    with transaction.atomic():
        _at(run, CertificateRun.STAGE_VERIFICATION, "verify_pass_mark")

        result = _examiner_result(run)
        if result is None:
            raise CertificateRefused(
                "No examiner result to verify.",
                code="no_result",
            )

        reason = None
        if result.outcome != ExaminerResult.OUTCOME_PASS:
            reason = "The examiner recorded a fail, so the certificate is blocked."
        elif result.score is not None and result.score < run.pass_threshold:
            reason = f"Score {result.score} is below the pass mark of {run.pass_threshold}."
        if reason is None:
            _advance(run, CertificateRun.STAGE_APPROVAL, "verified", actor)
            _audit("certificate.pass_verified", "certificate_run", run.pk, actor)
        else:
            # A fail blocks exactly like a low score does — one code, one
            # state, one path out.
            run.state = run.STATE_BLOCKED
            run.blocked_reason = reason
            run.save(update_fields=["state", "blocked_reason", "updated_at"])
            _record(run, "blocked", run.stage, actor, reason)
            _audit(
                "certificate.blocked",
                "certificate_run",
                run.pk,
                actor,
                outcome=result.outcome,
                score=str(result.score) if result.score is not None else None,
                threshold=str(run.pass_threshold),
            )
            refusal = CertificateRefused(
                reason,
                code="below_threshold",
                remediation={
                    "action": "start_remediation",
                    "detail": "Re-sit the assessment and record a new result on a fresh attempt.",
                },
            )

    if refusal is not None:
        raise refusal
    return run


def start_remediation(*, run, actor) -> Any:
    """A blocked run's way forward: a new attempt, keeping the old one."""

    _require(actor, Permission.CERTIFICATE_REQUEST, "start a remediation")
    if run.state != run.STATE_BLOCKED:
        raise CertificateRefused(
            "Only a blocked run needs remediation.",
            code="not_blocked",
        )
    return request_run(
        enrollment=run.enrollment,
        actor=actor,
        template=run.template,
        pass_threshold=run.pass_threshold,
    )


# --------------------------------------------------------------------------
# Stage 4 — approval (admin only)
# --------------------------------------------------------------------------


def approve(*, run, actor, note: str = "") -> Any:
    """
    Admin approval. ``certificate.approve`` is held by admins and by nobody
    else — the RBAC table is explicit that examiners and instructors do not
    have it, and this function re-checks rather than trusting the table alone.
    """
    from aviation.certificate_models import CertificateRun

    if not has_permission(actor, Permission.CERTIFICATE_APPROVE):
        _audit(
            "certificate.forbidden",
            "certificate_run",
            run.pk,
            actor,
            attempted="certificate.approve",
            roles=sorted(
                getattr(actor, "roles", None) and [actor.role] or [getattr(actor, "role", None)]
            ),
        )
        raise CertificateForbidden(
            "Only an administrator may approve a certificate. Examiners "
            "record results; instructors cannot approve.",
            code="certificate.approve",
        )
    _at(run, CertificateRun.STAGE_APPROVAL, "approve")

    run.approved_by = actor
    run.approved_at = timezone.now()
    with transaction.atomic():
        run.save(update_fields=["approved_by", "approved_at", "updated_at"])
        _advance(run, CertificateRun.STAGE_GENERATION, "approved", actor, note)
        _audit("certificate.approved", "certificate_run", run.pk, actor)
    return run


# --------------------------------------------------------------------------
# Signing identities & signatures
# --------------------------------------------------------------------------


def _fernet():
    import base64 as _b64
    import hashlib

    from cryptography.fernet import Fernet

    key = _b64.urlsafe_b64encode(hashlib.sha256(settings.SECRET_KEY.encode()).digest())
    return Fernet(key)


def get_signing_identity(institution, label: str = "default"):
    """Return the institution's signing identity, minting one on first use."""
    from aviation.certificate_models import CertificateSigningIdentity

    existing = CertificateSigningIdentity.objects.filter(
        institution=institution,
        label=label,
    ).first()
    if existing is not None:
        return existing

    import datetime as _dt

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, f"{institution.name} Certificate Authority"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, institution.name),
        ]
    )
    now = timezone.now()
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - _dt.timedelta(minutes=5))
        .not_valid_after(now + _dt.timedelta(days=3650))
        .sign(key, hashes.SHA256())
    )
    return CertificateSigningIdentity.objects.create(
        institution=institution,
        label=label,
        private_key=_fernet()
        .encrypt(
            key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.PKCS8,
                encryption_algorithm=serialization.NoEncryption(),
            )
        )
        .decode(),
        certificate=cert.public_bytes(serialization.Encoding.PEM).decode(),
        common_name=subject.rfc4514_string(),
    )


def _sign_pdf(pdf_bytes: bytes, institution) -> tuple[str, str]:
    """Detached RSA signature over the PDF, plus the signing identity's CN."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    identity = get_signing_identity(institution)
    key = load_pem_private_key(_fernet().decrypt(identity.private_key.encode()), password=None)
    signature = key.sign(pdf_bytes, padding.PKCS1v15(), hashes.SHA256())
    return base64.b64encode(signature).decode(), identity.common_name


# --- e-signature bridge (master plan §3.3: adapter pattern) ---------------


class ESignAdapter:
    """Bridge to an external e-signature provider."""

    name = "base"
    provider = "none"

    def available(self) -> bool:
        return False

    def send_for_signature(self, *, certificate, pdf_bytes, recipient) -> dict:
        raise NotImplementedError


class NullESignAdapter(ESignAdapter):
    """No bridge configured. Reports honestly instead of pretending."""

    name = "null"
    provider = "none"

    def available(self) -> bool:
        return False

    def send_for_signature(self, *, certificate, pdf_bytes, recipient) -> dict:
        return {
            "provider": "none",
            "status": "not_configured",
            "detail": "No e-signature bridge is configured for this tenant.",
            "envelope_id": None,
        }


class HttpESignAdapter(ESignAdapter):
    """Posts the PDF to a configured bridge endpoint."""

    name = "http"
    provider = "esign"

    def available(self) -> bool:
        return bool(getattr(settings, "ESIGN_BRIDGE_URL", ""))

    def send_for_signature(self, *, certificate, pdf_bytes, recipient) -> dict:
        import json
        import urllib.request

        url = settings.ESIGN_BRIDGE_URL
        payload = json.dumps(
            {
                "certificate_number": certificate.certificate_number,
                "recipient": getattr(recipient, "email", str(recipient)),
                "document_base64": base64.b64encode(pdf_bytes).decode(),
            }
        ).encode()
        request = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        token = getattr(settings, "ESIGN_BRIDGE_TOKEN", "")
        if token:
            request.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                body = json.loads(response.read().decode() or "{}")
            return {
                "provider": self.provider,
                "status": "sent",
                "envelope_id": body.get("envelope_id"),
                "detail": body.get("detail", ""),
            }
        except Exception as exc:  # network/provider problems are not fatal
            return {
                "provider": self.provider,
                "status": "failed",
                "envelope_id": None,
                "detail": str(exc)[:200],
            }


def get_esign_adapter() -> ESignAdapter:
    """The adapter for this tenant. Adding a provider never changes callers."""
    configured = getattr(settings, "ESIGN_BRIDGE_URL", "")
    if configured:
        return HttpESignAdapter()
    return NullESignAdapter()


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------


def _certificate_number(run) -> str:
    """``AVI-<year>-<run pk>``; a preview has no pk, so it reads PREVIEW."""
    year = timezone.now().year
    pk = getattr(run, "pk", None)
    return f"AVI-{year}-{pk:06d}" if pk else f"AVI-{year}-PREVIEW"


def render_fields(run) -> dict:
    """Every ``{{placeholder}}`` a template may use."""
    result = _examiner_result(run)
    issued = timezone.localtime(timezone.now()).strftime("%d %B %Y")
    student = run.enrollment.student
    course = run.enrollment.course_offering.course
    return {
        "student_name": _name(student),
        "student_email": getattr(student, "email", ""),
        "course_name": getattr(course, "title", "") or getattr(course, "code", ""),
        "course_code": getattr(course, "code", ""),
        "institution": getattr(run.institution, "name", ""),
        "qualification": getattr(course, "title", "Certificate"),
        "score": (str(result.score) if result and result.score is not None else "—"),
        "examiner": _name(result.examiner) if result else "—",
        "certificate_number": _certificate_number(run),
        "issued_date": issued,
        "attempt": str(run.attempt),
    }


def _render_body(template_body: str, fields: dict) -> str:
    out = template_body
    for key, value in fields.items():
        out = out.replace("{{" + key + "}}", str(value))
    return out


def _hex_to_colour(value: str):
    from reportlab.lib.colors import HexColor

    try:
        return HexColor(value if value.startswith("#") else "#" + value)
    except Exception:
        return HexColor("#1e3a8a")


def qr_drawing(payload: str, side: float = 68.0):
    """
    The QR that a certificate carries, as a reportlab ``Drawing``.

    Split out so it can be checked directly. reportlab 5 changed this API —
    ``QrCodeWidget.draw()`` *returns* a Group of rectangles instead of mutating
    the widget, and the widget is sized through ``barWidth``/``barHeight`` rather
    than a transform. Writing it the old way produced a certificate with no QR
    on it and no error at all, which is the worst possible failure for the one
    thing a printed certificate is for.
    """
    from reportlab.graphics.barcode import qr as rl_qr
    from reportlab.graphics.shapes import Drawing

    widget = rl_qr.QrCodeWidget(payload, barWidth=side, barHeight=side, x=0, y=0)
    drawing = Drawing(side, side)
    drawing.add(widget.draw())
    return drawing


def render_pdf(*, run, template, qr_payload: str) -> bytes:
    """The released certificate as PDF (reportlab, as the rest of the project)."""
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.pdfgen import canvas as rl_canvas

    fields = render_fields(run)
    body = _render_body(template.body_template, fields)
    buffer = io.BytesIO()
    page = landscape(A4)
    pdf = rl_canvas.Canvas(buffer, pagesize=page)
    width, height = page

    pdf.setFillColor(_hex_to_colour(template.background_color or "#ffffff"))
    pdf.rect(0, 0, width, height, stroke=0, fill=1)

    pdf.setStrokeColor(_hex_to_colour(template.primary_color or "#1e3a8a"))
    pdf.setLineWidth(3)
    pdf.rect(24, 24, width - 48, height - 48, stroke=1, fill=0)

    pdf.setFillColor(_hex_to_colour(template.primary_color or "#1e3a8a"))
    pdf.setFont("Helvetica-Bold", 26)
    pdf.drawCentredString(width / 2, height - 110, getattr(run.institution, "name", "Certificate"))
    pdf.setFont("Helvetica", 12)
    pdf.drawCentredString(
        width / 2, height - 136, getattr(run.enrollment.course_offering.course, "title", "")
    )

    pdf.setFillColorRGB(0.1, 0.1, 0.1)
    pdf.setFont("Helvetica", 13)
    text_object = pdf.beginText(width / 2 - 260, height - 210)
    for line in body.splitlines():
        if not line.strip():
            text_object.textLine("")
            continue
        # A bare name line is the thing being certified; give it presence.
        if line.strip() in fields.values():
            pdf.setFont("Helvetica-Bold", 26)
            text_object.setFont("Helvetica-Bold", 26)
        else:
            text_object.setFont("Helvetica", 13)
        text_object.textLine(line.strip())
    pdf.drawText(text_object)

    pdf.setFont("Helvetica", 10)
    pdf.setFillColorRGB(0.35, 0.35, 0.35)
    pdf.drawString(48, 70, fields["certificate_number"])

    # QR — the public verification path, printed rather than described.
    side = 68.0
    pdf.setFillColorRGB(0, 0, 0)
    qr_drawing(qr_payload, side).drawOn(pdf, width - side - 40, 40)
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def render_docx(*, run, template) -> bytes:
    """The same certificate as Word, so the recipient can edit their copy."""
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt, RGBColor

    fields = render_fields(run)
    body = _render_body(template.body_template, fields)
    document = docx.Document()

    heading = document.add_paragraph()
    heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run_obj = heading.add_run(getattr(run.institution, "name", "Certificate"))
    run_obj.bold = True
    run_obj.font.size = Pt(24)
    with contextlib.suppress(Exception):
        run_obj.font.color.rgb = RGBColor.from_string(
            (template.primary_color or "#1e3a8a").lstrip("#")
        )

    subtitle = document.add_paragraph()
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    subtitle.add_run(getattr(run.enrollment.course_offering.course, "title", "")).italic = True

    for line in body.splitlines():
        paragraph = document.add_paragraph()
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        if not line.strip():
            continue
        text_run = paragraph.add_run(line.strip())
        if line.strip() in fields.values():
            text_run.bold = True
            text_run.font.size = Pt(20)

    footer = document.add_paragraph()
    footer.alignment = WD_ALIGN_PARAGRAPH.LEFT
    footer.add_run(fields["certificate_number"]).font.size = Pt(9)

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


# --------------------------------------------------------------------------
# Stage 5 — generation
# --------------------------------------------------------------------------


def generate(*, run, actor, use_esign_bridge: bool = False) -> Any:
    """
    Render, sign, and store the artefact. Only after approval.
    """
    from aviation.certificate_models import Certificate, CertificateRun

    _require(actor, Permission.CERTIFICATE_APPROVE, "generate a certificate")
    _at(run, CertificateRun.STAGE_GENERATION, "generate")

    if hasattr(run, "certificate"):
        raise CertificateRefused(
            "A certificate has already been issued for this run.",
            code="already_generated",
        )

    template = run.template or CertificateTemplateLookup.default_for(
        run.enrollment,
    )
    if template is None:
        # A run can be opened without naming a template, so "no template"
        # must be a clear refusal with something to do about it, not an
        # AttributeError 500 two stages later.
        raise CertificateRefused(
            "No certificate template matches this course. Create an active "
            "template for the institution before generating.",
            code="no_template",
            remediation={
                "action": "create_template",
                "detail": "Admin → Course Settings → Certificates.",
            },
        )
    number = _certificate_number(run)
    verification_code = secrets.token_urlsafe(16)

    with transaction.atomic():
        # A placeholder so the QR can be encoded into the document itself: the
        # code has to exist before the PDF is drawn, and the PDF must carry the
        # code that verifies it.
        stub = Certificate(
            run=run,
            certificate_number=number,
            verification_code=verification_code,
        )
        stub.save()

        qr_payload = verification_url(verification_code)
        pdf_bytes = render_pdf(run=run, template=template, qr_payload=qr_payload)
        docx_bytes = render_docx(run=run, template=template)

        signature, identity = _sign_pdf(pdf_bytes, run.institution)
        method = Certificate.SIGNATURE_INTERNAL_PKI
        signing_identity = identity

        if use_esign_bridge:
            adapter = get_esign_adapter()
            outcome = adapter.send_for_signature(
                certificate=stub,
                pdf_bytes=pdf_bytes,
                recipient=run.enrollment.student,
            )
            if outcome.get("status") == "sent":
                method = Certificate.SIGNATURE_ESIGN_BRIDGE

        stub.pdf = pdf_bytes
        stub.docx = docx_bytes
        stub.signature_method = method
        stub.signature = signature
        stub.signing_identity = signing_identity
        stub.signed_at = timezone.now()
        stub.save()

        run.template = template
        _advance(run, CertificateRun.STAGE_RELEASE, "generated", actor)
        _audit(
            "certificate.generated",
            "certificate",
            stub.pk,
            actor,
            certificate_number=number,
            run=run.pk,
            signature_method=method,
            size=len(pdf_bytes),
        )

    _emit_outbound(
        "certificate.issued",
        {
            "certificate_number": number,
            "student_email": run.enrollment.student.email,
            "course_code": run.enrollment.course_offering.course.code,
            "verification_code": verification_code,
        },
        event_id=f"certificate-issued-{stub.pk}",
    )
    return stub


# --------------------------------------------------------------------------
# Stage 6 — release
# --------------------------------------------------------------------------

logger = logging.getLogger(__name__)


def _notify_holder(run, template_key: str, **variables) -> None:
    """Tell the holder what happened to their certificate (Sprint 27).

    The notification runs AFTER the state change and swallows its own
    failures: the release/revocation is already audited and committed,
    and rolling it back because an in-app note could not be written
    would trade a real state change for a cosmetic one.
    """
    try:
        from core_platform.notifications import (
            NotificationChannel,
            NotificationPriority,
            NotificationService,
        )

        NotificationService().send(
            template_key=template_key,
            recipient=run.enrollment.student,
            channels=[NotificationChannel.IN_APP],
            variables=variables,
            priority=NotificationPriority.HIGH,
        )
    except Exception:
        logger.warning("certificate notification '%s' failed", template_key)


def _emit_outbound(event_key: str, payload: dict, *, event_id: str | None = None) -> None:
    """Fire the §4.7 outbound event for a certificate state change.

    Best-effort by design: a webhook fault must never roll back a
    release/revocation that is already committed and audited. Failures
    are logged, and the dispatch engine's own retry covers the
    at-least-once guarantee.
    """
    try:
        from connectors.dispatch import emit

        emit(event_key, payload, event_id=event_id)
    except Exception:  # noqa: BLE001 — outbound side effects never crash the write
        logger.warning("outbound event '%s' emit failed", event_key)


def release(*, run, actor) -> Any:
    """Put it on the student's dashboard. After this it is visible to them."""
    from aviation.certificate_models import CertificateRun

    _require(actor, Permission.CERTIFICATE_APPROVE, "release a certificate")
    _at(run, CertificateRun.STAGE_RELEASE, "release")

    with transaction.atomic():
        _advance(run, CertificateRun.STAGE_RELEASE, "released", actor)
        run.state = run.STATE_COMPLETED
        run.completed_at = timezone.now()
        run.save(update_fields=["state", "completed_at", "updated_at"])
        _audit("certificate.released", "certificate_run", run.pk, actor)

    certificate = getattr(run, "certificate", None)
    if certificate is not None:
        _notify_holder(
            run,
            "certificate_issued",
            certificate_number=certificate.certificate_number,
            course=getattr(run.enrollment.course_offering.course, "title", ""),
            verify_url=verification_url(certificate.verification_code),
        )
        _emit_outbound(
            "certificate.released",
            {
                "certificate_id": certificate.pk,
                "certificate_number": certificate.certificate_number,
                "holder": certificate.run.enrollment.student.email,
                "course": getattr(run.enrollment.course_offering.course, "title", ""),
                "released_at": timezone.now().isoformat(),
            },
            event_id=f"certificate-released-{certificate.pk}",
        )
    return run


def revoke(*, certificate, actor, reason: str) -> Any:
    """Withdraw a released certificate. Also a mutation worth auditing twice."""
    _require(actor, Permission.CERTIFICATE_APPROVE, "revoke a certificate")
    if certificate.is_revoked:
        raise CertificateRefused(
            "This certificate is already revoked.",
            code="already_revoked",
        )
    with transaction.atomic():
        certificate.revoked_at = timezone.now()
        certificate.revocation_reason = reason[:255]
        certificate.revoked_by = actor
        certificate.save(
            update_fields=[
                "revoked_at",
                "revocation_reason",
                "revoked_by",
            ]
        )
        _audit("certificate.revoked", "certificate", certificate.pk, actor, reason=reason[:200])

    _notify_holder(
        certificate.run,
        "certificate_revoked",
        certificate_number=certificate.certificate_number,
        reason=certificate.revocation_reason,
    )
    _emit_outbound(
        "certificate.revoked",
        {
            "certificate_id": certificate.pk,
            "certificate_number": certificate.certificate_number,
            "revocation_reason": certificate.revocation_reason or "",
        },
        event_id=f"certificate-revoked-{certificate.pk}",
    )
    return certificate


# --------------------------------------------------------------------------
# Reads
# --------------------------------------------------------------------------


def _public_origin() -> str:
    """
    The origin a stranger with no session can reach.

    Prefer an explicitly configured ``CERTIFICATE_VERIFY_BASE_URL``; fall
    back to the deployment's single ``SITE_URL``.
    """
    configured = getattr(settings, "CERTIFICATE_VERIFY_BASE_URL", "")
    if configured:
        return str(configured).rstrip("/")

    return str(getattr(settings, "SITE_URL", "")).rstrip("/")


def verification_url(code: str) -> str:
    """
    Where a printed certificate's QR points.

    Must be **absolute**: a phone camera reading the code has no session, no
    tenant subdomain and no relative-path context, so a bare
    ``/certificates/verify/<code>`` encodes a URL that cannot be opened by the
    only person who needs it. The path is the real one — ``/api/...`` — because
    a public verify route registered anywhere else is swallowed by the SPA
    catch-all and returns the app's index.html.
    """
    return f"{_public_origin()}/api/certificates/verify/{code}"


def visible_certificate(run):
    """
    The student's view of a run.

    Before release this is a *promise*, not a certificate: the student sees
    "Pending approval" and the stage, and never the number, the artefacts or a
    download link. Returning ``None`` here is what makes "appears only after
    approval" a single rule rather than a condition repeated per serializer.
    """
    if run.stage != run.STAGE_RELEASE or run.state != run.STATE_COMPLETED:
        return None
    return getattr(run, "certificate", None)


def run_view(run, *, for_student: bool = False) -> dict:
    """What a page needs to draw one run."""
    result = _examiner_result(run)
    certificate = visible_certificate(run)
    data = {
        "id": run.pk,
        "enrollment": run.enrollment_id,
        "student": _name(run.enrollment.student),
        "student_email": getattr(run.enrollment.student, "email", ""),
        "course": getattr(run.enrollment.course_offering.course, "title", ""),
        "stage": run.stage,
        "stage_display": run.get_stage_display(),
        "stage_index": run.stage_index,
        "state": run.state,
        "attempt": run.attempt,
        "pass_threshold": str(run.pass_threshold),
        "final_score": str(run.final_score) if run.final_score is not None else None,
        "blocked_reason": run.blocked_reason,
        "remediation_of": run.remediation_of_id,
        "outcome": result.outcome if result else None,
        "examiner": _name(result.examiner) if result else None,
        "created_at": run.created_at.isoformat(),
        "approved_at": run.approved_at.isoformat() if run.approved_at else None,
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
    }
    if for_student and certificate is None:
        # What a student is entitled to before release.
        data["status_label"] = (
            "Pending approval"
            if run.state != run.STATE_BLOCKED
            else "Blocked — remediation required"
        )
        return data
    if certificate is not None:
        data["status_label"] = "Revoked" if certificate.is_revoked else "Issued"
        data["certificate"] = {
            "id": certificate.pk,
            "certificate_number": certificate.certificate_number,
            "verification_code": certificate.verification_code,
            "verification_url": verification_url(certificate.verification_code),
            "signature_method": certificate.get_signature_method_display(),
            "signing_identity": certificate.signing_identity,
            "signed_at": certificate.signed_at.isoformat() if certificate.signed_at else None,
            "issued_at": certificate.issued_at.isoformat(),
            "is_revoked": certificate.is_revoked,
            "revocation_reason": certificate.revocation_reason,
            "has_pdf": bool(certificate.pdf),
            "has_docx": bool(certificate.docx),
        }
    return data


def desk(*, instructor=None, student=None, institution=None) -> dict:
    """
    The certificate desk: runs grouped by what needs attention next.

    Exceptions first, like every other board in this project — a coordinator
    opening this page is looking for the run that is stuck, not the list.
    """
    from aviation.certificate_models import CertificateRun

    qs = CertificateRun.objects.select_related(
        "enrollment__student",
        "enrollment__course_offering__course",
        "institution",
    ).prefetch_related("results__examiner")
    if student is not None:
        qs = qs.filter(enrollment__student=student)
    if instructor is not None:
        qs = qs.filter(enrollment__course_offering__instructor=instructor)
    if institution is not None:
        qs = qs.filter(institution=institution)

    runs = list(qs.order_by("-created_at")[:200])
    buckets = {
        "awaiting_examiner": [],
        "awaiting_approval": [],
        "awaiting_release": [],
        "issued": [],
        "blocked": [],
        "in_progress": [],
    }
    for run in runs:
        if run.state == run.STATE_BLOCKED:
            buckets["blocked"].append(run)
        elif run.state == run.STATE_COMPLETED:
            buckets["issued"].append(run)
        elif run.stage == run.STAGE_EXAMINER:
            buckets["awaiting_examiner"].append(run)
        elif run.stage in (run.STAGE_APPROVAL, run.STAGE_GENERATION):
            buckets["awaiting_approval"].append(run)
        elif run.stage == run.STAGE_RELEASE:
            buckets["awaiting_release"].append(run)
        else:
            buckets["in_progress"].append(run)

    return {
        "buckets": {key: [run_view(r) for r in value] for key, value in buckets.items()},
        "counts": {key: len(value) for key, value in buckets.items()},
        "total": len(runs),
    }


class CertificateTemplateLookup:
    """Picks the template for a run: explicit, then course, then default."""

    @staticmethod
    def default_for(enrollment):
        from aviation.certificate_models import CertificateTemplate

        course = enrollment.course_offering.course
        return (
            CertificateTemplate.objects.filter(
                institution=course.institution,
                course=course,
                scope=CertificateTemplate.SCOPE_COURSE,
                is_active=True,
            ).first()
            or CertificateTemplate.objects.filter(
                institution=course.institution,
                scope=CertificateTemplate.SCOPE_TENANT,
                is_active=True,
                is_default=True,
            ).first()
        )


def verify(code: str) -> dict:
    """
    The public verification answer. Deliberately thin: a stranger learns
    whether the certificate is genuine and who it was issued to, and nothing
    else — no scores, no internal ids, no template.
    """
    from aviation.certificate_models import Certificate

    certificate = (
        Certificate.objects.select_related(
            "run__enrollment__student",
            "run__enrollment__course_offering__course",
            "run__institution",
        )
        .filter(verification_code=code)
        .first()
    )
    if certificate is None:
        return {"found": False, "valid": False, "detail": "No certificate matches that code."}
    from aviation.services.certificate_anchor import anchor_status

    return {
        "found": True,
        "valid": not certificate.is_revoked,
        "certificate_number": certificate.certificate_number,
        "holder": _name(certificate.run.enrollment.student),
        "course": getattr(
            certificate.run.enrollment.course_offering.course,
            "title",
            "",
        ),
        "institution": getattr(certificate.run.institution, "name", ""),
        "issued_at": certificate.issued_at.isoformat(),
        "signature_method": certificate.get_signature_method_display(),
        "signing_identity": certificate.signing_identity,
        "revoked": certificate.is_revoked,
        "revocation_reason": certificate.revocation_reason,
        "anchor": anchor_status(certificate),
        "detail": (
            "This certificate has been revoked."
            if certificate.is_revoked
            else "This certificate is valid."
        ),
    }
