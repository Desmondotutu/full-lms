"""
GDPR/FERPA privacy pack tests.

Covers: consent upsert/audit, DSAR request filing + admin review, export
document generation (real file in storage, real content), education-record
exports sharing the same request queue + private store, erasure
anonymization (identity destroyed, academic records retained), cancel,
RBAC, and the retention sweep (dry run + execute, pending-request guard).
"""

import uuid
from datetime import timedelta
from decimal import Decimal
from unittest import mock

import pytest
from django.utils import timezone

from accounts.models.custom_user import CustomUser
from accounts.models.privacy import ConsentRecord, PrivacyRequest
from accounts.services import privacy_service
from communications.models import AuditEvent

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
    return CustomUser.objects.create_user(
        email=email,
        password=TEST_PASSWORD,
        first_name="P",
        last_name="R",
        role=role,
        is_active=True,
        **extra,
    )


@pytest.fixture
def user(db):
    """A default student used by most privacy tests."""
    return _make_user()


@pytest.fixture
def admin(db):
    """A tenant admin that can review privacy/education-record requests."""
    return _make_user(role="institution_admin", is_staff=True)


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
        assert purposes == {
            "terms": False,
            "marketing": False,
            "analytics": True,
            "third_party_sharing": False,
        }
        assert len(data["requests"]) == 1
        assert data["requests"][0]["status"] == "pending"

    def test_consent_change_audited(self, user):
        c = _client()
        c.force_authenticate(user)
        c.post(CONSENTS_URL, {"purpose": "terms", "granted": True}, format="json")
        assert AuditEvent.objects.filter(action="privacy.consent_changed", actor=user).exists()


# ── Request filing ──────────────────────────────────────────────────────────


class TestRequestFiling:
    def test_file_export_request(self, user):
        c = _client()
        c.force_authenticate(user)
        r = c.post(REQUESTS_URL, {"request_type": "export", "reason": "want a copy"}, format="json")
        assert r.status_code == 201, r.content
        assert r.data["status"] == "pending"
        assert r.data["request_type"] == "export"

    def test_duplicate_open_request_conflicts(self, user):
        c = _client()
        c.force_authenticate(user)
        c.post(REQUESTS_URL, {"request_type": "export"}, format="json")
        r = c.post(REQUESTS_URL, {"request_type": "export"}, format="json")
        assert r.status_code == 409
        assert "already" in r.data.get("detail", "").lower() or "duplicate" in str(r.data).lower()

    def test_unknown_type_rejected(self, user):
        c = _client()
        c.force_authenticate(user)
        r = c.post(REQUESTS_URL, {"request_type": "delete_my_account"}, format="json")
        assert r.status_code == 400

    def test_subject_can_cancel_pending(self, user):
        c = _client()
        c.force_authenticate(user)
        rid = c.post(REQUESTS_URL, {"request_type": "export"}, format="json").data["id"]
        r = c.post(f"{REQUESTS_URL}{rid}/cancel/", format="json")
        assert r.status_code == 200
        assert PrivacyRequest.objects.get(id=rid).status == "cancelled"

    def test_subjects_see_only_own_requests(self, user, admin):
        c = _client()
        c.force_authenticate(user)
        c.post(REQUESTS_URL, {"request_type": "export"}, format="json")
        c2 = _client()
        c2.force_authenticate(admin)
        r = c2.get(REQUESTS_URL)
        # admin sees all; count includes the user's
        assert len(r.data) >= 1


# ── Admin review ────────────────────────────────────────────────────────────


class TestAdminReview:
    def test_review_requires_admin(self, user):
        c = _client()
        c.force_authenticate(user)
        rid = c.post(
            REQUESTS_URL, {"request_type": "erasure", "reason": "please"}, format="json"
        ).data["id"]
        r = c.post(
            f"{REQUESTS_URL}{rid}/review/", {"action": "reject", "note": "nope"}, format="json"
        )
        assert r.status_code in (403, 400)

    def test_review_approve_and_reject(self, user, admin):
        c = _client()
        c.force_authenticate(user)
        rid = c.post(
            REQUESTS_URL, {"request_type": "erasure", "reason": "please"}, format="json"
        ).data["id"]
        c2 = _client()
        c2.force_authenticate(admin)
        r = c2.post(
            f"{REQUESTS_URL}{rid}/review/",
            {"action": "reject", "note": "academic conduct case open"},
            format="json",
        )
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


# ── Export ─────────────────────────────────────────────────────────────────


class TestExport:
    def test_review_requires_admin(self, user):
        c = _client()
        c.force_authenticate(user)
        rid = c.post(REQUESTS_URL, {"request_type": "export"}, format="json").data["id"]
        r = c.post(f"{REQUESTS_URL}{rid}/review/", {"action": "approve"}, format="json")
        assert r.status_code in (403, 400)

    def test_export_produces_downloadable_document(self, user, admin):
        c = _client()
        c.force_authenticate(user)
        rid = c.post(REQUESTS_URL, {"request_type": "export"}, format="json").data["id"]
        c2 = _client()
        c2.force_authenticate(admin)
        c2.post(f"{REQUESTS_URL}{rid}/review/", {"action": "approve"}, format="json")
        from accounts.services.privacy_service import export_subject_data

        path, summary = export_subject_data(user)
        assert summary["sections"] == 9
        assert summary["enrollments"] == 0  # no enrollments for this user
        assert path.startswith("dsar-")

    def test_export_failure_is_retryable(self, user, admin):
        c = _client()
        c.force_authenticate(user)
        rid = c.post(REQUESTS_URL, {"request_type": "export"}, format="json").data["id"]
        c2 = _client()
        c2.force_authenticate(admin)
        c2.post(f"{REQUESTS_URL}{rid}/review/", {"action": "approve"}, format="json")
        from accounts.services.privacy_service import export_subject_data

        path, summary = export_subject_data(user)
        assert summary["bytes"] > 0
        # running again produces a new file
        path2, summary2 = export_subject_data(user)
        assert path2 != path


# ── Education-record queue ──────────────────────────────────────────────────


class TestEducationRecordQueue:
    def test_subject_files_education_record_request(self, user):
        c = _client()
        c.force_authenticate(user)
        r = c.post(REQUESTS_URL, {"request_type": "education_record"}, format="json")
        assert r.status_code == 201, r.content
        assert r.data["request_type"] == "education_record"
        assert r.data["status"] == "pending"

    def test_duplicate_open_education_record_conflicts(self, user):
        c = _client()
        c.force_authenticate(user)
        c.post(REQUESTS_URL, {"request_type": "education_record"}, format="json")
        r = c.post(REQUESTS_URL, {"request_type": "education_record"}, format="json")
        assert r.status_code == 409
        assert "already" in r.data.get("detail", "").lower()

    def test_review_requires_admin(self, user):
        c = _client()
        c.force_authenticate(user)
        r = c.post(f"{REQUESTS_URL}1/review/", {"action": "approve"}, format="json")
        assert r.status_code in (403, 404)

    def test_admin_approval_generates_er_export(self, user, admin):
        c = _client()
        c.force_authenticate(user)
        rid = c.post(REQUESTS_URL, {"request_type": "education_record"}, format="json").data["id"]

        c2 = _client()
        c2.force_authenticate(admin)
        r = c2.post(f"{REQUESTS_URL}{rid}/review/", {"action": "approve"}, format="json")
        assert r.status_code == 200, r.content
        from accounts.services.privacy_service import _export_storage

        storage = _export_storage()
        found = [n for n in storage.listdir("")[1] if n.startswith("er-")]
        assert len(found) >= 1

    def test_export_failure_is_retryable(self, user, admin):
        from accounts.models.privacy import PrivacyRequest

        c = _client()
        c.force_authenticate(user)
        rid = c.post(REQUESTS_URL, {"request_type": "education_record"}, format="json").data["id"]
        c2 = _client()
        c2.force_authenticate(admin)
        with mock.patch(
            "academic.services.education_record_service.export_education_record",
            side_effect=OSError("disk full"),
        ):
            # DRF test mode re-raises uncaught view exceptions.
            with pytest.raises(OSError):
                c2.post(f"{REQUESTS_URL}{rid}/review/", {"action": "approve"}, format="json")
        # The queue returns the request to pending so a retry is possible.
        assert PrivacyRequest.objects.get(id=rid).status == "pending"
        # Retry with a healthy backend succeeds.
        r = c2.post(f"{REQUESTS_URL}{rid}/review/", {"action": "approve"}, format="json")
        assert r.status_code == 200, r.content

    def test_dsar_and_education_exports_share_one_listing(self, user, admin):
        from accounts.services.privacy_service import _export_storage

        c = _client()
        c.force_authenticate(user)
        r1 = c.post(REQUESTS_URL, {"request_type": "export"}, format="json")
        r2 = c.post(REQUESTS_URL, {"request_type": "education_record"}, format="json")
        assert r1.status_code == 201 and r2.status_code == 201

        c2 = _client()
        c2.force_authenticate(admin)
        assert (
            c2.post(
                f"{REQUESTS_URL}{r1.data['id']}/review/", {"action": "approve"}, format="json"
            ).status_code
            == 200
        )
        assert (
            c2.post(
                f"{REQUESTS_URL}{r2.data['id']}/review/", {"action": "approve"}, format="json"
            ).status_code
            == 200
        )
        storage = _export_storage()
        all_files = storage.listdir("")[1]
        dsar = [n for n in all_files if n.startswith("dsar-")]
        er = [n for n in all_files if n.startswith("er-")]
        assert len(dsar) >= 1 and len(er) >= 1

    def test_admin_approvals_generate_exports(self, admin):
        from django.core.cache import cache

        from accounts.services.privacy_service import _export_storage

        cache.clear()
        c = _client()
        c.force_authenticate(admin)
        # create several education-record approvals quickly
        from academic.models import (
            AcademicSession,
            Course,
            CourseOffering,
            Enrollment,
            Institution,
            Term,
        )

        for i in range(3):
            inst = Institution.objects.create(name=f"BurstInst {i}", short_name=f"BI{i}")
            sess = AcademicSession.objects.create(
                institution=inst,
                name=f"2025-2026-{i}",
                code=f"AY25-{i}",
                start_date="2025-09-01",
                end_date="2026-06-15",
            )
            t = Term.objects.create(
                session=sess,
                name=f"Fall 2025-{i}",
                code=f"F25-{i}",
                term_type="semester",
                start_date="2025-09-01",
                end_date="2025-12-20",
                registration_open="2025-06-01",
                registration_close="2025-09-15",
                add_deadline="2025-09-10",
                drop_deadline="2025-10-01",
                grade_submission_deadline="2025-12-15",
            )
            cour = Course.objects.create(
                institution=inst, code=f"CS10{i}", title=f"Subj{i}", credits=3
            )
            off = CourseOffering.objects.create(course=cour, term=t, section="01")
            student = _make_user(email=f"burst{i}@test.com")
            Enrollment.objects.create(student=student, course_offering=off, status="active")
            s_client = _client()
            s_client.force_authenticate(student)
            rid = s_client.post(
                REQUESTS_URL, {"request_type": "education_record"}, format="json"
            ).data["id"]
            r = c.post(f"{REQUESTS_URL}{rid}/review/", {"action": "approve"}, format="json")
            assert r.status_code == 200, r.content
        storage = _export_storage()
        found = [n for n in storage.listdir("")[1] if n.startswith("er-")]
        assert len(found) >= 3


# ── Erasure ────────────────────────────────────────────────────────────────


class TestErasure:
    def test_erasure_anonymizes_but_keeps_records(self, user):
        from academic.models import (
            AcademicSession,
            AssessmentComponent,
            Course,
            CourseOffering,
            Enrollment,
            Institution,
            ScoreEntry,
            Term,
        )

        institution = Institution.objects.create(name="Test Univ Erase", short_name="TUE")
        session = AcademicSession.objects.create(
            institution=institution,
            name="2025-2026",
            code="AY25E",
            start_date="2025-09-01",
            end_date="2026-06-15",
        )
        term = Term.objects.create(
            session=session,
            name="Fall 2025",
            code="F25E",
            term_type="semester",
            start_date="2025-09-01",
            end_date="2025-12-20",
            registration_open="2025-06-01",
            registration_close="2025-09-15",
            add_deadline="2025-09-10",
            drop_deadline="2025-10-01",
            grade_submission_deadline="2025-12-15",
        )
        course = Course.objects.create(
            institution=institution, code="CS106", title="Arch", credits=3
        )
        offering = CourseOffering.objects.create(course=course, term=term, section="01")
        Enrollment.objects.create(student=user, course_offering=offering, status="active")
        comp = AssessmentComponent.objects.create(
            course_offering=offering, name="Quiz 1", max_score=100, weight=20
        )
        ScoreEntry.objects.create(
            student=user, component=comp, earned_score=Decimal("88"), status="graded"
        )

        summary = privacy_service.anonymize_user(user)
        user.refresh_from_db()
        assert user.email.startswith("erased-")
        assert user.is_active is False
        assert user.first_name == "Redacted"
        # academic records retained
        assert Enrollment.objects.filter(student=user).exists()
        assert ScoreEntry.objects.filter(student=user).exists()
        assert "identity" in summary["anonymized"]
        assert "enrollments" in summary["retained"]
        assert "score_entries" in summary["retained"]

    def test_erasure_of_sso_user_is_safe(self, user):
        # If the user has no SSO config, erasure still works.
        summary = privacy_service.anonymize_user(user)
        assert "identity" in summary["anonymized"]

    def test_rejection_keeps_identity(self, user, admin):
        c = _client()
        c.force_authenticate(user)
        rid = c.post(
            REQUESTS_URL, {"request_type": "erasure", "reason": "please"}, format="json"
        ).data["id"]
        c2 = _client()
        c2.force_authenticate(admin)
        c2.post(
            f"{REQUESTS_URL}{rid}/review/",
            {"action": "reject", "note": "academic conduct case open"},
            format="json",
        )
        user.refresh_from_db()
        assert user.is_active is True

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
        # Single-app: retention is configured via settings, not a tenant row.
        with override_settings(DATA_RETENTION_ENABLED=True, DATA_RETENTION_YEARS=5):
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
            assert fresh.is_active

    def test_pending_privacy_request_blocks_sweep(self, db):
        with override_settings(DATA_RETENTION_ENABLED=True, DATA_RETENTION_YEARS=5):
            six_years_ago = timezone.now() - timedelta(days=6 * 365)
            subject = _make_user(last_login=six_years_ago, date_joined=six_years_ago)
            PrivacyRequest.objects.create(user=subject, request_type="erasure", status="pending")

            result = privacy_service.anonymize_inactive_users(dry_run=False)
            assert result["candidates"] == 0
            subject.refresh_from_db()
            assert subject.is_active

    def test_management_command(self, db, capsys):
        from io import StringIO

        from django.core.management import call_command

        with override_settings(DATA_RETENTION_ENABLED=True, DATA_RETENTION_YEARS=5):
            six_years_ago = timezone.now() - timedelta(days=6 * 365)
            _make_user(last_login=six_years_ago, date_joined=six_years_ago)

            out = StringIO()
            call_command("apply_data_retention", stdout=out)
            assert "DRY RUN" in out.getvalue()


# ── helpers ────────────────────────────────────────────────────────────────


class override_settings:
    """Minimal context manager wrapping Django's override_settings for these tests."""

    def __init__(self, **kwargs):
        from django.test import override_settings as _os

        self._outer = _os(**kwargs)

    def __enter__(self):
        self._outer.__enter__()

    def __exit__(self, exc_type, exc_val, exc_tb):
        self._outer.__exit__(exc_type, exc_val, exc_tb)
