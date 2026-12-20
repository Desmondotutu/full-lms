"""Phase 4 tests: gradebook categories, aggregation, flags, history, report."""
import uuid
from datetime import date
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "Phase4Grade123!"


def _user(prefix, role, **extra):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=extra.pop("first_name", prefix.title()),
        last_name=extra.pop("last_name", "Tester"),
        role=role,
        is_active=True,
        **extra,
    )


def _client(user):
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user)
    return client


@pytest.fixture
def student(db):
    return _user("gstudent", "student")


@pytest.fixture
def other_student(db):
    return _user("gother", "student")


@pytest.fixture
def instructor(db):
    return _user("ginstructor", "instructor")


@pytest.fixture
def setup(db, instructor, student):
    from academic.models import (
        AcademicSession,
        Course,
        CourseOffering,
        Enrollment,
        Institution,
        Term,
    )
    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(name=f"P4G Inst {suffix}", short_name=f"P4G{suffix}")
    session = AcademicSession.objects.create(
        institution=inst, name="2026", start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31), is_current=True,
    )
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"P4G{suffix}",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 20),
        registration_open=date(2026, 8, 1), registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 10), drop_deadline=date(2026, 9, 20),
        grade_submission_deadline=date(2026, 12, 20),
    )
    course = Course.objects.create(
        institution=inst, code=f"P4G{suffix}", title="Gradebook Course", credits=3,
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01",
        instructor=instructor, status="open",
    )
    Enrollment.objects.create(
        student=student, course_offering=offering, status="active",
    )
    return {
        "course": course, "offering": offering,
        "student": student, "instructor": instructor,
    }


def _component(offering, name, max_score=100, weight=0, **extra):
    from academic.models import AssessmentComponent
    return AssessmentComponent.objects.create(
        course_offering=offering, name=name, max_score=max_score,
        weight=weight, **extra,
    )


def _entry(student, component, earned, status="graded"):
    from academic.models import ScoreEntry
    return ScoreEntry.objects.create(
        student=student, component=component,
        earned_score=Decimal(str(earned)), status=status,
        graded_at=timezone.now(),
    )


class TestGradebookAggregation:
    def test_all_aggregation_methods(self, setup):
        from academic.models import GradebookSettings
        from academic.services import gradebook_service
        offering = setup["offering"]
        student = setup["student"]
        a = _component(offering, "A", 100, 50)
        b = _component(offering, "B", 100, 30)
        c = _component(offering, "C", 50, 20)
        extra = _component(offering, "Extra", 100, 0, is_extra_credit=True)
        _entry(student, a, 80)
        _entry(student, b, 60)
        _entry(student, c, 40)
        _entry(student, extra, 60)
        settings_obj, _ = GradebookSettings.objects.get_or_create(course_offering=offering)

        expected = {
            "mean": 70.00,
            "weighted": 74.00,
            "simple_weighted": Decimal("240") / Decimal("350") * 100,
            "natural": Decimal("240") / Decimal("250") * 100,
            "extra_credit": Decimal("280") / Decimal("3"),
            "median": 70.00,
            "min": 60.00,
            "max": 80.00,
            "mode": 60.00,
        }
        for method, value in expected.items():
            settings_obj.aggregation = method
            settings_obj.save()
            result = gradebook_service.calculate_student(offering, student)
            got = float(result["total"])
            want = round(float(value), 2)
            assert abs(got - want) < 0.01, (method, got, want)

        # Missing grades are ignored; missing-status entries count as zero.
        from academic.models import ScoreEntry
        ScoreEntry.objects.filter(student=student, component=b).update(
            earned_score=Decimal("0"), status="missing",
        )
        settings_obj.aggregation = "mean"
        settings_obj.save()
        result = gradebook_service.calculate_student(offering, student)
        # (80 + 0 + 80 + 60) / 4 = 55
        assert abs(float(result["total"]) - 55.0) < 0.01

    def test_category_weight_keep_and_drop(self, setup):
        from academic.models import GradebookSettings, GradeCategory
        from academic.services import gradebook_service
        offering = setup["offering"]
        student = setup["student"]
        category = GradeCategory.objects.create(
            course_offering=offering, name="Homework",
            aggregation="weighted", weight=100, drop_lowest=1,
        )
        hw1 = _component(offering, "HW 1", 100, 30, category=category)
        hw2 = _component(offering, "HW 2", 100, 30, category=category)
        hw3 = _component(offering, "HW 3", 100, 30, category=category)
        _entry(student, hw1, 80)
        _entry(student, hw2, 60)
        _entry(student, hw3, 40)
        settings_obj, _ = GradebookSettings.objects.get_or_create(course_offering=offering)
        settings_obj.aggregation = "weighted"
        settings_obj.save()
        result = gradebook_service.calculate_student(offering, student)
        assert abs(float(result["total"]) - 70.0) < 0.01
        category_node = result["breakdown"][0]
        assert category_node["kind"] == "category"
        assert abs(float(category_node["percentage"]) - 70.0) < 0.01

        # Keep highest 1 with mean over the category.
        category.aggregation = "mean"
        category.keep_highest = 1
        category.drop_lowest = 1
        category.save()
        result = gradebook_service.calculate_student(offering, student)
        assert abs(float(result["total"]) - 80.0) < 0.01

        # aggregate_only_graded=false counts an empty component as zero.
        empty_component = _component(
            offering, "HW 4", 100, 10, category=category,
        )
        category.keep_highest = 0
        category.drop_lowest = 0
        category.aggregate_only_graded = False
        category.save()
        result = gradebook_service.calculate_student(offering, student)
        # (80 + 60 + 40 + 0) / 4 = 45
        assert abs(float(result["total"]) - 45.0) < 0.01
        assert empty_component.id

    def test_nested_categoriesand_component_total_weight(self, setup):
        from academic.models import GradeCategory
        from academic.services import gradebook_service
        offering = setup["offering"]
        student = setup["student"]
        parent = GradeCategory.objects.create(
            course_offering=offering, name="Coursework",
            aggregation="mean", weight=60,
        )
        child = GradeCategory.objects.create(
            course_offering=offering, parent=parent, name="Quizzes",
            aggregation="mean", weight=100,
        )
        exam = GradeCategory.objects.create(
            course_offering=offering, name="Exam", aggregation="mean", weight=40,
        )
        q1 = _component(offering, "Q1", 100, 50, category=child)
        q2 = _component(offering, "Q2", 100, 50, category=child)
        final = _component(offering, "Final", 100, 0, category=exam)
        _entry(student, q1, 100)
        _entry(student, q2, 50)
        _entry(student, final, 70)
        result = gradebook_service.calculate_student(offering, student)
        # Coursework = 75, Exam = 70, weighted 60/40 = 73
        assert abs(float(result["total"]) - 73.0) < 0.01
        names = [node["name"] for node in result["breakdown"]]
        assert names == ["Coursework", "Exam"]


class TestGradeFlagsAndReport:
    def _api_setup(self, setup):
        instructor = _client(setup["instructor"])
        comp = instructor.post("/api/assessment-components/", {
            "course_offering": setup["offering"].id,
            "name": "Midterm", "max_score": "100.00", "weight": "100.00",
            "order": 1,
        }, format="json")
        assert comp.status_code == 201, comp.content
        entry = instructor.post("/api/score-entries/", {
            "student": setup["student"].id, "component": comp.data["id"],
            "earned_score": "70.00", "status": "graded",
        }, format="json")
        assert entry.status_code == 201, entry.content
        return instructor, comp.data, entry.data

    def test_override_exclude_lock_and_history(self, setup):
        from academic.models import GradeHistory, ScoreEntry
        instructor, comp, entry = self._api_setup(setup)
        entry_id = entry["id"]
        override = instructor.post(
            f"/api/score-entries/{entry_id}/override/",
            {"earned_score": "85.00", "reason": "Regrade"},
            format="json",
        )
        assert override.status_code == 200, override.content
        assert override.data["earned_score"] == "85.00"
        assert override.data["raw_earned_score"] == "70.00"
        assert override.data["is_overridden"] is True
        assert override.data["override_reason"] == "Regrade"

        locked = instructor.post(
            f"/api/score-entries/{entry_id}/lock/", {}, format="json",
        )
        assert locked.status_code == 200, locked.content
        assert locked.data["is_locked"] is True
        patch = instructor.patch(
            f"/api/score-entries/{entry_id}/", {"earned_score": "50.00"},
            format="json",
        )
        assert patch.status_code == 400
        assert "locked" in str(patch.data).lower()
        blocked_override = instructor.post(
            f"/api/score-entries/{entry_id}/override/",
            {"earned_score": "90.00", "reason": "No"},
            format="json",
        )
        assert blocked_override.status_code == 400

        # Bulk scores skip locked entries.
        bulk = instructor.post("/api/score-entries/bulk_scores/", {
            "offering_id": setup["offering"].id,
            "scores": [{
                "student_id": setup["student"].id,
                "component_id": comp["id"], "earned_score": "10.00",
            }],
        }, format="json")
        assert bulk.status_code == 200, bulk.content
        assert bulk.data["locked_skipped"] == 1
        assert ScoreEntry.objects.get(pk=entry_id).earned_score == Decimal("85.00")

        unlocked = instructor.post(
            f"/api/score-entries/{entry_id}/lock/", {"locked": False},
            format="json",
        )
        assert unlocked.status_code == 200
        assert unlocked.data["is_locked"] is False

        excluded = instructor.post(
            f"/api/score-entries/{entry_id}/exclude/",
            {"excluded": True, "reason": "Excused"},
            format="json",
        )
        assert excluded.status_code == 200
        assert excluded.data["is_excluded"] is True

        actions = list(
            GradeHistory.objects.filter(
                component_id=comp["id"], student=setup["student"],
            ).values_list("action", flat=True)
        )
        for action in ("created", "overridden", "locked", "unlocked", "excluded"):
            assert action in actions, (action, actions)

        history = instructor.get(
            f"/api/grade-history/?offering_id={setup['offering'].id}",
        )
        assert history.status_code == 200
        assert len(history.data["results"]) >= 5
        student_history = _client(setup["student"]).get(
            "/api/grade-history/"
            f"?offering_id={setup['offering'].id}"
            f"&student_id={setup['instructor'].id}",
        )
        assert student_history.status_code == 200
        assert student_history.data["results"] == []

    def test_hidden_excluded_and_report_visibility(self, setup, other_student):
        from academic.models import GradebookSettings
        offering = setup["offering"]
        student = setup["student"]
        instructor = setup["instructor"]
        visible = _component(offering, "Visible", 100, 50)
        hidden = _component(offering, "Hidden", 100, 50, hidden=True)
        excluded = _component(offering, "Excluded", 100, 0)
        _entry(student, visible, 80)
        _entry(student, hidden, 100)
        excluded_entry = _entry(student, excluded, 100)
        excluded_entry.is_excluded = True
        excluded_entry.save()
        settings_obj, _ = GradebookSettings.objects.get_or_create(course_offering=offering)
        settings_obj.aggregation = "weighted"
        settings_obj.save()

        c = _client(instructor)
        staff = c.get(
            f"/api/offerings/{offering.id}/gradebook/report/"
            f"?student_id={student.id}",
        )
        assert staff.status_code == 200, staff.content
        # Hidden still counts in totals: (80 + 100) / 2 = 90.
        assert abs(staff.data["total"] - 90.0) < 0.01
        breakdown_names = [node["name"] for node in staff.data["breakdown"]]
        assert "Hidden" in breakdown_names
        assert "Excluded" in breakdown_names

        s = _client(student)
        own = s.get(f"/api/offerings/{offering.id}/gradebook/report/")
        assert own.status_code == 200, own.content
        visible_names = [node["name"] for node in own.data["breakdown"]]
        assert visible_names == ["Visible"]
        # Hidden grades still count in totals (Moodle behaviour).
        assert abs(own.data["total"] - 90.0) < 0.01
        assert "Hidden" not in str(own.data)
        assert "Excluded" not in str(own.data)

        denied = s.get(
            f"/api/offerings/{offering.id}/gradebook/report/"
            f"?student_id={other_student.id}",
        )
        assert denied.status_code == 403
        outsider = _client(other_student).get(
            f"/api/offerings/{offering.id}/gradebook/report/",
        )
        assert outsider.status_code == 403

        summary = c.get(f"/api/offerings/{offering.id}/gradebook/report/")
        assert summary.status_code == 200
        assert summary.data["students"][0]["student"] == student.id

    def test_report_letter_grade_from_course_scale(self, setup):
        from academic.models import GradePoint, GradingScale
        course = setup["course"]
        offering = setup["offering"]
        student = setup["student"]
        scale = GradingScale.objects.create(
            institution=course.institution, name="Standard", scale_type="letter",
        )
        for letter, points, low, high, order in (
            ("A", "4.00", "90.00", "100.00", 1),
            ("B", "3.00", "80.00", "89.99", 2),
            ("C", "2.00", "70.00", "79.99", 3),
        ):
            GradePoint.objects.create(
                grading_scale=scale, letter_grade=letter, grade_point=points,
                min_percentage=Decimal(low), max_percentage=Decimal(high),
                sort_order=order,
            )
        comp = _component(offering, "Midterm", 100, 100)
        _entry(student, comp, 85)

        s = _client(student)
        own = s.get(f"/api/offerings/{offering.id}/gradebook/report/")
        assert own.status_code == 200, own.content
        assert own.data["letter_grade"] is None
        assert own.data["grade_point"] is None
        assert own.data["grading_scale_name"] is None

        course.grading_scale = scale
        course.save(update_fields=["grading_scale"])

        c = _client(setup["instructor"])
        staff = c.get(
            f"/api/offerings/{offering.id}/gradebook/report/"
            f"?student_id={student.id}",
        )
        assert staff.status_code == 200, staff.content
        assert abs(staff.data["total"] - 85.0) < 0.01
        assert staff.data["letter_grade"] == "B"
        assert staff.data["grade_point"] == "3.00"
        assert staff.data["grading_scale_name"] == "Standard"

        own = s.get(f"/api/offerings/{offering.id}/gradebook/report/")
        assert own.status_code == 200, own.content
        assert own.data["letter_grade"] == "B"
        assert own.data["grade_point"] == "3.00"
        assert own.data["grading_scale_name"] == "Standard"

        summary = c.get(f"/api/offerings/{offering.id}/gradebook/report/")
        assert summary.status_code == 200
        assert summary.data["students"][0]["letter_grade"] == "B"
        assert summary.data["students"][0]["grade_point"] == "3.00"
        assert summary.data["students"][0]["grading_scale_name"] == "Standard"

    def test_report_roster_loads_course_scale_once(self, setup):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from academic.models import (
            Enrollment,
            GradebookSettings,
            GradePoint,
            GradingScale,
        )
        course = setup["course"]
        offering = setup["offering"]
        second = _user("gsecond", "student")
        Enrollment.objects.create(
            student=second, course_offering=offering, status="active",
        )
        scale = GradingScale.objects.create(
            institution=course.institution, name="Standard", scale_type="letter",
        )
        GradePoint.objects.create(
            grading_scale=scale, letter_grade="A", grade_point="4.00",
            min_percentage=Decimal("90.00"), max_percentage=Decimal("100.00"),
            sort_order=1,
        )
        GradePoint.objects.create(
            grading_scale=scale, letter_grade="B", grade_point="3.00",
            min_percentage=Decimal("80.00"), max_percentage=Decimal("89.99"),
            sort_order=2,
        )
        course.grading_scale = scale
        course.save(update_fields=["grading_scale"])
        settings_obj, _ = GradebookSettings.objects.get_or_create(
            course_offering=offering,
        )
        settings_obj.aggregation = "weighted"
        settings_obj.save()
        comp = _component(offering, "Midterm", 100, 100)
        _entry(setup["student"], comp, 95)
        _entry(second, comp, 85)

        c = _client(setup["instructor"])
        with CaptureQueriesContext(connection) as captured:
            summary = c.get(f"/api/offerings/{offering.id}/gradebook/report/")
        assert summary.status_code == 200, summary.content
        # The prefetch of grade points also names the scale table, so count
        # only the scale lookups (those that do not read grade points).
        scale_queries = [
            q["sql"] for q in captured.captured_queries
            if "academic_gradingscale" in q["sql"].lower()
            and "academic_gradepoint" not in q["sql"].lower()
        ]
        assert len(scale_queries) == 1, scale_queries
        assert summary.data["aggregation"] == "weighted"
        rows = {row["student"]: row for row in summary.data["students"]}
        assert rows[setup["student"].id]["letter_grade"] == "A"
        assert rows[setup["student"].id]["grade_point"] == "4.00"
        assert rows[setup["student"].id]["grading_scale_name"] == "Standard"
        assert rows[second.id]["letter_grade"] == "B"
        assert rows[second.id]["grade_point"] == "3.00"
        assert rows[second.id]["grading_scale_name"] == "Standard"

    def test_category_api_and_permissions(self, setup, other_student):
        from academic.models import GradebookSettings
        instructor = _client(setup["instructor"])
        course = setup["course"]
        offering = setup["offering"]
        created = instructor.post("/api/grade-categories/", {
            "course_offering": offering.id, "name": "Labs",
            "aggregation": "natural", "weight": "50.00",
        }, format="json")
        assert created.status_code == 201, created.content
        child = instructor.post("/api/grade-categories/", {
            "course_offering": offering.id, "parent": created.data["id"],
            "name": "Lab Reports", "aggregation": "mean",
        }, format="json")
        assert child.status_code == 201, child.content
        settings = instructor.post("/api/gradebook-settings/", {
            "course_offering": offering.id, "aggregation": "weighted",
        }, format="json")
        assert settings.status_code == 201, settings.content
        assert GradebookSettings.objects.filter(course_offering=offering).exists()

        student = _client(setup["student"])
        assert student.post("/api/grade-categories/", {
            "course_offering": offering.id, "name": "Mine",
        }, format="json").status_code == 403
        listing = student.get(f"/api/grade-categories/?offering_id={offering.id}")
        assert listing.status_code == 200
        assert len(listing.data["results"]) == 2
        outsider = _client(other_student)
        assert outsider.get(
            f"/api/grade-categories/?offering_id={offering.id}",
        ).status_code == 403
        assert course.id  # course accessed via offering
