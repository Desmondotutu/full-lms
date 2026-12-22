"""P1 gradebook integrity: E10/E11/E12/E14/E17/E24 + 13b + is_default.

Covers overall grade modes (weighted/points/advanced), calculated
columns (functions, validation, is_published), automatic zeros and
exemptions, post/unpost gating, hidden-item leaks, the
assignment-grades ?assignment= filter, the default grading-scale
fallback and GradePoint is_passing round-trip.
"""
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"


def _user(prefix, role):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password="testpass123",
        first_name=prefix.title(), last_name="Tester",
        role=role, is_active=True,
    )


def _client(user):
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user)
    return client


@pytest.fixture
def setup(db):
    from academic.models import (
        AcademicSession, Course, CourseOffering, Enrollment, Institution, Term,
    )
    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(
        name=f"P1G Inst {suffix}", short_name=f"P1G{suffix}")
    session = AcademicSession.objects.create(
        institution=inst, name="2026", start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31), is_current=True)
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"P1G{suffix}",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 20),
        registration_open=date(2026, 8, 1), registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 10), drop_deadline=date(2026, 9, 20),
        grade_submission_deadline=date(2026, 12, 20))
    course = Course.objects.create(
        institution=inst, code=f"P1G{suffix}", title="Gradebook", credits=3)
    instructor = _user("p1instructor", "instructor")
    student = _user("p1student", "student")
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01",
        instructor=instructor, status="open")
    Enrollment.objects.create(
        student=student, course_offering=offering, status="active")
    return {"institution": inst, "course": course, "offering": offering,
            "instructor": instructor, "student": student}


def _component(offering, name, max_score=100, weight=0, **extra):
    from academic.models import AssessmentComponent
    return AssessmentComponent.objects.create(
        course_offering=offering, name=name,
        max_score=Decimal(str(max_score)), weight=Decimal(str(weight)),
        **extra)


def _entry(student, component, earned, status="graded", **extra):
    from academic.models import ScoreEntry
    return ScoreEntry.objects.create(
        student=student, component=component,
        earned_score=Decimal(str(earned)) if earned is not None else None,
        status=status, graded_at=timezone.now(), **extra)


# ── Formula engine (E12) ─────────────────────────────────────────────

class TestFormulaEngine:
    def test_aggregate_functions(self):
        from academic.services.gradebook_formula import safe_eval
        values = {"A": 0.8, "B": 0.6, "C": 1.0}
        assert safe_eval("AVG([A], [B], [C])", values) == pytest.approx(0.8)
        assert safe_eval("MIN([A], [B])", values) == 0.6
        assert safe_eval("MAX([A], [B])", values) == 0.8
        assert safe_eval("SUM([A], [B])", values) == pytest.approx(1.4)
        assert safe_eval("avg([A], [B]) * 0.5", values) == pytest.approx(0.35)

    def test_division_of_references_accepted(self):
        from academic.services.gradebook_formula import (
            safe_eval, validate_formula)
        assert validate_formula("[A] / [B]", {"A", "B"}) == ["A", "B"]
        assert safe_eval("[A] / [B]", {"A": 0.8, "B": 0.4}) == pytest.approx(2.0)

    def test_unknown_names_and_functions_rejected(self):
        from academic.services.gradebook_formula import (
            safe_eval, validate_formula)
        with pytest.raises(ValidationError):
            validate_formula("[Nope] + 1", {"A"})
        with pytest.raises(ValidationError):
            validate_formula("{999} + 1", {"A"})
        with pytest.raises(ValidationError):
            validate_formula("SQRT([A])", {"A"})
        with pytest.raises(ValidationError):
            validate_formula("AVG + [A]", {"A"})
        with pytest.raises(ValidationError):
            safe_eval("[A] + [B]", {"A": 1})  # no silent 0 for B


# ── Overall grade modes (E11) ────────────────────────────────────────

class TestOverallGradeModes:
    def _setup_scores(self, setup):
        offering, student = setup["offering"], setup["student"]
        midterm = _component(offering, "Midterm", 100, 40)
        final = _component(offering, "Final", 50, 60)
        _entry(student, midterm, 80)   # 80%
        _entry(student, final, 25)     # 50%
        return midterm, final

    def test_points_mode_read_from_offering(self, setup):
        from academic.models.gradebook import GradeCalculator
        from academic.services import gradebook_service
        self._setup_scores(setup)
        offering, student = setup["offering"], setup["student"]
        # Weighted: (80*40 + 50*60)/100 = 62
        result = gradebook_service.calculate_student(offering, student)
        assert result["overall_grade_mode"] == "weighted"
        assert result["total"] == Decimal("62.00")
        offering.overall_grade_mode = "points"
        offering.save(update_fields=["overall_grade_mode"])
        # Points: (80+25)/(100+50) = 70
        result = gradebook_service.calculate_student(offering, student)
        assert result["total"] == Decimal("70.00")
        assert result["points_earned"] == Decimal("105.00")
        assert result["points_possible"] == Decimal("150.00")
        calc = GradeCalculator.from_scores_for_student(offering.id, student.id)
        assert calc["mode"] == "points"
        assert calc["total"] == Decimal("70.00")

    def test_advanced_formula_over_items_and_categories(self, setup):
        from academic.models import GradeCategory
        from academic.services import gradebook_service
        offering, student = setup["offering"], setup["student"]
        category = GradeCategory.objects.create(
            course_offering=offering, name="Homework",
            aggregation="mean", weight=100)
        hw1 = _component(offering, "HW1", 100, 0, category=category)
        hw2 = _component(offering, "HW2", 100, 0, category=category)
        final = _component(offering, "Final", 100, 0)
        _entry(student, hw1, 100)
        _entry(student, hw2, 60)    # Homework category = 80%
        _entry(student, final, 50)
        offering.overall_grade_mode = "advanced"
        offering.overall_grade_formula = "[Homework] * 0.4 + [Final] * 0.6"
        offering.full_clean()
        offering.save()
        result = gradebook_service.calculate_student(offering, student)
        assert result["total"] == Decimal("62.00")  # .8*.4 + .5*.6
        assert result["formula_error"] is None

    def test_advanced_formula_unknown_ref_rejected_on_save(self, setup):
        offering = setup["offering"]
        _component(offering, "Midterm", 100, 100)
        offering.overall_grade_mode = "advanced"
        offering.overall_grade_formula = "[Ghost] * 0.5"
        with pytest.raises(ValidationError):
            offering.full_clean()
        # Via the gradebook settings API too.
        client = _client(setup["instructor"])
        response = client.post("/api/gradebook-settings/", {
            "course_offering": offering.id,
            "overall_grade_mode": "advanced",
            "overall_grade_formula": "[Ghost] * 0.5",
        }, format="json")
        assert response.status_code == 400, response.content
        response = client.post("/api/gradebook-settings/", {
            "course_offering": offering.id,
            "overall_grade_mode": "advanced",
            "overall_grade_formula": "[Midterm] * 0.5 + AVG([Midterm]) * 0.5",
        }, format="json")
        assert response.status_code == 201, response.content
        assert response.data["overall_grade_mode"] == "advanced"
        offering.refresh_from_db()
        assert offering.overall_grade_mode == "advanced"


# ── Calculated columns (E12) ─────────────────────────────────────────

class TestCalculationColumns:
    def test_published_counts_unpublished_excluded_and_hidden(self, setup):
        from academic.models import CalculationColumn
        from academic.services import gradebook_service
        offering, student = setup["offering"], setup["student"]
        quiz = _component(offering, "Quiz", 100, 50)
        exam = _component(offering, "Exam", 100, 50)
        _entry(student, quiz, 100)
        _entry(student, exam, 0)
        column = CalculationColumn.objects.create(
            offering=offering, name="Best", formula="MAX([Quiz], [Exam])",
            is_published=False, weight=Decimal("100"))
        # Unpublished: value computed for staff, excluded from total.
        result = gradebook_service.calculate_student(offering, student)
        info = result["calculation_columns"][0]
        assert info["value"] == pytest.approx(1.0)
        assert info["percentage"] == Decimal("100.00")
        assert result["total"] == Decimal("50.00")
        report = gradebook_service.report_for_student(offering, student)
        assert report["calculation_columns"] == []
        assert "Best" not in [n["name"] for n in report["breakdown"]]
        # Published with weight 100: (100*50 + 0*50 + 100*100)/200 = 75
        column.is_published = True
        column.save(update_fields=["is_published"])
        result = gradebook_service.calculate_student(offering, student)
        assert result["total"] == Decimal("75.00")
        report = gradebook_service.report_for_student(offering, student)
        assert report["total"] == Decimal("75.00")
        assert report["calculation_columns"][0]["name"] == "Best"
        assert "Best" in [n["name"] for n in report["breakdown"]]

    def test_validation_unknown_and_id_refs(self, setup):
        from academic.models import CalculationColumn
        offering, student = setup["offering"], setup["student"]
        quiz = _component(offering, "Quiz", 10, 50)
        _component(offering, "Exam", 10, 50)
        _entry(student, quiz, 8)
        bad = CalculationColumn(
            offering=offering, name="Bad", formula="[Ghost] + 1")
        with pytest.raises(ValidationError):
            bad.clean()
        bad_id = CalculationColumn(
            offering=offering, name="BadId", formula="{99999} + 1")
        with pytest.raises(ValidationError):
            bad_id.clean()
        by_id = CalculationColumn.objects.create(
            offering=offering, name="ById",
            formula="{" + str(quiz.id) + "} / [Exam] + AVG([Quiz])")
        # {id} resolves to Quiz ratio 0.8; Exam empty = explicit 0 would
        # divide by zero, so use a resolvable formula for compute:
        by_id.formula = "{" + str(quiz.id) + "} * 0.5 + AVG([Quiz], [Exam])"
        by_id.clean()
        by_id.save()
        assert by_id.compute_for_student(student) == pytest.approx(0.4 + 0.4)
        division = CalculationColumn(
            offering=offering, name="Div", formula="[Quiz] / [Exam]")
        division.clean()  # accepted at validation time


# ── Automatic zeros + exemptions (E14/E24) ───────────────────────────

class TestAutomaticZeros:
    def test_past_due_unsubmitted_materialises_and_counts(self, setup):
        from academic.models import GradebookSettings, ScoreEntry
        from academic.services import gradebook_service
        offering, student = setup["offering"], setup["student"]
        past = timezone.now() - timedelta(days=1)
        done = _component(offering, "Done", 100, 50, due_at=past)
        missed = _component(offering, "Missed", 100, 50, due_at=past)
        future = _component(
            offering, "Future", 100, 0,
            due_at=timezone.now() + timedelta(days=7))
        _entry(student, done, 80)
        # Toggle off: missed item is empty and ignored.
        result = gradebook_service.calculate_student(offering, student)
        assert result["total"] == Decimal("80.00")
        assert not ScoreEntry.objects.filter(
            student=student, component=missed).exists()
        GradebookSettings.objects.update_or_create(
            course_offering=offering, defaults={"auto_zero_enabled": True})
        result = gradebook_service.calculate_student(offering, student)
        assert result["total"] == Decimal("40.00")  # (80 + 0) / 2
        entry = ScoreEntry.objects.get(student=student, component=missed)
        assert entry.status == "missing"
        assert entry.earned_score == Decimal("0.00")
        assert not ScoreEntry.objects.filter(
            student=student, component=future).exists()

    def test_exempt_never_auto_zeroed_and_exempt_endpoint(self, setup):
        from academic.models import GradebookSettings, ScoreEntry
        from academic.services import gradebook_service
        offering, student = setup["offering"], setup["student"]
        past = timezone.now() - timedelta(days=1)
        comp = _component(offering, "Essay", 100, 100, due_at=past)
        entry = _entry(student, comp, None, status="exempt")
        GradebookSettings.objects.update_or_create(
            course_offering=offering, defaults={"auto_zero_enabled": True})
        gradebook_service.apply_automatic_zeros(offering, student)
        entry.refresh_from_db()
        assert entry.status == "exempt"
        result = gradebook_service.calculate_student(offering, student)
        assert result["counted"] == 0
        # Clear + set via API.
        client = _client(setup["instructor"])
        response = client.post(
            f"/api/score-entries/{entry.id}/exempt/",
            {"exempt": False}, format="json")
        assert response.status_code == 200, response.content
        assert response.data["status"] == "pending"
        response = client.post(
            f"/api/score-entries/{entry.id}/exempt/",
            {"exempt": True}, format="json")
        assert response.data["status"] == "exempt"
        assert ScoreEntry.objects.get(pk=entry.id).status == "exempt"

    def test_csv_exempt_round_trip(self, setup):
        from academic.models import ScoreEntry
        from academic.services.gradebook_csv_service import (
            apply_gradebook_csv, diff_gradebook_csv, export_gradebook_csv)
        offering, student = setup["offering"], setup["student"]
        comp = _component(offering, "Essay", 100, 100)
        _entry(student, comp, None, status="exempt")
        exported = export_gradebook_csv(offering=offering)
        assert "exempt" in exported
        # Importing an excused marker sets the status.
        csv_text = (
            "student_id,email,student_name,"
            f"Essay (max 100.00) [id={comp.id}]\n"
            f"{student.id},{student.email},Tester,excused\n"
        )
        diff = diff_gradebook_csv(offering=offering, csv_text=csv_text)
        assert len(diff.cells) == 1
        assert diff.cells[0].new_score == "excused"
        result = apply_gradebook_csv(
            offering=offering,
            cells=[{"student_id": student.id, "component_id": comp.id,
                    "earned_score": "excused"}],
            actor=setup["instructor"])
        assert result.applied == 1
        assert ScoreEntry.objects.get(
            student=student, component=comp).status == "excused"


# ── Post grades + hidden leaks (E17/E10) ─────────────────────────────

class TestPostGradesAndHidden:
    def _setup_grades(self, setup):
        from academic.models import GradeCategory
        offering, student = setup["offering"], setup["student"]
        visible = _component(offering, "Visible", 100, 50)
        hidden = _component(offering, "Hidden", 100, 50, hidden=True)
        secret_cat = GradeCategory.objects.create(
            course_offering=offering, name="SecretCat", hidden=True)
        in_secret = _component(
            offering, "InSecret", 100, 0, category=secret_cat)
        entries = {
            "visible": _entry(student, visible, 80),
            "hidden": _entry(student, hidden, 100),
            "secret": _entry(student, in_secret, 100),
        }
        return visible, hidden, in_secret, entries

    def test_unpost_gates_report_grid_and_list(self, setup):
        offering, student = setup["offering"], setup["student"]
        visible, _hidden, _secret, entries = self._setup_grades(setup)
        instructor = _client(setup["instructor"])
        student_client = _client(student)
        # Unpost the visible grade.
        response = instructor.post(
            f"/api/score-entries/{entries['visible'].id}/unpost/",
            {}, format="json")
        assert response.status_code == 200, response.content
        assert response.data["is_posted"] is False
        # Report: grade gone, total excludes it (hidden still counts).
        report = student_client.get(
            f"/api/offerings/{offering.id}/gradebook/report/")
        assert report.status_code == 200, report.content
        names = [n["name"] for n in report.data["breakdown"]]
        assert "Visible" not in names
        assert "Hidden" not in names
        assert "InSecret" not in names
        assert "SecretCat" not in str(report.data)
        # Grid: hidden components absent, unposted score blank.
        grid = student_client.get(
            f"/api/score-entries/scoring_grid/?offering_id={offering.id}")
        assert grid.status_code == 200, grid.content
        comp_names = [c["name"] for c in grid.data["components"]]
        assert comp_names == ["Visible"]
        assert grid.data["students"][0]["scores"][0]["earned_score"] is None
        # List APIs: no hidden/unposted leakage.
        comps = student_client.get(
            f"/api/assessment-components/?offering_id={offering.id}")
        assert [c["name"] for c in comps.data["results"]] == ["Visible"]
        scores = student_client.get(
            f"/api/score-entries/?offering_id={offering.id}")
        assert scores.data["results"] == []
        cats = student_client.get(
            f"/api/grade-categories/?offering_id={offering.id}")
        assert cats.data["results"] == []
        # Staff view unaffected.
        staff_grid = instructor.get(
            f"/api/score-entries/scoring_grid/?offering_id={offering.id}")
        staff_names = [c["name"] for c in staff_grid.data["components"]]
        assert set(staff_names) == {"Visible", "Hidden", "InSecret"}
        # Bulk post the column restores student visibility.
        response = instructor.post("/api/score-entries/bulk_post/", {
            "component_id": visible.id, "posted": True,
        }, format="json")
        assert response.status_code == 200, response.content
        assert response.data["changed"] == 1
        scores = student_client.get(
            f"/api/score-entries/?offering_id={offering.id}")
        assert len(scores.data["results"]) == 1
        assert scores.data["results"][0]["earned_score"] == "80.00"
        # Bulk unpost hides again.
        instructor.post("/api/score-entries/bulk_post/", {
            "component_id": visible.id, "posted": False,
        }, format="json")
        scores = student_client.get(
            f"/api/score-entries/?offering_id={offering.id}")
        assert scores.data["results"] == []
        # Single post endpoint.
        response = instructor.post(
            f"/api/score-entries/{entries['visible'].id}/post/",
            {}, format="json")
        assert response.data["is_posted"] is True


# ── 13b + is_default fallback + is_passing ───────────────────────────

class TestAssignmentFilterAndScaleFallback:
    def test_assignment_grades_filter(self, setup):
        from academic.models import Assignment, AssignmentGrade, AssignmentSubmission
        offering = setup["offering"]
        student = setup["student"]
        a1 = Assignment.objects.create(offering=offering, title="A1")
        a2 = Assignment.objects.create(offering=offering, title="A2")
        for assignment in (a1, a2):
            submission = AssignmentSubmission.objects.create(
                assignment=assignment, student=student, status="submitted")
            AssignmentGrade.objects.create(
                assignment=assignment, submission=submission,
                student=student, raw_grade=Decimal("80"),
                final_grade=Decimal("80"))
        client = _client(setup["instructor"])
        response = client.get(f"/api/assignment-grades/?assignment={a1.id}")
        assert response.status_code == 200, response.content
        rows = response.data["results"]
        assert len(rows) == 1
        assert rows[0]["assignment"] == a1.id

    def test_default_scale_fallback(self, setup):
        from academic.models import GradePoint, GradingScale
        from academic.services import gradebook_service
        offering, student = setup["offering"], setup["student"]
        comp = _component(offering, "Midterm", 100, 100)
        _entry(student, comp, 85)
        # No scale anywhere: no letter grade.
        result = gradebook_service.calculate_student(offering, student)
        assert result["letter_grade"] is None
        scale = GradingScale.objects.create(
            institution=setup["institution"], name="Default Scale",
            scale_type="letter", is_default=True)
        GradePoint.objects.create(
            grading_scale=scale, letter_grade="B",
            grade_point=Decimal("3.00"), min_percentage=Decimal("80"),
            max_percentage=Decimal("100"), sort_order=1)
        # Course has no scale attached: is_default fallback applies.
        result = gradebook_service.calculate_student(offering, student)
        assert result["letter_grade"] == "B"
        assert result["grading_scale_name"] == "Default Scale"

    def test_grade_point_is_passing_round_trip(self, setup):
        from academic.models import GradePoint, GradingScale
        scale = GradingScale.objects.create(
            institution=setup["institution"], name="Letter",
            scale_type="letter")
        client = _client(setup["instructor"])
        # GradePoint writes need COURSE_EDIT; instructor may not hold it,
        # so exercise the serializer directly as the admin UI does.
        from academic.api.gradebook_serializers import GradePointSerializer
        serializer = GradePointSerializer(data={
            "grading_scale": scale.id, "letter_grade": "F",
            "grade_point": "0.00", "min_percentage": "0.00",
            "max_percentage": "49.99", "is_passing": False, "sort_order": 9,
        })
        assert serializer.is_valid(), serializer.errors
        point = serializer.save()
        assert point.is_passing is False
        assert GradePointSerializer(point).data["is_passing"] is False
        update = GradePointSerializer(
            point, data={"is_passing": True}, partial=True)
        assert update.is_valid(), update.errors
        assert update.save().is_passing is True
        assert GradePoint.objects.get(pk=point.id).is_passing is True
        assert client is not None
