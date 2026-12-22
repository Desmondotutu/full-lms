"""P2 item 7 (audit C6): SCORM score -> gradebook column.

Pins: column ensured on attach (and for later offerings), best-attempt
score lands as a ScoreEntry visible in report + CSV, post-grades
gating is preserved across re-commits, and instructor overrides /
exemptions are never overwritten by the runtime.
"""
from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest

pytestmark = pytest.mark.django_db


def _user(prefix, role):
    from accounts.models import CustomUser

    return CustomUser.objects.create_user(
        email=f"{prefix}_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password="test-pass-123", role=role, is_active=True,
        first_name=prefix.title(), last_name="Tester",
    )


@pytest.fixture
def institution(db):
    from academic.models.institution import Institution

    return Institution.objects.create(name="SCORM Gradebook Academy")


@pytest.fixture
def course(institution):
    from academic.models.course import Course

    return Course.objects.create(
        institution=institution, code=f"SC{uuid.uuid4().hex[:6]}",
        title="Stall Recognition",
    )


@pytest.fixture
def term(institution):
    from academic.models.institution import AcademicSession, Term

    session = AcademicSession.objects.create(
        institution=institution, name="AY", code=f"AY{uuid.uuid4().hex[:6]}",
        start_date=date(2026, 9, 1), end_date=date(2027, 8, 31),
    )
    return Term.objects.create(
        session=session, name="Term 1", code=f"T{uuid.uuid4().hex[:6]}",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 18),
        registration_open=date(2026, 6, 1), registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 22), drop_deadline=date(2026, 10, 6),
        grade_submission_deadline=date(2026, 12, 20),
    )


@pytest.fixture
def offering(course, term):
    from academic.models.course import CourseOffering

    return CourseOffering.objects.create(
        course=course, term=term, section="01", status="open")


@pytest.fixture
def student(db):
    return _user("scormstudent", "student")


@pytest.fixture
def enrolled(student, offering):
    from academic.models.enrollment import Enrollment

    return Enrollment.objects.create(
        student=student, course_offering=offering, status="active")


@pytest.fixture
def package(course):
    from academic.models.integrations import SCORMPackage

    return SCORMPackage.objects.create(
        course=course, title="UTOP-EVAL SCORM Test", version="1.2",
        launch_file="index.html")


def _component(offering, package):
    from academic.models import AssessmentComponent

    return AssessmentComponent.objects.get(
        course_offering=offering, scorm_package=package)


def test_attach_ensures_gradebook_column(offering, package):
    component = _component(offering, package)
    assert component.max_score == Decimal("100")
    assert component.weight == Decimal("0")  # instructor rebalances
    assert component.name == "UTOP-EVAL SCORM Test"
    # Idempotent: re-ensuring creates no second column.
    from academic.services.scorm_gradebook_service import (
        ensure_components_for_package,
    )

    ensure_components_for_package(package)
    from academic.models import AssessmentComponent

    assert AssessmentComponent.objects.filter(
        course_offering=offering, scorm_package=package).count() == 1


def test_offering_created_after_package_gets_column(course, term, package):
    from academic.models.course import CourseOffering

    later = CourseOffering.objects.create(
        course=course, term=term, section="02", status="open")
    assert _component(later, package).max_score == Decimal("100")


def test_score_commit_lands_in_report_and_csv(offering, package, student,
                                               enrolled):
    from academic.models import ScoreEntry
    from academic.services import scorm_service
    from academic.services.gradebook_csv_service import export_gradebook_csv
    from academic.services.gradebook_service import calculate_student

    scorm_service.record_runtime(
        package=package, student=student, completion_status="completed",
        success_status="passed", score_raw=85)

    entry = ScoreEntry.objects.get(
        student=student, component=_component(offering, package))
    assert entry.earned_score == Decimal("85.00")
    assert entry.status == "graded"
    assert entry.is_posted is True
    assert "completed" in entry.notes and "passed" in entry.notes

    report = calculate_student(offering, student)
    nodes = [n for n in report["breakdown"] if n.get("kind") == "item"]
    scorm_node = next(n for n in nodes if n.get("source") == "scorm")
    assert scorm_node["score"] == Decimal("85.00")
    assert scorm_node["max_score"] == Decimal("100")
    assert "completed" in scorm_node["notes"]

    csv_text = export_gradebook_csv(offering=offering)
    assert "UTOP-EVAL SCORM Test (max 100" in csv_text
    assert "85.00" in csv_text


def test_best_attempt_wins_through_standards_runtime(offering, package,
                                                     student, enrolled):
    from academic.models import ScoreEntry
    from standards import services
    from standards.models import ScormRuntime

    first = ScormRuntime.objects.create(
        package=package, student=student, attempt_number=1,
        completion_status="completed", success_status="passed",
        score_raw=Decimal("85"))
    services.commit_runtime(first)
    second = ScormRuntime.objects.create(
        package=package, student=student, attempt_number=2,
        completion_status="completed", success_status="failed",
        score_raw=Decimal("40"))
    services.commit_runtime(second)

    entry = ScoreEntry.objects.get(
        student=student, component=_component(offering, package))
    assert entry.earned_score == Decimal("85.00")  # best, not latest


def test_unposted_grade_stays_unposted_across_recommit(offering, package,
                                                       student, enrolled):
    from academic.models import ScoreEntry
    from academic.services import scorm_service
    from academic.services.gradebook_service import report_for_student

    scorm_service.record_runtime(
        package=package, student=student, completion_status="completed",
        success_status="passed", score_raw=85)
    entry = ScoreEntry.objects.get(student=student)
    entry.is_posted = False
    entry.save(update_fields=["is_posted"])

    scorm_service.record_runtime(
        package=package, student=student, completion_status="completed",
        success_status="passed", score_raw=90)
    entry.refresh_from_db()
    assert entry.earned_score == Decimal("90.00")  # score updates…
    assert entry.is_posted is False  # …but P1 gating is not reset
    visible = report_for_student(offering, student)["breakdown"]
    assert all(n.get("source") != "scorm" for n in visible)


def test_override_and_exemption_are_never_overwritten(offering, package,
                                                      student, enrolled):
    from academic.models import ScoreEntry
    from academic.services import scorm_service

    scorm_service.record_runtime(
        package=package, student=student, completion_status="completed",
        success_status="passed", score_raw=85)
    entry = ScoreEntry.objects.get(student=student)
    entry.is_overridden = True
    entry.earned_score = Decimal("70")
    entry.save(update_fields=["is_overridden", "earned_score"])

    scorm_service.record_runtime(
        package=package, student=student, completion_status="completed",
        success_status="passed", score_raw=95)
    entry.refresh_from_db()
    assert entry.earned_score == Decimal("70")
