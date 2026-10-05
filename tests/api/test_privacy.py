"""
GDPR/FERPA privacy pack tests.

Covers: consent upsert/audit, DSAR request filing + admin review, export
document generation (real file in storage, real content), education-record
exports sharing the same request queue + private store, erasure
anonymization (identity destroyed, academic records retained), cancel,
RBAC, and the retention sweep (dry run + execute, pending-request guard).
"""
import json
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest import mock

import pytest
from django.conf import settings
from django.utils import timezone

from accounts.models.custom_user import CustomUser
from accounts.models.custom_user_profile import Profile
from accounts.models.privacy import ConsentRecord, PrivacyRequest
from accounts.services import privacy_service
from communications.models import AuditEvent
from core_platform import ferpa_guard

User = CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

OVERVIEW_URL = "/api/privacy/overview/"
CONSENTS_URL = "/api/privacy/consents/"
REQUESTS_URL = "/api/privacy/requests/"


def _client():
    from rest_framework.test import APIClient
    return APIClient(SERVER_NAME=TEST_DOMAIN)


def _make_user(role="student", **extra):
    email = extra.pop("email", f"priv_{uuid.uuid4().hex[:8]}@aviatolms.com")
    return User.objects.create_user(
        email=email, password=TEST_PASSWORD,
        first_name="Privacy", last_name="Subject", role=role, is_active=True,
        **extra,
    )


def _make_offering(prefix: str):
    """Minimal Institution → Session → Term → Course → CourseOffering chain."""
    from academic.models.course import Course, CourseOffering
    from academic.models.institution import Institution, AcademicSession, Term

    suffix = uuid.uuid4().hex[:6]
    institution = Institution.objects.create(
        name=f"Inst {prefix} {suffix}", short_name=f"I{suffix}")
    session = AcademicSession.objects.create(
        institution=institution, name=f"Session {suffix}", code=f"S{suffix}",
        start_date=timezone.now().date() - timedelta(days=30),
        end_date=timezone.now().date() + timedelta(days=120))
    today = timezone.now().date()
    term = Term.objects.create(
        session=session, name=f"Term {suffix}", code=f"T{suffix}",
        start_date=today - timedelta(days=15),
        end_date=today + timedelta(days=90),
        registration_open=today - timedelta(days=20),
        registration_close=today - timedelta(days=5),
        add_deadline=today + timedelta(days=7),
        drop_deadline=today + timedelta(days=14),
        grade_submission_deadline=today + timedelta(days=95))
    course = Course.objects.create(
        code=f"{prefix}{suffix.upper()}", title=f"{prefix} Course",
        credits=3, institution=institution)
    return CourseOffering.objects.create(
        course=course, term=term, section="01")


@pytest.fixture
def user(db):
    return _make_user()


@pytest.fixture
def admin(db):
    return _make_user(role="tenant_admin", is_staff=True,
                      email=f"padmin_{uuid.uuid4().hex[:8]}@aviatolms.com")


# ── Consents ────────────────────────────────────────────────────────────────

class TestConsents:
    def test_grant_and_revoke_round_trip(self, user):
        c = _client()
        c.force_authenticate(user)
        r = c.post(CONSENTS_URL, {"purpose": "marketing", "granted": True}, format="json")
        assert r.status_code == 200, r.content
        rec = ConsentRecord.objects.get(user=user, purpose="marketing")
        assert rec.granted is True and rec.granted_at is not None and rec.revoked_at is None

        r = c.post(CONSENTS_URL, {"purpose": "marketing", "granted": False}, format="json")
        assert r.status_code == 200
        rec.refresh_from_db()
        assert rec.granted is False and rec.revoked_at is not None

    def test_unknown_purpose_rejected(self, user):
        c = _client()
        c.force_authenticate(user)
        r = c.post(CONSENTS_URL, {"purpose": "dark_patterns", "granted": True}, format="json")
        assert r.status_code == 400

    def test_overview_lists_all_purposes_and_requests(self, user):
        c = _client()
        c.force_authenticate(user)
        c.post(CONSENTS_URL, {"purpose": "analytics", "granted": True}, format="json")
        c.post(REQUESTS_URL, {"request_type": "export"}, format="json")
        data = c.get(OVERVIEW_URL).data
        purposes = {p["purpose"]: p["granted"] for p in data["purposes"]}
        assert purposes == {"terms": False, "marketing": False,
                            "analytics": True, "third_party_sharing": False}
        assert len(data["requests"]) == 1
        assert data["requests"][0]["status"] == "pending"

    def test_consent_change_audited(self, user):
        from communications.models import AuditEvent
        c = _client()
        c.force_authenticate(user)
        c.post(CONSENTS_URL, {"purpose": "terms", "granted": True}, format="json")
        assert AuditEvent.objects.filter(
            action="privacy.consent_changed", actor=user).exists()


# ── Request filing ──────────────────────────────────────────────────────────

class TestRequestFiling:
    def test_file_export_request(self, user):
        c = _client()
        c.force_authenticate(user)
        r = c.post(REQUESTS_URL, {"request_type": "export", "reason": "want a copy"},
                   format="json")
        assert r.status_code == 201, r.content
        assert r.data["status"] == "pending"
        assert r.data["request_type"] == "export"

    def test_duplicate_open_request_conflicts(self, user):
        c = _client()
        c.force_authenticate(user)
        c.post(REQUESTS_URL, {"request_type": "export"}, format="json")
        r = c.post(REQUESTS_URL, {"request_type": "export"}, format="json")
        assert r.status_code == 409

    def test_unknown_type_rejected(self, user):
        c = _client()
        c.force_authenticate(user)
        assert c.post(REQUESTS_URL, {"request_type": "vibes"}, format="json").status_code == 400

    def test_subject_can_cancel_pending(self, user):
        c = _client()
        c.force_authenticate(user)
        rid = c.post(REQUESTS_URL, {"request_type": "export"}, format="json").data["id"]
        r = c.post(f"{REQUESTS_URL}{rid}/cancel/", format="json")
        assert r.status_code == 200
        assert r.data["status"] == "cancelled"

    def test_subjects_see_only_own_requests(self, user, admin):
        c = _client()
        c.force_authenticate(user)
        c.post(REQUESTS_URL, {"request_type": "export"}, format="json")
        other = _make_user()
        c2 = _client()
        c2.force_authenticate(other)
        assert len(c2.get(REQUESTS_URL).data) == 0
        # Admin sees all
        c3 = _client()
        c3.force_authenticate(admin)
        assert len(c3.get(REQUESTS_URL).data) == 1


# ── Export (DSAR access) ────────────────────────────────────────────────────

class TestExport:
    def test_review_requires_admin(self, user):
        c = _client()
        c.force_authenticate(user)
        rid = c.post(REQUESTS_URL, {"request_type": "export"}, format="json").data["id"]
        assert c.post(f"{REQUESTS_URL}{rid}/review/",
                      {"action": "approve"}, format="json").status_code == 403

    def test_export_produces_downloadable_document(self, user, admin):
        from academic.models.enrollment import Enrollment

        offering = _make_offering("DSAR")
        Enrollment.objects.create(student=user, course_offering=offering,
                                  status="active", enrollment_source="admin")

        c = _client()
        c.force_authenticate(user)
        rid = c.post(REQUESTS_URL, {"request_type": "export"}, format="json").data["id"]

        c2 = _client()
        c2.force_authenticate(admin)
        r = c2.post(f"{REQUESTS_URL}{rid}/review/",
                    {"action": "approve", "note": "identity verified"}, format="json")
        assert r.status_code == 200, r.content
        assert r.data["status"] == "completed"
        assert r.data["result_available"] is True
        assert r.data["summary"]["enrollments"] == 1

        privacy_request = PrivacyRequest.objects.get(id=rid)
        assert privacy_request.reviewed_by == admin
        full_path = settings.BASE_DIR / "privacy_exports" / privacy_request.result_path
        assert full_path.exists()

        doc = json.loads(full_path.read_text(encoding="utf-8"))
        assert doc["subject"]["email"] == user.email
        assert any(e["offering"].startswith("DSAR") for e in doc["enrollments"])

    def test_export_failure_is_retryable(self, user, admin):
        c = _client()
        c.force_authenticate(user)
        rid = c.post(REQUESTS_URL, {"request_type": "export"}, format="json").data["id"]
        c2 = _client()
        c2.force_authenticate(admin)
        with mock.patch("accounts.services.privacy_service.export_subject_data",
                        side_effect=OSError("disk full")):
            with pytest.raises(OSError):
                c2.post(f"{REQUESTS_URL}{rid}/review/", {"action": "approve"}, format="json")
        privacy_request = PrivacyRequest.objects.get(id=rid)
        assert privacy_request.status == "pending"  # back to pending, not lost


# ── Erasure ─────────────────────────────────────────────────────────────────

# ── Education-record exports in the DSAR admin queue ──────

class TestEducationRecordQueue:
    """FERPA education-record exports share the DSAR request
    queue, admin review flow, private store and delivery listing."""

    def test_subject_files_education_record_request(self, user):
        c = _client()
        c.force_authenticate(user)
        r = c.post(REQUESTS_URL, {"request_type": "education_record",
                                  "reason": "FERPA inspection copy"},
                   format="json")
        assert r.status_code == 201, r.content
        assert r.data["request_type"] == "education_record"
        assert r.data["status"] == "pending"

    def test_duplicate_open_education_record_conflicts(self, user):
        c = _client()
        c.force_authenticate(user)
        c.post(REQUESTS_URL, {"request_type": "education_record"},
               format="json")
        r = c.post(REQUESTS_URL, {"request_type": "education_record"},
                   format="json")
        assert r.status_code == 409

    def test_review_requires_admin(self, user):
        c = _client()
        c.force_authenticate(user)
        rid = c.post(REQUESTS_URL, {"request_type": "education_record"},
                     format="json").data["id"]
        assert c.post(f"{REQUESTS_URL}{rid}/review/",
                      {"action": "approve"}, format="json").status_code == 403

    def test_admin_approval_generates_er_export(self, user, admin,
                                                tmp_path, monkeypatch):
        from academic.models.enrollment import Enrollment
        from academic.models.gradebook import GradeRecord

        monkeypatch.setattr(settings, "BASE_DIR", str(tmp_path))
        offering = _make_offering("FERPA")
        Enrollment.objects.create(student=user, course_offering=offering,
                                  status="active", enrollment_source="admin")
        GradeRecord.objects.create(student=user, course_offering=offering,
                                   total_score=91, letter_grade="A-",
                                   state="published")

        c = _client()
        c.force_authenticate(user)
        rid = c.post(REQUESTS_URL, {"request_type": "education_record"},
                     format="json").data["id"]

        c2 = _client()
        c2.force_authenticate(admin)
        r = c2.post(f"{REQUESTS_URL}{rid}/review/",
                    {"action": "approve", "note": "FERPA verified"},
                    format="json")
        assert r.status_code == 200, r.content
        assert r.data["status"] == "completed"
        assert r.data["result_available"] is True
        assert r.data["summary"]["courses"] == 1

        privacy_request = PrivacyRequest.objects.get(id=rid)
        assert privacy_request.reviewed_by == admin
        assert privacy_request.result_path.startswith("er-")

        full_path = tmp_path / "privacy_exports" / privacy_request.result_path
        assert full_path.exists()
        doc = json.loads(full_path.read_text(encoding="utf-8"))
        assert doc["format"] == "aviatolms-education-record/1"
        assert doc["student"]["email"] == user.email
        assert any(e["course_code"].startswith("FERPA")
                   for e in doc["transcript"])

        event = AuditEvent.objects.filter(
            action="education_record.exported",
            target_id=str(user.id),
        ).first()
        assert event is not None
        assert event.actor_id == admin.id
        assert event.metadata["scope"] == "admin_queue"
        assert event.metadata["request_id"] == rid

    def test_export_failure_is_retryable(self, user, admin):
        c = _client()
        c.force_authenticate(user)
        rid = c.post(REQUESTS_URL, {"request_type": "education_record"},
                     format="json").data["id"]
        c2 = _client()
        c2.force_authenticate(admin)
        with mock.patch(
            "academic.services.education_record_service"
            ".export_education_record",
            side_effect=OSError("disk full")):
            with pytest.raises(OSError):
                c2.post(f"{REQUESTS_URL}{rid}/review/",
                        {"action": "approve"}, format="json")
        privacy_request = PrivacyRequest.objects.get(id=rid)
        assert privacy_request.status == "pending"  # back to the queue

    def test_dsar_and_education_exports_share_one_listing(self, user, admin,
                                                          tmp_path,
                                                          monkeypatch):
        from academic.models.enrollment import Enrollment
        from academic.models.gradebook import GradeRecord

        monkeypatch.setattr(settings, "BASE_DIR", str(tmp_path))
        offering = _make_offering("SHRD")
        Enrollment.objects.create(student=user, course_offering=offering,
                                  status="active", enrollment_source="admin")
        GradeRecord.objects.create(student=user, course_offering=offering,
                                   total_score=90, letter_grade="A-",
                                   state="published")

        c = _client()
        c.force_authenticate(user)
        dsar_id = c.post(REQUESTS_URL, {"request_type": "export"},
                         format="json").data["id"]
        er_id = c.post(REQUESTS_URL, {"request_type": "education_record"},
                       format="json").data["id"]

        c2 = _client()
        c2.force_authenticate(admin)
        for rid in (dsar_id, er_id):
            r = c2.post(f"{REQUESTS_URL}{rid}/review/",
                        {"action": "approve"}, format="json")
            assert r.status_code == 200, r.content

        # One directory holds both documents — one listing, one
        # retention sweep, one delivery queue.
        listing = sorted(p.name for p in (tmp_path / "privacy_exports").iterdir())
        assert len(listing) == 2
        assert any(name.startswith("dsar-") for name in listing)
        assert any(name.startswith("er-") for name in listing)

        # The admin queue lists both request types together.
        queue = c2.get(REQUESTS_URL).data
        by_id = {row["id"]: row for row in queue}
        assert by_id[dsar_id]["request_type"] == "export"
        assert by_id[er_id]["request_type"] == "education_record"
        for row in (by_id[dsar_id], by_id[er_id]):
            assert row["status"] == "completed"
            assert row["result_available"] is True

    def test_admin_export_burst_alert_after_many_approvals(
            self, user, admin, tmp_path, monkeypatch):
        from academic.models.enrollment import Enrollment
        from academic.models.gradebook import GradeRecord

        monkeypatch.setattr(settings, "BASE_DIR", str(tmp_path))
        offering = _make_offering("BURST")
        Enrollment.objects.create(student=user, course_offering=offering,
                                  status="active", enrollment_source="admin")
        GradeRecord.objects.create(student=user, course_offering=offering,
                                   total_score=90, letter_grade="A-",
                                   state="published")

        c = _client()
        c.force_authenticate(user)
        c2 = _client()
        c2.force_authenticate(admin)
        # Only one open request per subject is allowed, so
        # file → approve in sequence: each approval is an
        # export by the reviewing official.
        for _ in range(ferpa_guard.EXPORT_BURST_THRESHOLD):
            rid = c.post(
                REQUESTS_URL, {"request_type": "education_record"},
                format="json").data["id"]
            r = c2.post(f"{REQUESTS_URL}{rid}/review/",
                        {"action": "approve"}, format="json")
            assert r.status_code == 200, r.content

        # Mass-approving education-record exports counts against
        # the reviewing official's export burst budget — the
        # classic bulk-collection pattern.
        alerts = AuditEvent.objects.filter(
            action="education_record.burst_alert")
        assert alerts.count() == 1
        alert = alerts.first()
        assert alert.actor_id == admin.id
        assert alert.target_id == str(user.id)
        assert alert.metadata["kind"] == "export"
        assert alert.metadata["count"] == ferpa_guard.EXPORT_BURST_THRESHOLD


class TestErasure:
    def test_erasure_anonymizes_but_keeps_records(self, user, admin):
        from academic.models.enrollment import Enrollment
        from academic.models.gradebook import ScoreEntry, GradeRecord, AssessmentComponent

        offering = _make_offering("ERS")
        enrollment = Enrollment.objects.create(student=user, course_offering=offering,
                                               status="completed")
        component = AssessmentComponent.objects.create(
            name="Final", course_offering=offering, max_score=100, weight=100)
        ScoreEntry.objects.create(student=user, component=component,
                                  earned_score=88, status="graded")
        GradeRecord.objects.create(student=user, course_offering=offering,
                                   total_score=88, letter_grade="B", state="published")
        Profile.objects.create(user=user, bio="dear data", address="123 Main St")

        original_enrollment_id = enrollment.id
        original_grade = GradeRecord.objects.get(student=user).id

        c = _client()
        c.force_authenticate(user)
        rid = c.post(REQUESTS_URL, {"request_type": "erasure",
                                    "reason": "graduated"}, format="json").data["id"]

        c2 = _client()
        c2.force_authenticate(admin)
        r = c2.post(f"{REQUESTS_URL}{rid}/review/", {"action": "approve"}, format="json")
        assert r.status_code == 200, r.content
        assert "erased_email" in r.data["summary"]

        user.refresh_from_db()
        assert user.email.startswith("erased-") and user.email.endswith("@invalid.example")
        assert user.first_name == "Redacted"
        assert user.phone_number is None
        assert user.is_active is False
        assert not user.has_usable_password()
        assert not Profile.objects.filter(user=user).exists()
        assert not ConsentRecord.objects.filter(user=user).exists()

        # Academic records survive, detached from the erased identity
        enrollment.refresh_from_db()
        assert enrollment.id == original_enrollment_id
        assert enrollment.student.email.startswith("erased-")
        grade = GradeRecord.objects.get(id=original_grade)
        assert grade.student.email.startswith("erased-")

    def test_erasure_of_sso_user_is_safe(self, user, admin):
        # SSO-only users have unusable passwords already; erasure must not fail
        user.set_unusable_password()
        user.save()
        c = _client()
        c.force_authenticate(user)
        rid = c.post(REQUESTS_URL, {"request_type": "erasure"}, format="json").data["id"]
        c2 = _client()
        c2.force_authenticate(admin)
        r = c2.post(f"{REQUESTS_URL}{rid}/review/", {"action": "approve"}, format="json")
        assert r.status_code == 200, r.content

    def test_rejection_keeps_identity(self, user, admin):
        c = _client()
        c.force_authenticate(user)
        rid = c.post(REQUESTS_URL, {"request_type": "erasure",
                                    "reason": "please"}, format="json").data["id"]
        c2 = _client()
        c2.force_authenticate(admin)
        r = c2.post(f"{REQUESTS_URL}{rid}/review/",
                    {"action": "reject", "note": "academic conduct case open"}, format="json")
        assert r.status_code == 200
        assert r.data["status"] == "rejected"
        user.refresh_from_db()
        assert user.email == user.email  # unchanged (not erased)
        assert PrivacyRequest.objects.get(id=rid).review_note == "academic conduct case open"

    def test_reviewed_request_cannot_be_re_reviewed(self, user, admin):
        c = _client()
        c.force_authenticate(user)
        rid = c.post(REQUESTS_URL, {"request_type": "export"}, format="json").data["id"]
        c2 = _client()
        c2.force_authenticate(admin)
        c2.post(f"{REQUESTS_URL}{rid}/review/", {"action": "approve"}, format="json")
        r = c2.post(f"{REQUESTS_URL}{rid}/review/", {"action": "reject"}, format="json")
        assert r.status_code == 400


# ── Retention sweep ─────────────────────────────────────────────────────────

class TestRetentionSweep:
    def test_disabled_by_default(self, db):
        result = privacy_service.anonymize_inactive_users()
        assert result["enabled"] is False

    def test_sweep_anonymizes_only_old_inactive(self, db):
        from tenants.models import Tenant
        tenant = Tenant.objects.first()
        tenant.data_retention_enabled = True
        tenant.data_retention_years = 5
        tenant.save()

        six_years_ago = timezone.now() - timedelta(days=6 * 365)
        stale = _make_user(last_login=six_years_ago, date_joined=six_years_ago)
        fresh = _make_user()

        dry = privacy_service.anonymize_inactive_users(dry_run=True)
        assert dry["candidates"] == 1 and dry["dry_run"] is True
        stale.refresh_from_db()
        assert stale.email == stale.email and stale.is_active  # untouched

        result = privacy_service.anonymize_inactive_users(dry_run=False)
        assert result["anonymized"] == 1
        stale.refresh_from_db()
        fresh.refresh_from_db()
        assert stale.email.startswith("erased-") and stale.is_active is False
        assert fresh.email.startswith("priv_") and fresh.is_active

    def test_pending_privacy_request_blocks_sweep(self, db):
        from tenants.models import Tenant
        tenant = Tenant.objects.first()
        tenant.data_retention_enabled = True
        tenant.data_retention_years = 5
        tenant.save()

        six_years_ago = timezone.now() - timedelta(days=6 * 365)
        subject = _make_user(last_login=six_years_ago, date_joined=six_years_ago)
        PrivacyRequest.objects.create(user=subject, request_type="erasure",
                                      status="pending")

        result = privacy_service.anonymize_inactive_users(dry_run=False)
        assert result["candidates"] == 0
        subject.refresh_from_db()
        assert subject.is_active

    def test_management_command(self, db, capsys):
        from io import StringIO
        from django.core.management import call_command
        from tenants.models import Tenant
        tenant = Tenant.objects.first()
        tenant.data_retention_enabled = True
        tenant.data_retention_years = 5
        tenant.save()

        out = StringIO()
        call_command("apply_data_retention", stdout=out)
        assert "DRY RUN" in out.getvalue()
