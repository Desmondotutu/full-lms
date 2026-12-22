"""P0c backend: originality checks for assignment submissions —
check endpoint, similarity vs a near-duplicate peer, auto-check on
submit behind the per-assignment toggle, student permission denial."""
import uuid
from datetime import date

import pytest
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "testpass123"

ESSAY = (
    "The history of aviation training shows that structured ground "
    "school instruction, combined with supervised simulator practice, "
    "produces safer pilots than unstructured experience alone, because "
    "learners rehearse emergency procedures before facing them in flight."
)
# Near-duplicate: same essay with a couple of words changed.
ESSAY_COPY = ESSAY.replace("safer pilots", "safer aviators").replace(
    "in flight", "in the air",
)


def _user(prefix, role):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=prefix.title(),
        last_name="Tester",
        role=role,
        is_active=True,
    )


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


@pytest.fixture
def instructor(db):
    return _user("p0cinstructor", "instructor")


@pytest.fixture
def student(db):
    return _user("p0cstudent", "student")


@pytest.fixture
def other_student(db):
    return _user("p0cother", "student")


@pytest.fixture
def setup(db, instructor, student, other_student):
    from academic.models import (
        AcademicSession,
        Course,
        CourseOffering,
        Enrollment,
        Institution,
        Term,
    )

    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(name=f"P0c Inst {suffix}", short_name=f"P0{suffix}")
    session = AcademicSession.objects.create(
        institution=inst, name="2026", start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31), is_current=True,
    )
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"P0{suffix}",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 20),
        registration_open=date(2026, 8, 1), registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 10), drop_deadline=date(2026, 9, 20),
        grade_submission_deadline=date(2026, 12, 20),
    )
    course = Course.objects.create(
        institution=inst, code=f"P0C{suffix}", title="P0c Course", credits=3,
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01",
        instructor=instructor, status="open",
    )
    for s in (student, other_student):
        Enrollment.objects.create(
            student=s, course_offering=offering, status="active",
        )
    return {"offering": offering, "course": course}


def _assignment(instructor, offering, **extra):
    r = _client(instructor).post(
        "/api/assignments/",
        {"offering": offering.id, "title": "Essay 1", **extra},
        format="json",
    )
    assert r.status_code == 201, r.content
    return r.data


def _submit(student, assignment_id, text):
    r = _client(student).post(
        f"/api/assignments/{assignment_id}/submit/",
        {"text_content": text},
        format="json",
    )
    assert r.status_code == 200, r.content
    return r.data


class TestCheckSubmissionEndpoint:
    def test_check_flags_near_duplicate_peer(
        self, setup, instructor, student, other_student,
    ):
        from academic.models import OriginalityReport

        assignment = _assignment(instructor, setup["offering"])
        assert assignment["originality_check_enabled"] is False
        first = _submit(student, assignment["id"], ESSAY)
        second = _submit(other_student, assignment["id"], ESSAY_COPY)
        # Toggle off: submitting alone creates no report.
        assert OriginalityReport.objects.count() == 0

        r = _client(instructor).post(
            "/api/originality/check_submission/",
            {"submission_id": second["id"]},
            format="json",
        )
        assert r.status_code == 200, r.content
        assert r.data["status"] == "complete"
        assert r.data["provider"] == "internal"
        assert r.data["assignment_submission"] == second["id"]
        assert r.data["attempt"] is None
        assert float(r.data["similarity_score"]) > 80
        assert r.data["matches"], r.data
        top = r.data["matches"][0]
        assert top["submission_id"] == first["id"]
        assert top["student_id"] == student.id
        assert top["similarity"] > 80
        assert top["passage"]

        # List filter returns the report with its matches.
        r = _client(instructor).get(
            "/api/originality/", {"submission": second["id"]},
        )
        assert r.status_code == 200, r.content
        assert [x["id"] for x in r.data] == [r.data[0]["id"]]
        assert r.data[0]["assignment_submission"] == second["id"]
        assert float(r.data[0]["similarity_score"]) > 80
        assert r.data[0]["matches"][0]["submission_id"] == first["id"]

        # Nothing leaked onto the other submission's list.
        r = _client(instructor).get(
            "/api/originality/", {"submission": first["id"]},
        )
        assert r.data == []

    def test_student_cannot_run_check(
        self, setup, instructor, student,
    ):
        assignment = _assignment(instructor, setup["offering"])
        submission = _submit(student, assignment["id"], ESSAY)
        r = _client(student).post(
            "/api/originality/check_submission/",
            {"submission_id": submission["id"]},
            format="json",
        )
        assert r.status_code in (403, 404), r.content

    def test_unknown_submission_is_404(self, setup, instructor):
        r = _client(instructor).post(
            "/api/originality/check_submission/",
            {"submission_id": 999999999},
            format="json",
        )
        assert r.status_code == 404, r.content


class TestAutoCheckToggle:
    def test_auto_check_on_submit_when_enabled(
        self, setup, instructor, student, other_student,
    ):
        from academic.models import OriginalityReport

        assignment = _assignment(
            instructor, setup["offering"], originality_check_enabled=True,
        )
        assert assignment["originality_check_enabled"] is True

        first = _submit(student, assignment["id"], ESSAY)
        report = OriginalityReport.objects.get(
            assignment_submission_id=first["id"],
        )
        assert report.status == "complete"
        assert float(report.similarity_score) == 0  # no peers yet

        second = _submit(other_student, assignment["id"], ESSAY_COPY)
        report = OriginalityReport.objects.get(
            assignment_submission_id=second["id"],
        )
        assert report.status == "complete"
        assert float(report.similarity_score) > 80
        assert report.matches[0]["submission_id"] == first["id"]

    def test_toggle_is_patchable_via_api(self, setup, instructor):
        assignment = _assignment(instructor, setup["offering"])
        r = _client(instructor).patch(
            f"/api/assignments/{assignment['id']}/",
            {"originality_check_enabled": True},
            format="json",
        )
        assert r.status_code == 200, r.content
        assert r.data["originality_check_enabled"] is True
