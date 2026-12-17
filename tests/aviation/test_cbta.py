"""
Sprint 9 (Part III §3.2) — Competency-Based Training & Assessment (CBTA).

Blueprint acceptance criteria under test:

1. Framework import — EASA Area 100 KSA as the reference model, versioned
   (an import supersedes the previous active version, never edits it).
2. Instructor grades a session against observable behaviours — with the
   authority rule (instruction roles only; a student can never grade) and
   the event anchor rule (a grade is always about a logged event).
3. The dashboard aggregates per-competency progress; the report exports
   with grading scale and progression status.
"""

import uuid

import pytest
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "AviationTest123!"

API = "/api/aviation"


def _user(prefix, role, **extra):
    return CustomUser.objects.create_user(
        email=f"{prefix}_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=extra.pop("first_name", prefix.title()),
        last_name=extra.pop("last_name", "Tester"),
        role=role,
        is_active=True,
        **extra,
    )


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


@pytest.fixture
def institution(db):
    from academic.models.institution import Institution

    return Institution.objects.create(
        name=f"CBTA Academy {uuid.uuid4().hex[:6]}",
        short_name=f"CB{uuid.uuid4().hex[:4]}",
    )


@pytest.fixture
def student(db):
    return _user("cbstudent", "student")


@pytest.fixture
def other_student(db):
    return _user("cbother", "student")


@pytest.fixture
def instructor(db):
    return _user("cbinstr", "instructor")


@pytest.fixture
def coordinator(db):
    return _user("cbcoord", "training_coordinator", is_staff=True)


@pytest.fixture
def framework(db, institution, coordinator):
    from aviation.services.cbta import import_easa_100ksa

    return import_easa_100ksa(institution=institution, actor=coordinator)


@pytest.fixture
def c172(db, institution):
    from aviation.models import AircraftType

    return AircraftType.objects.create(
        institution=institution,
        code="C172",
    )


def _log_entry(db, student, c172, minutes=60):
    from django.utils import timezone as tz

    from aviation.models import FlightLogEntry

    return FlightLogEntry.objects.create(
        student=student,
        aircraft_type=c172,
        kind="flight",
        date=tz.localdate(),
        duration_minutes=minutes,
    )


def _ob(framework, code="APP.1a"):
    from aviation.models import ObservableBehaviour

    return ObservableBehaviour.objects.get(competency__framework=framework, code=code)


def _level(db, institution, value=4):
    from aviation.models import CompetencyScaleLevel

    return CompetencyScaleLevel.objects.get(
        scale__institution=institution, scale__is_default=True, value=value
    )


# ---------------------------------------------------------------------------
# Framework import & versioning
# ---------------------------------------------------------------------------


class TestFrameworkImport:
    def test_import_seeds_reference_framework(self, coordinator, institution):
        from aviation.models import ObservableBehaviour

        r = _client(coordinator).post(
            f"{API}/competency-frameworks/import_easa_100ksa/",
            {"institution": institution.id},
            format="json",
        )
        assert r.status_code == 201, r.content
        assert r.data["code"] == "EASA-100KSA"
        assert r.data["version"] == 1
        assert r.data["is_active"] is True
        # The reference content really is there: 10 competencies, OBs under them.
        assert len(r.data["competencies"]) == 10
        assert (
            ObservableBehaviour.objects.filter(competency__framework_id=r.data["id"]).count() >= 20
        )
        codes = {c["code"] for c in r.data["competencies"]}
        assert {"APP", "COM", "WLM", "SAW", "PSD"} <= codes

    def test_reimport_supersedes_with_new_version(self, coordinator, institution, framework):
        from aviation.models import CompetencyFramework

        r = _client(coordinator).post(
            f"{API}/competency-frameworks/import_easa_100ksa/",
            {"institution": institution.id},
            format="json",
        )
        assert r.status_code == 201, r.content
        assert r.data["version"] == framework.version + 1
        framework.refresh_from_db()
        assert framework.is_active is False
        # Still exactly one active version per code.
        assert (
            CompetencyFramework.objects.filter(
                institution=institution, code="EASA-100KSA", is_active=True
            ).count()
            == 1
        )

    def test_student_cannot_import(self, student, institution):
        r = _client(student).post(
            f"{API}/competency-frameworks/import_easa_100ksa/",
            {"institution": institution.id},
            format="json",
        )
        assert r.status_code == 403, r.content


# ---------------------------------------------------------------------------
# Point-of-grading rules
# ---------------------------------------------------------------------------


class TestAssessmentGrading:
    def test_instructor_grades_ob_against_log_entry(self, instructor, student, framework, c172):
        entry = _log_entry(None, student, c172)
        r = _client(instructor).post(
            f"{API}/competency-assessments/",
            {
                "student": student.id,
                "observable_behaviour": _ob(framework).id,
                "level": _level(None, framework.institution, 4).id,
                "flight_log": entry.id,
                "comment": "Crisp checklist discipline.",
            },
            format="json",
        )
        assert r.status_code == 201, r.content
        assert r.data["instructor"] == instructor.id
        assert r.data["level_value"] == 4

    def test_student_cannot_grade(self, student, other_student, framework):
        r = _client(student).post(
            f"{API}/competency-assessments/",
            {
                "student": other_student.id,
                "observable_behaviour": _ob(framework).id,
                "level": _level(None, framework.institution, 3).id,
                "training_check_id": None,
                "flight_log": None,
            },
            format="json",
        )
        assert r.status_code == 403, r.content

    def test_grade_without_event_anchor_rejected(self, instructor, student, framework):
        r = _client(instructor).post(
            f"{API}/competency-assessments/",
            {
                "student": student.id,
                "observable_behaviour": _ob(framework).id,
                "level": _level(None, framework.institution, 3).id,
            },
            format="json",
        )
        assert r.status_code == 400
        assert "anchored" in str(r.content)

    def test_level_from_foreign_scale_rejected(self, instructor, student, framework, institution):
        from aviation.models import CompetencyScale, CompetencyScaleLevel

        foreign_scale = CompetencyScale.objects.create(
            institution=institution,
            code="OTHER",
            title="Other scale",
        )
        foreign_level = CompetencyScaleLevel.objects.create(
            scale=foreign_scale,
            value=3,
            label="OK",
        )
        r = _client(instructor).post(
            f"{API}/competency-assessments/",
            {
                "student": student.id,
                "observable_behaviour": _ob(framework).id,
                "level": foreign_level.id,
                "training_check": None,
                "flight_log": None,
            },
            format="json",
        )
        assert r.status_code in (400, 403)

    def test_student_reads_own_grades_only(
        self, instructor, student, other_student, framework, c172
    ):
        entry = _log_entry(None, student, c172)
        _client(instructor).post(
            f"{API}/competency-assessments/",
            {
                "student": student.id,
                "observable_behaviour": _ob(framework).id,
                "level": _level(None, framework.institution, 3).id,
                "flight_log": entry.id,
            },
            format="json",
        )
        r = _client(student).get(f"{API}/competency-assessments/")
        assert r.status_code == 200
        assert all(row["student"] == student.id for row in r.data["results"])
        r2 = _client(other_student).get(f"{API}/competency-assessments/")
        assert r2.data["count"] == 0


# ---------------------------------------------------------------------------
# Dashboard + report
# ---------------------------------------------------------------------------


class TestProgressAndReport:
    def _grade_two_obs(self, instructor, student, framework, c172):
        entry = _log_entry(None, student, c172)
        for code, value in (("APP.1a", 4), ("COM.1a", 2)):
            _client(instructor).post(
                f"{API}/competency-assessments/",
                {
                    "student": student.id,
                    "observable_behaviour": _ob(framework, code).id,
                    "level": _level(None, framework.institution, value).id,
                    "flight_log": entry.id,
                },
                format="json",
            )

    def test_progress_dashboard_aggregates(self, coordinator, instructor, student, framework, c172):
        self._grade_two_obs(instructor, student, framework, c172)
        r = _client(coordinator).get(
            f"{API}/competency-frameworks/{framework.id}/progress/?student={student.id}"
        )
        assert r.status_code == 200, r.content
        body = r.data
        assert body["behaviours_observed"] == 2
        assert body["framework_average"] == 3.0
        assert body["meets_standard"] is True  # >= 3.0
        by_code = {c["competency"]["code"]: c for c in body["competencies"]}
        assert by_code["APP"]["average_level"] == 4.0
        assert by_code["COM"]["average_level"] == 2.0
        assert by_code["COM"]["meets_standard"] is False

    def test_progress_denied_for_other_student(self, other_student, student, framework):
        r = _client(other_student).get(
            f"{API}/competency-frameworks/{framework.id}/progress/?student={student.id}"
        )
        assert r.status_code == 403, r.content

    def test_report_includes_scale_and_progression(
        self, coordinator, instructor, student, framework, c172
    ):
        self._grade_two_obs(instructor, student, framework, c172)
        r = _client(coordinator).get(
            f"{API}/competency-frameworks/{framework.id}/report/?student={student.id}"
        )
        assert r.status_code == 200, r.content
        body = r.data
        assert body["student"]["id"] == student.id
        assert body["grading_scale"]["code"] == "KSA5"
        assert len(body["grading_scale"]["levels"]) == 5
        assert body["progression_status"]["framework_average"] == 3.0
        assert body["progression_status"]["meets_standard"] is True

    def test_ungraded_behaviours_are_null_not_zero(self, coordinator, student, framework):
        r = _client(coordinator).get(
            f"{API}/competency-frameworks/{framework.id}/progress/?student={student.id}"
        )
        body = r.data
        assert body["behaviours_observed"] == 0
        assert body["framework_average"] is None
        assert body["meets_standard"] is None
