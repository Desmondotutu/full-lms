"""Phase 2 tests: quiz slots, pages, review matrix, overdue, regrade, reports."""
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone
from rest_framework.test import APIClient

from academic.models import (
    AcademicSession,
    Course,
    CourseOffering,
    Institution,
    Term,
)
from accounts.models.custom_user import CustomUser
from assessment.models import (
    Assessment,
    AssessmentAccessRule,
    AssessmentAttempt,
    AssessmentFeedbackBand,
    AssessmentOverride,
    AssessmentSection,
    AssessmentSlot,
    ObjectiveAnswerKey,
    Question,
    QuestionBankEntry,
    QuestionCategory,
    QuestionSetReference,
    QuestionVersion,
)
from assessment.services import quiz_delivery_service

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "Phase2Test123!"

pytestmark = pytest.mark.django_db


def _user(prefix, role):
    return CustomUser.objects.create_user(
        email=f"{prefix}_{uuid.uuid4().hex[:8]}@aviatolms.com",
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


def _make_question(qtype="mcq_single", *, points="10.00", key=None, content=None):
    q = Question.objects.create(
        title=f"{qtype}-{uuid.uuid4().hex[:5]}", question_type=qtype,
        status="published",
    )
    v = QuestionVersion.objects.create(
        question=q, version_number=1, points=Decimal(points),
        content=content or {
            "stem": "Pick A",
            "options": [{"id": "a", "text": "A"}, {"id": "b", "text": "B"}],
        },
    )
    if key is not None:
        ObjectiveAnswerKey.objects.create(question_version=v, correct_answer=key)
    return q, v


@pytest.fixture
def quiz_env(db):
    instructor = _user("p2inst", "instructor")
    student = _user("p2student", "student")
    suffix = uuid.uuid4().hex[:5]
    inst = Institution.objects.create(name=f"P2 Inst {suffix}", short_name=f"P2{suffix}")
    session = AcademicSession.objects.create(
        institution=inst, name="2026", start_date="2026-01-01",
        end_date="2026-12-31", is_current=True,
    )
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"P2{suffix}",
        start_date="2026-09-01", end_date="2026-12-20",
        registration_open="2026-08-01", registration_close="2026-09-15",
        add_deadline="2026-09-10", drop_deadline="2026-09-20",
        grade_submission_deadline="2026-12-20",
    )
    course = Course.objects.create(
        institution=inst, code=f"P2C{suffix}", title="Phase 2 Quiz Course", credits=3,
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01", instructor=instructor, status="open",
    )
    assessment = Assessment.objects.create(
        course_offering=offering, title="Phase 2 Quiz",
        status="published", max_attempts=5, time_limit_minutes=60,
        passing_score_pct=Decimal("50.00"), show_results_after=True,
        questions_per_page=1, created_by=instructor,
    )
    _, v1 = _make_question(key={"selected_option_id": "a"})
    _, v2 = _make_question(key={"selected_option_id": "a"})
    AssessmentSlot.objects.create(
        assessment=assessment, slot_number=1, page=1,
        question_version=v1, reference_mode="specific", max_mark=Decimal("10.00"),
    )
    AssessmentSlot.objects.create(
        assessment=assessment, slot_number=2, page=2,
        question_version=v2, reference_mode="specific", max_mark=Decimal("10.00"),
    )
    return {
        "instructor": instructor, "student": student, "offering": offering,
        "assessment": assessment, "v1": v1, "v2": v2,
    }


def _start(env, student=None, **extra):
    student = student or env["student"]
    payload = {"assessment_id": env["assessment"].id}
    payload.update(extra)
    return _client(student).post("/api/attempts/start/", payload, format="json")


def _save_and_submit(env, answers, *, key=None, student=None, attempt=None):
    student = student or env["student"]
    if attempt is None:
        r = _start(env, student)
        assert r.status_code == 201, r.content
        attempt_id = r.data["id"]
    else:
        attempt_id = attempt.id
    c = _client(student)
    for index, (page, slot_number, answer_data) in enumerate(answers):
        save = c.post(
            f"/api/attempts/{attempt_id}/page/{page}/save/",
            {
                "idempotency_key": f"save-{attempt_id}-{index}",
                "answers": [{
                    "slot_number": slot_number, "answer_data": answer_data,
                    "sequence_number": None,
                }],
            },
            format="json",
        )
        assert save.status_code == 200, save.content
    submit = c.post(
        f"/api/attempts/{attempt_id}/submit/",
        {"idempotency_key": key or f"submit-{attempt_id}"},
        format="json",
    )
    assert submit.status_code == 200, submit.content
    return submit


class TestPageFlow:
    def test_start_layout_and_page_save_idempotency(self, quiz_env):
        r = _start(quiz_env)
        assert r.status_code == 201, r.content
        attempt = AssessmentAttempt.objects.get(id=r.data["id"])
        assert attempt.attempt_slots.count() == 2
        layout = _client(quiz_env["student"]).get(f"/api/attempts/{attempt.id}/layout/")
        assert layout.status_code == 200, layout.content
        assert [p["page"] for p in layout.data["pages"]] == [1, 2]
        assert len(layout.data["pages"][0]["slots"]) == 1

        url = f"/api/attempts/{attempt.id}/page/1/save/"
        payload = {
            "idempotency_key": "page1-key",
            "answers": [{
                "slot_number": 1, "answer_data": {"selected_option_id": "a"},
            }],
        }
        first = _client(quiz_env["student"]).post(url, payload, format="json")
        assert first.status_code == 200, first.content
        assert first.data["status"] == "saved"
        replay = _client(quiz_env["student"]).post(url, {
            "idempotency_key": "page1-key",
            "answers": [{
                "slot_number": 1, "answer_data": {"selected_option_id": "b"},
            }],
        }, format="json")
        assert replay.status_code == 200
        assert replay.data["status"] == "already_saved"
        assert attempt.answers.get().answer_data == {"selected_option_id": "a"}

        submit = _save_and_submit(
            quiz_env, [], attempt=attempt,
        )
        assert submit.data["status"] == "submitted"
        assert Decimal(submit.data["total_score"]) == Decimal("10.00")
        assert Decimal(submit.data["percentage"]) == Decimal("50.00")

    def test_attempt_on_last_prefills_answers(self, quiz_env):
        quiz_env["assessment"].attempt_on_last = True
        quiz_env["assessment"].save(update_fields=["attempt_on_last"])
        submit = _save_and_submit(quiz_env, [
            (1, 1, {"selected_option_id": "a"}),
            (2, 2, {"selected_option_id": "a"}),
        ])
        assert Decimal(submit.data["percentage"]) == Decimal("100.00")
        second = _start(quiz_env)
        assert second.status_code == 201, second.content
        attempt2 = AssessmentAttempt.objects.get(id=second.data["id"])
        assert attempt2.attempt_slots.filter(
            question_attempt__current_state="complete",
        ).count() == 2
        assert attempt2.answers.count() == 2


class TestOverdueAndOverrides:
    def test_overdue_modes(self, quiz_env):
        assessment = quiz_env["assessment"]
        now = timezone.now()

        # Auto-submit.
        r = _start(quiz_env)
        attempt = AssessmentAttempt.objects.get(id=r.data["id"])
        attempt.deadline_at = now - timedelta(minutes=1)
        attempt.save(update_fields=["deadline_at"])
        result = quiz_delivery_service.check_overdue(attempt, now=now)
        assert result["status"] == "timed_out"
        attempt.refresh_from_db()
        assert attempt.status == "timed_out"
        assert hasattr(attempt, "receipt")

        # Grace period keeps it in progress inside the grace window.
        assessment.overdue_handling = "graceperiod"
        assessment.overdue_grace_minutes = 10
        assessment.save(update_fields=["overdue_handling", "overdue_grace_minutes"])
        r2 = _start(quiz_env)
        attempt2 = AssessmentAttempt.objects.get(id=r2.data["id"])
        attempt2.deadline_at = now - timedelta(minutes=1)
        attempt2.save(update_fields=["deadline_at"])
        in_grace = quiz_delivery_service.check_overdue(attempt2, now=now)
        assert in_grace["status"] == "in_progress"
        assert in_grace["grace"] is True
        after_grace = quiz_delivery_service.check_overdue(
            attempt2, now=now + timedelta(minutes=15),
        )
        assert after_grace["status"] == "timed_out"

        # Abandon mode.
        assessment.overdue_handling = "abandon"
        assessment.save(update_fields=["overdue_handling"])
        r3 = _start(quiz_env)
        attempt3 = AssessmentAttempt.objects.get(id=r3.data["id"])
        attempt3.deadline_at = now - timedelta(minutes=1)
        attempt3.save(update_fields=["deadline_at"])
        abandoned = quiz_delivery_service.check_overdue(attempt3, now=now)
        assert abandoned["status"] == "abandoned"

    def test_override_and_access_rules(self, quiz_env):
        assessment = quiz_env["assessment"]
        student = quiz_env["student"]
        assessment.open_at = timezone.now() + timedelta(days=1)
        assessment.close_at = timezone.now() + timedelta(days=2)
        assessment.save(update_fields=["open_at", "close_at"])
        blocked = _start(quiz_env)
        assert blocked.status_code == 403
        assert "not open" in blocked.data["error"].lower()

        override = AssessmentOverride.objects.create(
            assessment=assessment, user=student,
            open_at=timezone.now() - timedelta(hours=1),
            close_at=timezone.now() + timedelta(hours=3),
            time_limit_minutes=90, max_attempts=1, access_code="OPEN",
            reason="Make-up exam",
        )
        no_code = _start(quiz_env)
        assert no_code.status_code == 403
        assert "access code" in no_code.data["error"].lower()
        allowed = _start(quiz_env, access_code="OPEN")
        assert allowed.status_code == 201, allowed.content
        attempt = AssessmentAttempt.objects.get(id=allowed.data["id"])
        # 90 minutes, capped by close_at (3 hours from now).
        remaining = (attempt.deadline_at - timezone.now()).total_seconds()
        assert 85 * 60 <= remaining <= 91 * 60
        # Override max_attempts=1 blocks the next attempt after submit.
        _save_and_submit(quiz_env, [], attempt=attempt)
        again = _start(quiz_env, access_code="OPEN")
        assert again.status_code == 400
        override.delete()

        # Access rule date window blocks with a custom reason.
        AssessmentAccessRule.objects.create(
            assessment=assessment, rule_type="date",
            config={"close_at": (timezone.now() - timedelta(days=1)).isoformat()},
            reason="Window closed by rule.",
        )
        assessment.open_at = None
        assessment.close_at = None
        assessment.save(update_fields=["open_at", "close_at"])
        rule_blocked = _start(quiz_env)
        assert rule_blocked.status_code == 403
        assert "Window closed by rule." in rule_blocked.data["error"]


class TestReviewMatrix:
    def test_review_windows_and_correct_answers_filter(self, quiz_env):
        assessment = quiz_env["assessment"]
        student = quiz_env["student"]
        assessment.review_options = {
            "thegrade": {
                "during": False, "immediately": True, "open": False, "closed": True,
            },
            "correct_answers": {
                "during": False, "immediately": False, "open": False, "closed": True,
            },
            "feedback": {
                "during": False, "immediately": True, "open": True, "closed": True,
            },
        }
        assessment.save(update_fields=["review_options"])
        c = _client(student)
        start = _start(quiz_env)
        attempt = AssessmentAttempt.objects.get(id=start.data["id"])
        during = c.get(f"/api/attempts/{attempt.id}/review/")
        assert during.data["window"] == "during"
        assert during.data["options"]["thegrade"] is False
        assert "grade" not in during.data

        submit = _save_and_submit(quiz_env, [
            (1, 1, {"selected_option_id": "a"}),
            (2, 2, {"selected_option_id": "b"}),
        ], attempt=attempt)
        assert submit.status_code == 200
        attempt.refresh_from_db()
        immediate = c.get(f"/api/attempts/{attempt.id}/review/")
        assert immediate.data["window"] == "immediately"
        assert immediate.data["options"]["thegrade"] is True
        assert immediate.data["options"]["correct_answers"] is False
        assert "grade" in immediate.data
        assert "correct_answers" not in immediate.data

        attempt.submitted_at = timezone.now() - timedelta(minutes=20)
        attempt.save(update_fields=["submitted_at"])
        assessment.close_at = timezone.now() + timedelta(hours=1)
        assessment.save(update_fields=["close_at"])
        open_review = c.get(f"/api/attempts/{attempt.id}/review/")
        assert open_review.data["window"] == "open"
        assert open_review.data["options"]["thegrade"] is False
        assert "grade" not in open_review.data

        assessment.close_at = timezone.now() - timedelta(minutes=1)
        assessment.save(update_fields=["close_at"])
        closed = c.get(f"/api/attempts/{attempt.id}/review/")
        assert closed.data["window"] == "closed"
        assert closed.data["options"]["correct_answers"] is True
        assert "grade" in closed.data
        assert len(closed.data["correct_answers"]) == 2


class TestRandomSetsAndRegrade:
    def test_random_set_is_frozen_at_attempt_start(self, quiz_env):
        assessment = quiz_env["assessment"]
        assessment.slots.all().delete()
        category = QuestionCategory.objects.create(
            name="Pool", code=f"PL{uuid.uuid4().hex[:4]}",
        )
        entries = []
        for _ in range(4):
            q, v = _make_question(key={"selected_option_id": "a"})
            q.categories.add(category)
            entry = QuestionBankEntry.objects.create(
                category=category, question=q, status="ready",
                idnumber=f"E-{uuid.uuid4().hex[:5]}",
            )
            v.bank_entry = entry
            v.status = "ready"
            v.save(update_fields=["bank_entry", "status"])
            entries.append(entry)
        ref = QuestionSetReference.objects.create(source_category=category, count=2)
        AssessmentSlot.objects.create(
            assessment=assessment, slot_number=1, page=1,
            reference_mode="random", set_reference=ref, random_count=2,
            max_mark=Decimal("10.00"),
        )
        first = _start(quiz_env)
        assert first.status_code == 201, first.content
        attempt = AssessmentAttempt.objects.get(id=first.data["id"])
        assert attempt.attempt_slots.count() == 2
        snapshot_qs = attempt.snapshot.assessment_data["sections"][0]["questions"]
        assert len(snapshot_qs) == 2
        frozen_ids = sorted(s.question_version_id for s in attempt.attempt_slots.all())
        assert sorted(q["id"] for q in snapshot_qs) == frozen_ids

        # Change the pool after start: the existing attempt stays frozen.
        q_new, v_new = _make_question(key={"selected_option_id": "a"})
        q_new.categories.add(category)
        entry_new = QuestionBankEntry.objects.create(
            category=category, question=q_new, status="ready",
            idnumber=f"E-{uuid.uuid4().hex[:5]}",
        )
        v_new.bank_entry = entry_new
        v_new.status = "ready"
        v_new.save(update_fields=["bank_entry", "status"])
        ref.count = 4
        ref.save(update_fields=["count"])
        assessment.slots.all().update(random_count=None)
        attempt.refresh_from_db()
        assert sorted(
            s.question_version_id for s in attempt.attempt_slots.all()
        ) == frozen_ids
        # A new attempt may choose more questions (count 4 -> all 5? capped at 4).
        second = _start(quiz_env)
        assert second.status_code == 201, second.content
        attempt2 = AssessmentAttempt.objects.get(id=second.data["id"])
        assert attempt2.attempt_slots.count() == 4

    def test_assessment_regrade_uses_updated_key(self, quiz_env):
        assessment = quiz_env["assessment"]
        instructor = quiz_env["instructor"]
        submit = _save_and_submit(quiz_env, [
            (1, 1, {"selected_option_id": "a"}),
            (2, 2, {"selected_option_id": "a"}),
        ])
        assert Decimal(submit.data["percentage"]) == Decimal("100.00")
        attempt = AssessmentAttempt.objects.get(id=submit.data["id"])

        # Fix the key: answer 'a' is now wrong for slot 1 question.
        key = ObjectiveAnswerKey.objects.get(question_version=quiz_env["v1"])
        key.correct_answer = {"selected_option_id": "b"}
        key.save()
        regrade = _client(instructor).post(
            f"/api/assessments/{assessment.id}/regrade/", {}, format="json",
        )
        assert regrade.status_code == 200, regrade.content
        attempt.refresh_from_db()
        assert Decimal(attempt.percentage) == Decimal("50.00")
        assert Decimal(attempt.total_score) == Decimal("10.00")


class TestPreviewReportsAndManualGrade:
    def test_preview_is_excluded_from_reports_and_limits(self, quiz_env):
        assessment = quiz_env["assessment"]
        assessment.max_attempts = 1
        assessment.save(update_fields=["max_attempts"])
        instructor = quiz_env["instructor"]
        student = quiz_env["student"]

        prev = _client(instructor).post(
            f"/api/assessments/{assessment.id}/preview/", {}, format="json",
        )
        assert prev.status_code == 201, prev.content
        assert prev.data["is_preview"] is True
        preview_id = prev.data["id"]

        denied = _client(student).post(
            f"/api/assessments/{assessment.id}/preview/", {}, format="json",
        )
        assert denied.status_code == 403

        submit = _save_and_submit(quiz_env, [
            (1, 1, {"selected_option_id": "a"}),
            (2, 2, {"selected_option_id": "a"}),
        ])
        assert Decimal(submit.data["percentage"]) == Decimal("100.00")

        ic = _client(instructor)
        attempts_report = ic.get(
            f"/api/assessments/{assessment.id}/reports/attempts/",
        )
        assert attempts_report.status_code == 200
        assert all(row["attempt"] != preview_id for row in attempts_report.data)
        assert len(attempts_report.data) == 1

        stats = ic.get(f"/api/assessments/{assessment.id}/reports/statistics/")
        assert stats.data["attempts"] == 1
        assert stats.data["average_percentage"] == 100.0

        responses = ic.get(
            f"/api/assessments/{assessment.id}/reports/responses/",
        )
        assert responses.status_code == 200
        assert len(responses.data) == 2

    def test_reports_use_grading_method(self, quiz_env):
        assessment = quiz_env["assessment"]
        instructor = quiz_env["instructor"]
        # Attempt 1: half marks.
        _save_and_submit(quiz_env, [
            (1, 1, {"selected_option_id": "a"}),
            (2, 2, {"selected_option_id": "b"}),
        ])
        # Attempt 2: full marks.
        _save_and_submit(quiz_env, [
            (1, 1, {"selected_option_id": "a"}),
            (2, 2, {"selected_option_id": "a"}),
        ])
        ic = _client(instructor)
        grades = ic.get(f"/api/assessments/{assessment.id}/reports/grades/")
        assert grades.status_code == 200
        assert grades.data[0]["attempts"] == 2
        assert grades.data[0]["percentage"] == "100.00"
        for method, expected in (
            ("last", "100.00"), ("average", "75.00"), ("first", "50.00"),
            ("highest", "100.00"),
        ):
            assessment.grading_method = method
            assessment.save(update_fields=["grading_method"])
            row = ic.get(
                f"/api/assessments/{assessment.id}/reports/grades/",
            ).data[0]
            assert row["percentage"] == expected, (method, row)

    def test_manual_grade_flow_updates_totals(self, quiz_env):
        assessment = quiz_env["assessment"]
        instructor = quiz_env["instructor"]
        student = quiz_env["student"]
        _, essay_version = _make_question("essay", points="10.00", content={
            "prompt": "Explain lift.",
        })
        assessment.slots.all().delete()
        AssessmentSlot.objects.create(
            assessment=assessment, slot_number=1, page=1,
            question_version=essay_version, reference_mode="specific",
            max_mark=Decimal("10.00"),
        )
        start = _start(quiz_env)
        assert start.status_code == 201, start.content
        attempt = AssessmentAttempt.objects.get(id=start.data["id"])
        sc = _client(student)
        save = sc.post(
            f"/api/attempts/{attempt.id}/page/1/save/",
            {
                "idempotency_key": "essay-save",
                "answers": [{
                    "slot_number": 1,
                    "answer_data": {"text": "Lift opposes weight."},
                    "action": "submit",
                }],
            },
            format="json",
        )
        assert save.status_code == 200, save.content
        submit = sc.post(
            f"/api/attempts/{attempt.id}/submit/",
            {"idempotency_key": "essay-submit"}, format="json",
        )
        assert submit.status_code == 200, submit.content
        assert submit.data["total_score"] is None
        assert submit.data["grading"]["pending_manual"] == 1

        denied = sc.post(
            f"/api/attempts/{attempt.id}/manual-grade/",
            {"slot_number": 1, "fraction": 0.8}, format="json",
        )
        assert denied.status_code == 403

        graded = _client(instructor).post(
            f"/api/attempts/{attempt.id}/manual-grade/",
            {"slot_number": 1, "fraction": 0.8, "comment": "Good"},
            format="json",
        )
        assert graded.status_code == 200, graded.content
        assert graded.data["grading"]["pending_manual"] == 0
        assert graded.data["attempt"]["percentage"] == "80.00"
        assert graded.data["attempt"]["passed"] is True
        attempt.refresh_from_db()
        assert Decimal(attempt.total_score) == Decimal("8.00")
        assert attempt.passed is True

    def test_overall_feedback_band_and_feedback_review(self, quiz_env):
        assessment = quiz_env["assessment"]
        student = quiz_env["student"]
        AssessmentFeedbackBand.objects.create(
            assessment=assessment, min_grade_pct=50, max_grade_pct=100,
            feedback="Good work.",
        )
        assessment.review_options = {
            "overallfeedback": {
                "during": False, "immediately": True, "open": True, "closed": True,
            },
        }
        assessment.save(update_fields=["review_options"])
        submit = _save_and_submit(quiz_env, [
            (1, 1, {"selected_option_id": "a"}),
            (2, 2, {"selected_option_id": "a"}),
        ])
        attempt = AssessmentAttempt.objects.get(id=submit.data["id"])
        review = _client(student).get(f"/api/attempts/{attempt.id}/review/")
        assert review.status_code == 200
        assert review.data["overall_feedback"][0]["feedback"] == "Good work."


class TestQuestionEnginePersistence:
    def test_step_stores_answer_payload_and_step_data(self, quiz_env):
        start = _start(quiz_env)
        assert start.status_code == 201, start.content
        attempt = AssessmentAttempt.objects.get(id=start.data["id"])
        sc = _client(quiz_env["student"])
        saved = sc.post(
            f"/api/attempts/{attempt.id}/page/1/save/",
            {
                "idempotency_key": "persist-1",
                "answers": [{
                    "slot_number": 1,
                    "answer_data": {"selected_option_id": "a"},
                }],
            },
            format="json",
        )
        assert saved.status_code == 200, saved.content
        slot = attempt.attempt_slots.get(slot_number=1)
        step = slot.question_attempt.steps.order_by("-sequence_number").first()
        assert step is not None
        assert step.response["answer"] == {"selected_option_id": "a"}
        data_row = step.data.get(name="answer")
        assert "selected_option_id" in data_row.value
        assert "a" in data_row.value

        # Deferred feedback grades from the persisted step answer at submit.
        submit = sc.post(
            f"/api/attempts/{attempt.id}/submit/",
            {"idempotency_key": "persist-submit"}, format="json",
        )
        assert submit.status_code == 200, submit.content
        assert Decimal(submit.data["total_score"]) == Decimal("10.00")


class TestAttemptOwnershipAndPermissions:
    def test_other_student_cannot_read_or_change_attempt(self, quiz_env):
        other = _user("p2other", "student")
        start = _start(quiz_env)
        assert start.status_code == 201, start.content
        attempt = AssessmentAttempt.objects.get(id=start.data["id"])
        oc = _client(other)
        assert oc.get(f"/api/attempts/{attempt.id}/").status_code == 404
        assert oc.get(f"/api/attempts/{attempt.id}/layout/").status_code == 404
        assert oc.get(f"/api/attempts/{attempt.id}/review/").status_code == 404
        denied_save = oc.post(
            f"/api/attempts/{attempt.id}/page/1/save/",
            {
                "idempotency_key": "other-save",
                "answers": [{
                    "slot_number": 1,
                    "answer_data": {"selected_option_id": "a"},
                }],
            },
            format="json",
        )
        assert denied_save.status_code == 404
        denied_submit = oc.post(
            f"/api/attempts/{attempt.id}/submit/",
            {"idempotency_key": "other-submit"}, format="json",
        )
        assert denied_submit.status_code == 404

        # A student cannot see another user's preview attempt.
        preview = _client(quiz_env["instructor"]).post(
            f"/api/assessments/{quiz_env['assessment'].id}/preview/",
            {}, format="json",
        )
        assert preview.status_code == 201, preview.content
        assert oc.get(
            f"/api/attempts/{preview.data['id']}/",
        ).status_code == 404

    def test_student_cannot_patch_attempt_or_grade(self, quiz_env):
        start = _start(quiz_env)
        assert start.status_code == 201, start.content
        attempt = AssessmentAttempt.objects.get(id=start.data["id"])
        sc = _client(quiz_env["student"])
        patch = sc.patch(
            f"/api/attempts/{attempt.id}/",
            {"status": "submitted", "deadline_at": timezone.now().isoformat()},
            format="json",
        )
        assert patch.status_code == 403

        saved = sc.post(
            f"/api/attempts/{attempt.id}/page/1/save/",
            {
                "idempotency_key": "own-save",
                "answers": [{
                    "slot_number": 1,
                    "answer_data": {"selected_option_id": "a"},
                }],
            },
            format="json",
        )
        assert saved.status_code == 200
        denied_grade = sc.post(
            f"/api/attempts/{attempt.id}/manual-grade/",
            {"slot_number": 1, "fraction": 1.0}, format="json",
        )
        assert denied_grade.status_code == 403
        denied_regrade = sc.post(
            f"/api/assessments/{quiz_env['assessment'].id}/regrade/",
            {}, format="json",
        )
        assert denied_regrade.status_code == 403
        denied_report = sc.get(
            f"/api/assessments/{quiz_env['assessment'].id}/reports/attempts/",
        )
        assert denied_report.status_code == 403

        # The question engine endpoint is read-only for students and refuses
        # manual grading even on their own attempt.
        slot = attempt.attempt_slots.get(slot_number=1)
        q_attempt = slot.question_attempt
        manual = sc.post(
            f"/api/question-attempts/{q_attempt.id}/step/",
            {"action": "manualgrade", "data": {"fraction": 1.0}},
            format="json",
        )
        assert manual.status_code == 403
        assert sc.delete(
            f"/api/question-attempts/{q_attempt.id}/",
        ).status_code == 405
        other = _user("p2other2", "student")
        assert _client(other).get(
            f"/api/question-attempts/{q_attempt.id}/",
        ).status_code == 404

    def test_service_enforces_ownership_and_staff_grading(self, quiz_env):
        other = _user("p2other3", "student")
        start = _start(quiz_env)
        assert start.status_code == 201, start.content
        attempt = AssessmentAttempt.objects.get(id=start.data["id"])
        with pytest.raises(PermissionError):
            quiz_delivery_service.save_slot_answer(
                attempt, 1, {"selected_option_id": "a"}, user=other,
            )
        with pytest.raises(PermissionError):
            quiz_delivery_service.manual_grade_slot(
                attempt, 1, "0.5", grader=quiz_env["student"],
            )
        with pytest.raises(PermissionError):
            quiz_delivery_service.review_payload(attempt, other)
        with pytest.raises(PermissionError):
            quiz_delivery_service.create_preview_attempt(
                quiz_env["assessment"], quiz_env["student"],
            )


class TestSlotValidation:
    def _payload(self, quiz_env, **overrides):
        payload = {
            "assessment": quiz_env["assessment"].id,
            "slot_number": 3,
            "page": 1,
            "reference_mode": "specific",
            "question_version": quiz_env["v1"].id,
            "max_mark": "5.00",
        }
        payload.update(overrides)
        return payload

    def test_slot_api_validation_edges(self, quiz_env):
        assessment = quiz_env["assessment"]
        instructor = quiz_env["instructor"]
        ic = _client(instructor)
        url = "/api/assessment-slots/"
        valid = ic.post(url, self._payload(quiz_env), format="json")
        assert valid.status_code == 201, valid.content

        duplicate = ic.post(url, self._payload(quiz_env), format="json")
        assert duplicate.status_code == 400

        missing_version = ic.post(url, self._payload(
            quiz_env, slot_number=4, question_version=None,
        ), format="json")
        assert missing_version.status_code == 400

        random_missing_ref = ic.post(url, self._payload(
            quiz_env, slot_number=5, reference_mode="random",
            question_version=None,
        ), format="json")
        assert random_missing_ref.status_code == 400

        zero_mark = ic.post(url, self._payload(
            quiz_env, slot_number=6, max_mark="0.00",
        ), format="json")
        assert zero_mark.status_code == 400

        zero_page = ic.post(url, self._payload(
            quiz_env, slot_number=7, page=0,
        ), format="json")
        assert zero_page.status_code == 400

        other_assessment = Assessment.objects.create(
            course_offering=quiz_env["offering"], title="Other Quiz",
            status="published", created_by=instructor,
        )
        other_section = AssessmentSection.objects.create(
            assessment=other_assessment, title="Other Section",
        )
        wrong_section = ic.post(url, self._payload(
            quiz_env, slot_number=8, section=other_section.id,
        ), format="json")
        assert wrong_section.status_code == 400

        category = QuestionCategory.objects.create(
            name="Slot Pool", code=f"SL{uuid.uuid4().hex[:4]}",
        )
        ref = QuestionSetReference.objects.create(
            source_category=category, count=1,
        )
        zero_random = ic.post(url, self._payload(
            quiz_env, slot_number=9, reference_mode="random",
            question_version=None, set_reference=ref.id, random_count=0,
        ), format="json")
        assert zero_random.status_code == 400

        # Existing slot numbers remain consistent after failed writes.
        assert assessment.slots.count() == 3
        denied = _client(quiz_env["student"]).post(
            url, self._payload(quiz_env, slot_number=10), format="json",
        )
        assert denied.status_code == 403

    def test_model_save_validates_slot(self, quiz_env):
        with pytest.raises(ValidationError):
            AssessmentSlot.objects.create(
                assessment=quiz_env["assessment"], slot_number=20,
                reference_mode="specific",
            )
        with pytest.raises(ValidationError):
            AssessmentSlot.objects.create(
                assessment=quiz_env["assessment"], slot_number=21,
                page=1, reference_mode="specific",
                question_version=quiz_env["v1"], max_mark=Decimal("0"),
            )


class TestQuizEdgeCases:
    def test_page_save_rejects_unknown_slot_and_submitted_attempt(self, quiz_env):
        start = _start(quiz_env)
        assert start.status_code == 201, start.content
        attempt = AssessmentAttempt.objects.get(id=start.data["id"])
        sc = _client(quiz_env["student"])
        unknown = sc.post(
            f"/api/attempts/{attempt.id}/page/1/save/",
            {
                "idempotency_key": "unknown-slot",
                "answers": [{
                    "slot_number": 99,
                    "answer_data": {"selected_option_id": "a"},
                }],
            },
            format="json",
        )
        assert unknown.status_code == 400
        submit = sc.post(
            f"/api/attempts/{attempt.id}/submit/",
            {"idempotency_key": "edge-submit"}, format="json",
        )
        assert submit.status_code == 200, submit.content
        closed = sc.post(
            f"/api/attempts/{attempt.id}/page/1/save/",
            {
                "idempotency_key": "closed-save",
                "answers": [{
                    "slot_number": 1,
                    "answer_data": {"selected_option_id": "a"},
                }],
            },
            format="json",
        )
        assert closed.status_code == 400

    def test_preview_attempt_skips_overdue_processing(self, quiz_env):
        preview = quiz_delivery_service.create_preview_attempt(
            quiz_env["assessment"], quiz_env["instructor"],
        )
        preview.deadline_at = timezone.now() - timedelta(hours=1)
        preview.save(update_fields=["deadline_at"])
        result = quiz_delivery_service.check_overdue(preview)
        assert result["status"] == "in_progress"
        preview.refresh_from_db()
        assert preview.status == "in_progress"

    def test_engine_step_answer_survives_without_attempt_answer_row(self, quiz_env):
        from assessment.models import AttemptAnswer
        from assessment.services import question_engine
        start = _start(quiz_env)
        attempt = AssessmentAttempt.objects.get(id=start.data["id"])
        slot = attempt.attempt_slots.get(slot_number=1)
        question_engine.process_step(
            slot.question_attempt, "save",
            data={"selected_option_id": "a"}, sequence_number=1,
            user=quiz_env["student"],
        )
        AttemptAnswer.objects.filter(
            attempt=attempt, question_version=slot.question_version,
        ).delete()
        report = quiz_delivery_service.grade_attempt_engine(attempt)
        assert report["total_score"] == "10.00"
        attempt.refresh_from_db()
        assert Decimal(attempt.total_score) == Decimal("10.00")
