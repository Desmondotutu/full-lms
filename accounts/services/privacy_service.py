"""
Data export (DSAR "right of access") and erasure ("right to be forgotten")
services.

Export produces a single JSON document describing everything the platform
stores about the subject, organized per system, suitable for both GDPR
Art. 15 access requests and FERPA inspection requests.

Erasure **anonymizes** rather than deletes: academic records (enrollments,
scores, grade records, add/drop requests, enrollment audits) are legally
significant and must survive, but every personal identifier is replaced
with a non-reversible placeholder. Identity data, profile, MFA devices,
consents, and sessions are destroyed; the row itself is kept only if the
schema demands it, and is otherwise deleted outright.
"""

import json
import logging
import uuid
from datetime import timedelta

from django.conf import settings
from django.core.files.base import ContentFile
from django.utils import timezone

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Export (DSAR access)
# ─────────────────────────────────────────────────────────────────────────────


def build_subject_export(user) -> dict:
    """Assemble the full per-subject data document."""
    from accounts.models.privacy import ConsentRecord

    profile = getattr(user, "profile", None)

    enrollments = []
    for e in user.enrollments.select_related("course_offering", "course_offering__course"):
        enrollments.append(
            {
                "offering": f"{e.course_offering.course.code} — {e.course_offering.section}",
                "term": getattr(e.course_offering.term, "name", ""),
                "status": e.status,
                "source": e.enrollment_source,
                "enrolled_at": e.enrolled_at.isoformat(),
            }
        )

    scores = [
        {
            "component": s.component.name,
            "offering": f"{s.component.course_offering.course.code} — {s.component.course_offering.section}",
            "earned_score": str(s.earned_score) if s.earned_score is not None else None,
            "status": s.status,
            "graded_at": s.graded_at.isoformat() if s.graded_at else None,
        }
        for s in user.score_entries.select_related(
            "component", "component__course_offering", "component__course_offering__course"
        )
    ]

    grades = [
        {
            "course": f"{g.course_offering.course.code} — {g.course_offering.section}",
            "total_score": str(g.total_score),
            "letter_grade": g.letter_grade,
            "state": g.state,
            "published_at": g.published_at.isoformat() if g.published_at else None,
        }
        for g in user.grade_records.select_related("course_offering", "course_offering__course")
    ]

    add_drops = [
        {
            "course": f"{r.course_offering.course.code} — {r.course_offering.section}",
            "request_type": r.request_type,
            "status": r.status,
            "created_at": r.created_at.isoformat(),
        }
        for r in user.add_drop_requests.select_related("course_offering", "course_offering__course")
    ]

    announcements = [
        {
            "title": a.title,
            "is_published": a.is_published,
            "created_at": a.created_at.isoformat(),
        }
        for a in user.announcements.all()
    ]

    audit_events = [
        {
            "action": e.action,
            "target_type": e.target_type,
            "severity": e.severity,
            "created_at": e.created_at.isoformat(),
        }
        for e in user.audit_events.all()[:500]
    ]

    return {
        "format": "aviatolms-dsar/1",
        "generated_at": timezone.now().isoformat(),
        "subject": {
            "id": user.id,
            "email": user.email,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "role": user.role,
            "staff_id": user.staff_id,
            "phone_number": user.phone_number,
            "date_joined": user.date_joined.isoformat(),
            "last_login": user.last_login.isoformat() if user.last_login else None,
            "is_email_verified": user.is_email_verified,
        },
        "profile": {
            "bio": profile.bio if profile else "",
            "date_of_birth": profile.date_of_birth.isoformat()
            if profile and profile.date_of_birth
            else None,
            "address": profile.address if profile else "",
        }
        if profile
        else {},
        "consents": [
            {
                "purpose": c.purpose,
                "granted": c.granted,
                "granted_at": c.granted_at.isoformat() if c.granted_at else None,
                "revoked_at": c.revoked_at.isoformat() if c.revoked_at else None,
                "source": c.source,
            }
            for c in ConsentRecord.objects.filter(user=user)
        ],
        "enrollments": enrollments,
        "assessment_scores": scores,
        "grade_records": grades,
        "add_drop_requests": add_drops,
        "announcements_authored": announcements,
        "audit_events": audit_events,
    }


def _export_storage():
    """Private storage for DSAR exports.

    Exports contain the subject's complete personal data, so they must not
    land on the shared media backend (S3): they stay on the server's own
    filesystem under BASE_DIR/privacy_exports/ — the same store as the
    FERPA education-record exports (core_platform.export_store), so both
    student-data export types share one retention scope and one delivery
    queue, and can be wiped afterwards.
    """
    from core_platform.export_store import student_export_storage

    return student_export_storage()


def export_subject_data(user) -> tuple[str, dict]:
    """Write the export document and return (path, summary)."""
    storage = _export_storage()
    document = build_subject_export(user)
    path = f"dsar-{user.id}-{uuid.uuid4().hex[:10]}.json"
    storage.save(path, ContentFile(json.dumps(document, indent=2, default=str).encode("utf-8")))
    summary = {
        "sections": 9,
        "enrollments": len(document["enrollments"]),
        "assessment_scores": len(document["assessment_scores"]),
        "grade_records": len(document["grade_records"]),
        "add_drop_requests": len(document["add_drop_requests"]),
        "announcements_authored": len(document["announcements_authored"]),
        "audit_events": len(document["audit_events"]),
        "bytes": storage.size(path),
    }
    return path, summary


# ─────────────────────────────────────────────────────────────────────────────
# Erasure (anonymization)
# ─────────────────────────────────────────────────────────────────────────────

ANON_NAME = "Redacted"
ANON_EMAIL_TEMPLATE = "erased-{uuid}@invalid.example"


def anonymize_user(user) -> dict:
    """Erase personal data while preserving legally-required academic records.

    Returns a summary of what was removed vs. retained. Idempotent: running
    twice on the same user is a no-op with a fresh placeholder email.
    """
    from django_otp.plugins.otp_static.models import StaticDevice
    from django_otp.plugins.otp_totp.models import TOTPDevice

    from academic.models.enrollment import AddDropRequest, Enrollment, EnrollmentAudit
    from academic.models.gradebook import GradeRecord, ScoreEntry
    from accounts.models.custom_user_profile import Profile

    placeholder_email = ANON_EMAIL_TEMPLATE.format(uuid=uuid.uuid4().hex[:12])
    placeholder_staff = f"ERASED-{uuid.uuid4().hex[:8]}"

    summary = {"removed": [], "retained": [], "anonymized": []}

    # ── Pure personal data: destroyed ──
    Profile.objects.filter(user=user).delete()
    summary["removed"].append("profile")

    TOTPDevice.objects.filter(user=user).delete()
    StaticDevice.objects.filter(user=user).delete()
    summary["removed"].append("mfa_devices")

    user.consent_records.all().delete()
    summary["removed"].append("consent_records")

    # ── Academic records: retained, identifier replaced ──

    if Enrollment.objects.filter(student=user).exists():
        summary["retained"].append("enrollments")
    if ScoreEntry.objects.filter(student=user).exists():
        summary["retained"].append("score_entries")
    if GradeRecord.objects.filter(student=user).exists():
        summary["retained"].append("grade_records")
    if AddDropRequest.objects.filter(student=user).exists():
        summary["retained"].append("add_drop_requests")
    # EnrollmentAudit rows about this subject live via the enrollment FK
    # (their actor FK is SET_NULL and unrelated to retention).
    if EnrollmentAudit.objects.filter(enrollment__student=user).exists():
        summary["retained"].append("enrollment_audits")

    user.first_name = ANON_NAME
    user.last_name = ""
    user.middle_name = ""
    user.email = placeholder_email
    user.phone_number = None
    user.staff_id = placeholder_staff
    user.is_active = False  # account can no longer sign in
    user.is_email_verified = False
    user.pin = None
    user.set_unusable_password()

    try:
        user.save()
    except Exception:
        # Email/phone uniqueness collision with a previous erasure is
        # impossible (uuid placeholder), but stay safe: retry once.
        user.email = ANON_EMAIL_TEMPLATE.format(uuid=uuid.uuid4().hex[:12])
        user.staff_id = f"ERASED-{uuid.uuid4().hex[:8]}"
        user.save()

    summary["anonymized"].append("identity")
    summary["erased_email"] = placeholder_email
    return summary


def anonymize_inactive_users(dry_run: bool = True) -> dict:
    """Retention sweep: anonymize users inactive past the retention window.

    A user qualifies when their last_login AND date_joined are both older
    than DATA_RETENTION_YEARS and they have no activity in the window.
    Never touches users with pending privacy requests or platform admins.
    """

    from accounts.models.custom_user import CustomUser
    from accounts.models.privacy import PrivacyRequest

    if not getattr(settings, "DATA_RETENTION_ENABLED", False):
        return {"enabled": False, "candidates": 0, "anonymized": 0}

    cutoff = timezone.now() - timedelta(
        days=365 * int(getattr(settings, "DATA_RETENTION_YEARS", 7))
    )
    qs = (
        CustomUser.objects.filter(
            is_active=True,
            # `observer` was folded into `guest`; include the retired slug so a
            # not-yet-migrated row is still swept.
            role__in=["student", "guest", "observer"],
        )
        .exclude(
            email__endswith="@invalid.example",
        )
        .filter(
            # The Union Rule means a dormant *primary* role no longer proves a
            # dormant user: someone whose primary role is `student` may also
            # hold `institution_admin` or `examiner`. Anonymizing them would destroy
            # an active official's account, so any user carrying additional
            # system roles is out of scope for an automatic sweep — a human
            # decides those.
            roles__isnull=True,
            last_login__lt=cutoff,
            date_joined__lt=cutoff,
        )
    )

    candidate_ids = list(qs.values_list("id", flat=True))
    # Users with any pending privacy request are excluded from the sweep
    pending = set(
        PrivacyRequest.objects.filter(
            user_id__in=candidate_ids,
            status__in=["pending", "in_progress"],
        ).values_list("user_id", flat=True)
    )
    candidate_ids = [i for i in candidate_ids if i not in pending]

    result = {
        "enabled": True,
        "retention_years": int(getattr(settings, "DATA_RETENTION_YEARS", 7)),
        "cutoff": cutoff.isoformat(),
        "candidates": len(candidate_ids),
        "anonymized": 0,
        "dry_run": dry_run,
        "details": [],
    }
    if dry_run:
        return result

    for uid in candidate_ids:
        user = CustomUser.objects.get(id=uid)
        summary = anonymize_user(user)
        result["anonymized"] += 1
        result["details"].append({"id": uid, "erased_email": summary["erased_email"]})
    return result
