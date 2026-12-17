"""
§15.1 instructor language-pack control with admin approval.

Before this feature the tenant default language was admin-only, so an
instructor teaching a Spanish-language ground school had no path to a
Spanish course UI. The model under test (``accounts.language_packs``):

* only teaching staff of the offering (or a tenant admin) may request;
* the request is pending until a tenant admin approves or rejects — a
  non-admin decision is refused, and that is the point of the gap row
  (skipping the approval would silently re-instate "admin-only");
* a tenant admin's own request needs no approval and lands approved;
* one active pack per (offering, language): duplicates are refused, a
  rejected request may be re-requested;
* ``/api/i18n/?course_offering=N`` resolves the approved pack.
"""

import uuid
from datetime import date

import pytest
from django.core.exceptions import ValidationError
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser
from accounts.models.language_pack import LanguagePackRequest

pytestmark = pytest.mark.django_db

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "LangPack123!"

I18N_URL = "/api/i18n/"
PACKS_URL = "/api/auth/language-packs/"


def _client(user=None):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    if user is not None:
        c.force_authenticate(user)
    return c


def _user(prefix, role):
    return CustomUser.objects.create_user(
        email=f"{prefix}_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=prefix.title(),
        last_name="Tester",
        role=role,
        is_active=True,
    )


@pytest.fixture
def spine(db):
    """Institution, term, course, offering taught by an instructor."""
    from academic.models.course import Course, CourseOffering
    from academic.models.institution import AcademicSession, Institution, Term

    suffix = uuid.uuid4().hex[:6]
    institution = Institution.objects.create(
        name=f"Pack Inst {suffix}",
        short_name=f"LP{suffix}",
    )
    session = AcademicSession.objects.create(
        institution=institution,
        name="2026",
        start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31),
    )
    term = Term.objects.create(
        session=session,
        name="Spring",
        code=f"LPT{suffix}",
        start_date=date(2026, 1, 10),
        end_date=date(2026, 5, 20),
        registration_open=date(2025, 12, 1),
        registration_close=date(2026, 1, 5),
        add_deadline=date(2026, 1, 20),
        drop_deadline=date(2026, 2, 1),
        grade_submission_deadline=date(2026, 6, 1),
    )
    course = Course.objects.create(
        institution=institution,
        code=f"LP{suffix}",
        title="Ground School ES",
        credits=3,
    )
    instructor = _user("packinstructor", "instructor")
    institution_admin = _user("packadmin", "institution_admin")
    offering = CourseOffering.objects.create(
        course=course,
        term=term,
        section="01",
        instructor=instructor,
        status="published",
    )
    return {
        "offering": offering,
        "instructor": instructor,
        "institution_admin": institution_admin,
    }


# ── Requesting ───────────────────────────────────────────────────────────────


class TestRequesting:
    def test_offering_instructor_may_request(self, spine):
        from accounts import language_packs

        row = language_packs.request_language_pack(
            actor=spine["instructor"],
            offering=spine["offering"],
            language="es",
            note="Spanish-language ground school cohort.",
        )
        assert row.status == LanguagePackRequest.Status.PENDING
        assert row.requested_by_id == spine["instructor"].pk

    def test_student_may_not_request(self, spine):
        from accounts import language_packs

        student = _user("packstudent", "student")
        with pytest.raises(ValidationError):
            language_packs.request_language_pack(
                actor=student,
                offering=spine["offering"],
                language="es",
            )

    def test_instructor_of_another_offering_may_not_request(self, spine):
        from accounts import language_packs

        other_instructor = _user("packother", "instructor")
        with pytest.raises(ValidationError):
            language_packs.request_language_pack(
                actor=other_instructor,
                offering=spine["offering"],
                language="es",
            )

    def test_unknown_language_refused(self, spine):
        from accounts import language_packs

        with pytest.raises(ValidationError):
            language_packs.request_language_pack(
                actor=spine["instructor"],
                offering=spine["offering"],
                language="xx",
            )

    def test_duplicate_pending_request_refused(self, spine):
        from accounts import language_packs

        language_packs.request_language_pack(
            actor=spine["instructor"],
            offering=spine["offering"],
            language="es",
        )
        with pytest.raises(ValidationError):
            language_packs.request_language_pack(
                actor=spine["instructor"],
                offering=spine["offering"],
                language="es",
            )


# ── The admin decision ───────────────────────────────────────────────────────


class TestAdminDecision:
    def test_only_an_institution_admin_may_approve(self, spine):
        from accounts import language_packs

        row = language_packs.request_language_pack(
            actor=spine["instructor"],
            offering=spine["offering"],
            language="es",
        )
        with pytest.raises(ValidationError):
            language_packs.approve(row.pk, spine["instructor"])
        row.refresh_from_db()
        assert row.status == LanguagePackRequest.Status.PENDING

    def test_only_an_institution_admin_may_reject(self, spine):
        from accounts import language_packs

        row = language_packs.request_language_pack(
            actor=spine["instructor"],
            offering=spine["offering"],
            language="es",
        )
        with pytest.raises(ValidationError):
            language_packs.reject(row.pk, spine["instructor"])

    def test_approval_activates_the_pack(self, spine):
        from accounts import language_packs

        row = language_packs.request_language_pack(
            actor=spine["instructor"],
            offering=spine["offering"],
            language="es",
        )
        language_packs.approve(row.pk, spine["institution_admin"])
        assert language_packs.approved_language_for(spine["offering"]) == "es"

    def test_rejection_records_the_reason_and_allows_re_request(self, spine):
        from accounts import language_packs

        row = language_packs.request_language_pack(
            actor=spine["instructor"],
            offering=spine["offering"],
            language="es",
        )
        language_packs.reject(
            row.pk, spine["institution_admin"], decision_note="Catalog not ready."
        )
        row.refresh_from_db()
        assert row.status == LanguagePackRequest.Status.REJECTED
        assert row.decision_note == "Catalog not ready."
        assert language_packs.approved_language_for(spine["offering"]) == ""

        again = language_packs.request_language_pack(
            actor=spine["instructor"],
            offering=spine["offering"],
            language="es",
            note="Re-requesting with translations ready.",
        )
        assert again.status == LanguagePackRequest.Status.PENDING

    def test_an_already_decided_request_cannot_be_decided_again(self, spine):
        from accounts import language_packs

        row = language_packs.request_language_pack(
            actor=spine["instructor"],
            offering=spine["offering"],
            language="es",
        )
        language_packs.approve(row.pk, spine["institution_admin"])
        with pytest.raises(ValidationError):
            language_packs.reject(row.pk, spine["institution_admin"])

    def test_admin_request_auto_approves(self, spine):
        from accounts import language_packs

        row = language_packs.request_language_pack(
            actor=spine["institution_admin"],
            offering=spine["offering"],
            language="fr",
        )
        row.refresh_from_db()
        assert row.status == LanguagePackRequest.Status.APPROVED
        assert language_packs.approved_language_for(spine["offering"]) == "fr"

    def test_request_and_decision_are_audited(self, spine):
        from accounts import language_packs
        from communications.models import AuditEvent
        from core_platform.audit import AuditEventAction

        row = language_packs.request_language_pack(
            actor=spine["instructor"],
            offering=spine["offering"],
            language="es",
        )
        language_packs.approve(row.pk, spine["institution_admin"])
        actions = list(
            AuditEvent.objects.filter(target_type="language_pack_request").values_list(
                "action", flat=True
            )
        )
        assert AuditEventAction.LANGUAGE_PACK_REQUESTED in actions
        assert AuditEventAction.LANGUAGE_PACK_APPROVED in actions


# ── API surface ──────────────────────────────────────────────────────────────


class TestLanguagePackAPI:
    def test_full_request_approve_and_i18n_resolution(self, spine):
        offering, instructor, institution_admin = (
            spine["offering"],
            spine["instructor"],
            spine["institution_admin"],
        )

        c = _client(instructor)
        response = c.post(
            PACKS_URL,
            {
                "offering": offering.pk,
                "language": "es",
                "note": "Spanish cohort.",
            },
            format="json",
        )
        assert response.status_code == 201, response.content
        pk = response.data["id"]
        assert response.data["status"] == "pending"

        # The instructor sees their own request; a student sees none.
        assert len(_client(instructor).get(PACKS_URL).data) >= 1
        student = _user("packstudent2", "student")
        assert _client(student).get(PACKS_URL).data == []

        # Non-admin cannot decide; admin approves.
        assert _client(instructor).post(
            f"{PACKS_URL}{pk}/approve/",
            {},
            format="json",
        ).status_code in (400, 403)
        response = _client(institution_admin).post(
            f"{PACKS_URL}{pk}/approve/",
            {},
            format="json",
        )
        assert response.status_code == 200, response.content
        assert response.data["status"] == "approved"

        # The approved pack drives /api/i18n/ for the offering.
        data = (
            _client(instructor)
            .get(
                I18N_URL,
                {"course_offering": offering.pk},
            )
            .json()
        )
        assert data["language"] == "es"

    def test_student_request_refused_through_the_api(self, spine):
        student = _user("packstudent3", "student")
        response = _client(student).post(
            PACKS_URL,
            {
                "offering": spine["offering"].pk,
                "language": "es",
            },
            format="json",
        )
        assert response.status_code == 400, response.content

    def test_unknown_offering_is_a_400(self, spine):
        response = _client(spine["instructor"]).post(
            PACKS_URL,
            {
                "offering": 999999,
                "language": "es",
            },
            format="json",
        )
        assert response.status_code == 400, response.content
