"""
P1 — anonymous/parallel grading and shuffle (audit E18/E20/E2).

E18: ``anonymous_grading=blind`` masks student identity (name/email/id
-> anonymous label) in manual-grading queue, results, review, reports
and marking payloads until grades are released; after release, staff
with the release permission (gradebook.edit) see identities again.

E20: ``anonymous_grading=double`` assigns two distinct graders per
attempt, reconciles marks within 10%-of-max tolerance to their
average, and sends wider spreads to a moderation queue where a
moderator (never one of the graders) sets the final grade.

E2: ``shuffle_questions``/``shuffle_options`` are honoured in delivery,
deterministic per attempt seed (stable across layout/resume calls,
different across attempts), and option shuffling cannot break grading
because answers reference option ids.
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"


def _user(prefix, role):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD, first_name=prefix.title(),
        last_name="Tester", role=role, is_active=True,
    )


def _client(user):
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user)
    return client


def _rows(response):
    data = response.data
    return data["results"] if isinstance(data, dict) and "results" in data else data


@pytest.fixture
def people(db):
    return {
        "instructor": _user("p1instr", "instructor"),
        "grader2": _user("p1grader2", "instructor"),
        "grader3": _user("p1grader3", "instructor"),
        "moderator": _user("p1moderator", "institution_admin"),
        "examiner": _user("p1examiner", "examiner"),
        "student": _user("p1student", "student"),
        "student2": _user("p1student2", "student"),
    }


@pytest.fixture
def offering(db, people):
    from academic.models import Course, CourseOffering, Enrollment
    from academic.models.institution import AcademicSession, Institution, Term

    suffix = uuid.uuid4().hex[:6]
    institution = Institution.objects.create(
        name=f"P1 Inst {suffix}", short_name=f"P1{suffix}")
    session = AcademicSession.objects.create(
        institution=institution, name="2026",
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 12, 31), is_current=True)
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"P1{suffix}",
        start_date=datetime.date(2026, 9, 1),
        end_date=datetime.date(2026, 12, 20),
        registration_open=datetime.date(2026, 8, 1),
        registration_close=datetime.date(2026, 9, 15),
        add_deadline=datetime.date(2027, 9, 10),
        drop_deadline=datetime.date(2027, 9, 20),
        grade_submission_deadline=datetime.date(2027, 12, 20))
    course = Course.objects.create(
        code=f"P1{suffix}", title="Grading Modes",
        institution=institution, credits=3)
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01",
        instructor=people["instructor"], status="open", capacity=30)
    for key in ("student", "student2"):
        Enrollment.objects.create(
            student=people[key], course_offering=offering, status="active",
            enrollment_source="test")
    return offering


def _assessment(offering, people, *, mode="blind", shuffle_q=False,
                shuffle_o=False, mcq_count=0):
    """Published assessment with one essay (20) + optional MCQs (5 each),
    and a submitted attempt with answers from `student`."""
    from assessment.models import (
        Assessment, AssessmentAttempt, AssessmentSection,
        AssessmentSectionQuestion, AttemptAnswer, AttemptSnapshot,
        ObjectiveAnswerKey, Question, QuestionVersion, SubmissionReceipt,
    )

    assessment = Assessment.objects.create(
        course_offering=offering, title=f"Paper {mode}",
        total_points=Decimal("20"), passing_score_pct=Decimal("70"),
        max_attempts=5, status="published",
        created_by=people["instructor"], anonymous_grading=mode,
        shuffle_questions=shuffle_q, shuffle_options=shuffle_o,
        show_results_after=True)
    section = AssessmentSection.objects.create(
        assessment=assessment, title="Part 1")

    essay_q = Question.objects.create(
        title="Essay", question_type="essay", difficulty="intermediate",
        owner=people["instructor"], status="published")
    essay_v = QuestionVersion.objects.create(
        question=essay_q, version_number=1, points=Decimal("20"),
        content={"prompt": "Explain the go-around."})
    AssessmentSectionQuestion.objects.create(
        section=section, question_version=essay_v, order=0)

    mcq_versions = []
    for i in range(mcq_count):
        q = Question.objects.create(
            title=f"MCQ {i}", question_type="mcq_single",
            difficulty="intermediate", owner=people["instructor"],
            status="published")
        v = QuestionVersion.objects.create(
            question=q, version_number=1, points=Decimal("5"),
            content={
                "stem": f"Question {i}?",
                "options": [
                    {"id": oid, "text": f"Option {oid} of {i}"}
                    for oid in ("a", "b", "c", "d")
                ],
            })
        AssessmentSectionQuestion.objects.create(
            section=section, question_version=v, order=i + 1)
        ObjectiveAnswerKey.objects.create(
            question_version=v,
            correct_answer={"selected_option_id": "b"},
            partial_credit_rules={})
        mcq_versions.append(v)

    now = timezone.now()
    attempt = AssessmentAttempt.objects.create(
        assessment=assessment, student=people["student"], attempt_number=1,
        status="submitted", started_at=now - datetime.timedelta(hours=2),
        deadline_at=now, submitted_at=now - datetime.timedelta(hours=1))
    AttemptSnapshot.objects.create(
        attempt=attempt,
        assessment_data={"title": assessment.title, "sections": []},
        randomization_seed=uuid.uuid4().hex)
    essay_answer = AttemptAnswer.objects.create(
        attempt=attempt, question_version=essay_v, section_order=0,
        question_order=0, answer_data={"text": "Because safety."},
        status="submitted")
    SubmissionReceipt.objects.create(
        attempt=attempt, receipt_id=uuid.uuid4().hex, total_questions=1,
        questions_answered=1)
    return {
        "assessment": assessment, "section": section,
        "essay_v": essay_v, "mcq_versions": mcq_versions,
        "attempt": attempt, "essay_answer": essay_answer,
    }


# ── E18: blind masking ────────────────────────────────────────────────

class TestBlindMasking:
    def test_results_queue_review_reports_mask_identity(
            self, offering, people):
        paper = _assessment(offering, people, mode="blind")
        assessment, attempt = paper["assessment"], paper["attempt"]
        client = _client(people["instructor"])
        label = f"Anonymous #{attempt.id}"

        rows = _rows(client.get(
            f"/api/attempts/?assessment_id={assessment.id}"))
        assert rows[0]["student"] is None
        assert rows[0]["student_name"] == label
        assert rows[0]["anonymous"] is True
        assert people["student"].email not in str(rows)

        detail = client.get(f"/api/attempts/{attempt.id}/")
        assert detail.data["student"] is None
        assert detail.data["student_name"] == label
        # The nested receipt must not unmask either.
        assert detail.data["receipt"]["student"] is None
        assert detail.data["receipt"]["student_name"] == label

        queue = client.get(
            f"/api/assessments/{assessment.id}/manual-grading-queue/")
        assert queue.status_code == 200, queue.data
        assert queue.data["queue"][0]["student"] is None
        assert queue.data["queue"][0]["student_name"] == label

        report = client.get(
            f"/api/assessments/{assessment.id}/reports/attempts/")
        assert report.data[0]["student"] is None
        assert report.data[0]["student_name"] == label

        # A marking recorded under blind mode is masked in the list.
        client.post("/api/manual-markings/", {
            "attempt_answer": paper["essay_answer"].id,
            "score": "12.00", "max_score": "20.00",
        }, format="json")
        markings = _rows(client.get("/api/manual-markings/"))
        mine = [m for m in markings
                if m["attempt_answer"] == paper["essay_answer"].id]
        assert mine and mine[0]["student"] is None
        assert mine[0]["student_name"] == label
        assert mine[0]["is_blind"] is True

    def test_student_sees_own_identity(self, offering, people):
        paper = _assessment(offering, people, mode="blind")
        client = _client(people["student"])
        rows = _rows(client.get(
            f"/api/attempts/?assessment_id={paper['assessment'].id}"))
        assert rows[0]["student"] == people["student"].id
        assert rows[0]["anonymous"] is False

    def test_none_mode_is_unmasked(self, offering, people):
        paper = _assessment(offering, people, mode="none")
        rows = _rows(_client(people["instructor"]).get(
            f"/api/attempts/?assessment_id={paper['assessment'].id}"))
        assert rows[0]["student"] == people["student"].id
        assert rows[0]["anonymous"] is False

    def test_release_reveals_to_release_permission_only(
            self, offering, people):
        from assessment.services.grading_modes import identity_masked

        paper = _assessment(offering, people, mode="blind")
        assessment = paper["assessment"]

        # A student cannot release grades.
        denied = _client(people["student"]).post(
            f"/api/assessments/{assessment.id}/release-grades/")
        assert denied.status_code == 403

        released = _client(people["instructor"]).post(
            f"/api/assessments/{assessment.id}/release-grades/")
        assert released.status_code == 200, released.data
        assert released.data["grades_released_at"] is not None
        assessment.refresh_from_db()
        first_stamp = assessment.grades_released_at

        # Idempotent: second release keeps the first timestamp.
        _client(people["instructor"]).post(
            f"/api/assessments/{assessment.id}/release-grades/")
        assessment.refresh_from_db()
        assert assessment.grades_released_at == first_stamp

        rows = _rows(_client(people["instructor"]).get(
            f"/api/attempts/?assessment_id={assessment.id}"))
        assert rows[0]["student"] == people["student"].id
        assert rows[0]["anonymous"] is False

        # Staff without the release permission stay masked even after
        # release (examiner: assessment.view, no gradebook.edit).
        assert identity_masked(
            assessment, people["examiner"], people["student"].id) is True
        assert identity_masked(
            assessment, people["instructor"], people["student"].id) is False

    def test_class_conversation_exclusion_still_holds(
            self, offering, people):
        from django.core.exceptions import ValidationError

        paper = _assessment(offering, people, mode="blind")
        assessment = paper["assessment"]
        response = _client(people["instructor"]).patch(
            f"/api/assessments/{assessment.id}/",
            {"class_conversations_enabled": True}, format="json")
        assert response.status_code == 400, response.data

        assessment.class_conversations_enabled = True
        with pytest.raises(ValidationError):
            assessment.clean()


# ── E20: parallel assignment ──────────────────────────────────────────

class TestParallelAssignment:
    def test_assign_two_distinct_graders(self, offering, people):
        paper = _assessment(offering, people, mode="double")
        assessment = paper["assessment"]
        client = _client(people["instructor"])

        same = client.post(
            f"/api/assessments/{assessment.id}/assign-graders/", {
                "primary_grader_id": people["instructor"].id,
                "secondary_grader_id": people["instructor"].id,
            }, format="json")
        assert same.status_code == 400, same.data

        student_grader = client.post(
            f"/api/assessments/{assessment.id}/assign-graders/", {
                "primary_grader_id": people["instructor"].id,
                "secondary_grader_id": people["student"].id,
            }, format="json")
        assert student_grader.status_code == 400, student_grader.data

        ok = client.post(
            f"/api/assessments/{assessment.id}/assign-graders/", {
                "primary_grader_id": people["instructor"].id,
                "secondary_grader_id": people["grader2"].id,
            }, format="json")
        assert ok.status_code == 201, ok.data
        roles = {a["role"]: a["grader"] for a in ok.data["assignments"]}
        assert roles == {
            "primary": people["instructor"].id,
            "secondary": people["grader2"].id,
        }
        # Assignment payloads mask the student too (double is anonymous).
        assert ok.data["assignments"][0]["student_name"] == (
            f"Anonymous #{paper['attempt'].id}")

        listed = client.get(
            f"/api/assessments/{assessment.id}/grader-assignments/")
        assert len(listed.data["assignments"]) == 2

    def test_assignment_rejected_outside_double_mode(
            self, offering, people):
        paper = _assessment(offering, people, mode="blind")
        response = _client(people["instructor"]).post(
            f"/api/assessments/{paper['assessment'].id}/assign-graders/", {
                "primary_grader_id": people["instructor"].id,
                "secondary_grader_id": people["grader2"].id,
            }, format="json")
        assert response.status_code == 400, response.data

    def test_database_forbids_same_grader_twice(self, offering, people):
        from assessment.models import ParallelGradingAssignment

        paper = _assessment(offering, people, mode="double")
        ParallelGradingAssignment.objects.create(
            attempt=paper["attempt"], grader=people["instructor"],
            role="primary")
        with pytest.raises(IntegrityError):
            with transaction.atomic():
                ParallelGradingAssignment.objects.create(
                    attempt=paper["attempt"], grader=people["instructor"],
                    role="secondary")


# ── E20: reconciliation + moderation ──────────────────────────────────

def _assign(paper, people):
    response = _client(people["instructor"]).post(
        f"/api/assessments/{paper['assessment'].id}/assign-graders/", {
            "primary_grader_id": people["instructor"].id,
            "secondary_grader_id": people["grader2"].id,
        }, format="json")
    assert response.status_code == 201, response.data


def _mark(user, answer, score):
    return _client(user).post("/api/manual-markings/", {
        "attempt_answer": answer.id,
        "score": str(score), "max_score": "20.00",
    }, format="json")


class TestParallelReconciliation:
    def test_within_tolerance_final_is_average(self, offering, people):
        paper = _assessment(offering, people, mode="double")
        _assign(paper, people)
        answer = paper["essay_answer"]

        first = _mark(people["instructor"], answer, "16.00")
        assert first.status_code == 201, first.data
        assert first.data["reconciliation"]["reconciliation_status"] == (
            "awaiting_second")
        assert first.data["reconciliation"]["final_score"] is None
        answer.refresh_from_db()
        assert answer.score is None  # no final grade from one mark

        second = _mark(people["grader2"], answer, "15.00")
        assert second.status_code == 201, second.data
        assert second.data["is_secondary"] is True
        assert second.data["reconciliation"]["reconciliation_status"] == (
            "reconciled_average")
        assert second.data["reconciliation"]["final_score"] == "15.50"
        assert second.data["discrepancy_flagged"] is False
        answer.refresh_from_db()
        assert answer.score == Decimal("15.50")

    def test_tolerance_boundary_is_ten_percent_of_max(
            self, offering, people):
        from assessment.services.grading_modes import record_manual_mark

        paper = _assessment(offering, people, mode="double")
        answer = paper["essay_answer"]
        # Spread of exactly 2.00 on a 20-mark question = 10% of max.
        record_manual_mark(answer, people["instructor"], "16.00", "20.00")
        _, rec = record_manual_mark(
            answer, people["grader2"], "14.00", "20.00")
        assert rec["reconciliation_status"] == "reconciled_average"
        assert rec["final_score"] == Decimal("15.00")

        # A revision widening the spread past tolerance withdraws the
        # final grade and queues moderation.
        _, rec = record_manual_mark(
            answer, people["grader2"], "13.99", "20.00")
        assert rec["reconciliation_status"] == "moderation_required"
        assert rec["final_score"] is None
        answer.refresh_from_db()
        assert answer.score is None

    def test_same_marker_cannot_supply_both_marks(self, offering, people):
        from assessment.models import ManualMarking

        paper = _assessment(offering, people, mode="double")
        answer = paper["essay_answer"]
        assert _mark(people["instructor"], answer, "16.00").status_code == 201
        # Posting again as "secondary" only revises their own primary
        # mark — it can never become the second mark.
        again = _client(people["instructor"]).post("/api/manual-markings/", {
            "attempt_answer": answer.id, "score": "10.00",
            "max_score": "20.00", "is_secondary": True,
        }, format="json")
        assert again.status_code == 201, again.data
        assert again.data["is_secondary"] is False
        assert ManualMarking.objects.filter(attempt_answer=answer).count() == 1
        assert again.data["reconciliation"]["reconciliation_status"] == (
            "awaiting_second")

    def test_unassigned_and_third_graders_rejected(self, offering, people):
        paper = _assessment(offering, people, mode="double")
        _assign(paper, people)
        answer = paper["essay_answer"]
        assert _mark(people["grader3"], answer, "10.00").status_code == 400
        assert _mark(people["instructor"], answer, "16.00").status_code == 201
        assert _mark(people["grader2"], answer, "15.00").status_code == 201
        assert _mark(people["grader3"], answer, "10.00").status_code == 400

    def test_discrepancy_goes_to_moderation_queue(self, offering, people):
        from assessment.models import ModerationAction

        paper = _assessment(offering, people, mode="double")
        _assign(paper, people)
        answer = paper["essay_answer"]
        _mark(people["instructor"], answer, "18.00")
        second = _mark(people["grader2"], answer, "10.00")
        assert second.data["reconciliation"]["reconciliation_status"] == (
            "moderation_required")
        assert second.data["discrepancy_flagged"] is True
        answer.refresh_from_db()
        assert answer.score is None

        queue = _client(people["moderator"]).get(
            "/api/manual-markings/moderation-queue/"
            f"?assessment_id={paper['assessment'].id}")
        assert queue.status_code == 200, queue.data
        assert len(queue.data) == 2  # both marks of the pair
        assert all(
            row["student_name"] == f"Anonymous #{paper['attempt'].id}"
            for row in queue.data)

        marking_id = second.data["id"]
        # A grader cannot moderate their own discrepancy.
        own = _client(people["instructor"]).post(
            f"/api/manual-markings/{marking_id}/moderate/",
            {"final_score": "14.00"}, format="json")
        assert own.status_code == 400, own.data

        decided = _client(people["moderator"]).post(
            f"/api/manual-markings/{marking_id}/moderate/",
            {"final_score": "14.00", "reason": "Second read."},
            format="json")
        assert decided.status_code == 200, decided.data
        assert decided.data["reconciliation"]["reconciliation_status"] == (
            "moderated")
        assert decided.data["reconciliation"]["final_score"] == "14.00"
        answer.refresh_from_db()
        assert answer.score == Decimal("14.00")
        assert ModerationAction.objects.filter(
            moderator=people["moderator"], action="override").exists()

        # Queue drains once decided.
        queue = _client(people["moderator"]).get(
            "/api/manual-markings/moderation-queue/"
            f"?assessment_id={paper['assessment'].id}")
        assert queue.data == []

    def test_manual_grade_slot_double_flow(self, offering, people):
        """The results-UI path: fraction in, final only after both marks."""
        paper = _assessment(offering, people, mode="double")
        assessment = paper["assessment"]

        start = _client(people["student2"]).post("/api/attempts/start/", {
            "assessment_id": assessment.id}, format="json")
        assert start.status_code == 201, start.data
        attempt_id = start.data["id"]
        # Student's own start payload is not masked.
        assert start.data["student"] == people["student2"].id
        saved = _client(people["student2"]).post(
            f"/api/attempts/{attempt_id}/page/1/save/",
            {"idempotency_key": uuid.uuid4().hex, "answers": [{
                "slot_number": 1,
                "answer_data": {"text": "Go around, flaps up."}}]},
            format="json")
        assert saved.status_code == 200, saved.data
        submit = _client(people["student2"]).post(
            f"/api/attempts/{attempt_id}/submit/",
            {"idempotency_key": uuid.uuid4().hex}, format="json")
        assert submit.status_code == 200, submit.data

        assign = _client(people["instructor"]).post(
            f"/api/assessments/{assessment.id}/assign-graders/", {
                "primary_grader_id": people["instructor"].id,
                "secondary_grader_id": people["grader2"].id,
                "attempt_id": attempt_id,
            }, format="json")
        assert assign.status_code == 201, assign.data

        first = _client(people["instructor"]).post(
            f"/api/attempts/{attempt_id}/manual-grade/",
            {"slot_number": 1, "fraction": "0.8"}, format="json")
        assert first.status_code == 200, first.data
        assert first.data["grading"]["parallel"][
            "reconciliation_status"] == "awaiting_second"
        assert first.data["attempt"]["total_score"] is None
        # Grader sees the anonymous label, not the student.
        assert first.data["attempt"]["student"] is None
        assert first.data["attempt"]["student_name"] == (
            f"Anonymous #{attempt_id}")

        # Independence: the secondary grader's review hides the
        # primary mark until both exist.
        review = _client(people["grader2"]).get(
            f"/api/attempts/{attempt_id}/review/")
        parallel = review.data["questions"][0]["parallel"]
        assert parallel["markings"][0]["score"] is None
        assert parallel["markings"][0]["marker_name"] == "Other grader"

        second = _client(people["grader2"]).post(
            f"/api/attempts/{attempt_id}/manual-grade/",
            {"slot_number": 1, "fraction": "0.7"}, format="json")
        assert second.status_code == 200, second.data
        # 16 vs 14 on 20 = exactly the 10% tolerance -> average 15.
        assert second.data["grading"]["parallel"][
            "reconciliation_status"] == "reconciled_average"
        assert second.data["grading"]["parallel"]["final_score"] == "15.00"
        assert Decimal(second.data["attempt"]["total_score"]) == Decimal("15.00")

        review = _client(people["grader2"]).get(
            f"/api/attempts/{attempt_id}/review/")
        parallel = review.data["questions"][0]["parallel"]
        scores = sorted(m["score"] for m in parallel["markings"])
        assert scores == ["14.00", "16.00"]
        assert parallel["final_score"] == "15.00"

    def test_blind_manual_grade_applies_immediately(self, offering, people):
        from assessment.models import ManualMarking

        paper = _assessment(offering, people, mode="blind")
        start = _client(people["student2"]).post("/api/attempts/start/", {
            "assessment_id": paper["assessment"].id}, format="json")
        attempt_id = start.data["id"]
        _client(people["student2"]).post(
            f"/api/attempts/{attempt_id}/page/1/save/",
            {"idempotency_key": uuid.uuid4().hex, "answers": [{
                "slot_number": 1,
                "answer_data": {"text": "Go around."}}]},
            format="json")
        _client(people["student2"]).post(
            f"/api/attempts/{attempt_id}/submit/",
            {"idempotency_key": uuid.uuid4().hex}, format="json")
        graded = _client(people["instructor"]).post(
            f"/api/attempts/{attempt_id}/manual-grade/",
            {"slot_number": 1, "fraction": "0.75"}, format="json")
        assert graded.status_code == 200, graded.data
        assert Decimal(graded.data["attempt"]["total_score"]) == Decimal("15.00")
        marking = ManualMarking.objects.get(
            attempt_answer__attempt_id=attempt_id)
        assert marking.is_blind is True
        assert marking.score == Decimal("15.00")


# ── E2: shuffle ───────────────────────────────────────────────────────

class TestShuffle:
    def _paper_orders(self, assessment, seed):
        from assessment.services.quiz_delivery_service import build_snapshot_data

        data = build_snapshot_data(assessment, seed=seed)
        questions = data["sections"][0]["questions"]
        return (
            [q["id"] for q in questions],
            {q["id"]: [o["id"] for o in q["options"]] for q in questions},
        )

    def test_shuffle_deterministic_per_seed_and_differs_across(
            self, offering, people):
        paper = _assessment(
            offering, people, mode="none",
            shuffle_q=True, shuffle_o=True, mcq_count=8)
        assessment = paper["assessment"]

        order_a, options_a = self._paper_orders(assessment, "seed-alpha")
        order_a2, options_a2 = self._paper_orders(assessment, "seed-alpha")
        assert order_a == order_a2
        assert options_a == options_a2

        orders, option_orders = set(), set()
        for seed in ("seed-alpha", "seed-beta", "seed-gamma", "seed-delta"):
            order, options = self._paper_orders(assessment, seed)
            orders.add(tuple(order))
            option_orders.add(tuple(
                tuple(options[qid]) for qid in sorted(options)))
            # Still a permutation of the same questions/options.
            assert sorted(order) == sorted(order_a)
            for option_ids in options.values():
                if option_ids:
                    assert sorted(option_ids) == ["a", "b", "c", "d"]
        assert len(orders) > 1, "different attempts must differ"
        assert len(option_orders) > 1, "option order must differ per attempt"

    def test_shuffle_off_keeps_authored_order(self, offering, people):
        paper = _assessment(
            offering, people, mode="none",
            shuffle_q=False, shuffle_o=False, mcq_count=4)
        order, options = self._paper_orders(paper["assessment"], "seed-x")
        expected = [paper["essay_v"].id] + [
            v.id for v in paper["mcq_versions"]]
        assert order == expected
        for v in paper["mcq_versions"]:
            assert options[v.id] == ["a", "b", "c", "d"]

    def test_layout_stable_and_grading_uses_option_ids(
            self, offering, people):
        paper = _assessment(
            offering, people, mode="none",
            shuffle_q=True, shuffle_o=True, mcq_count=4)
        assessment = paper["assessment"]
        student = _client(people["student2"])

        start = student.post("/api/attempts/start/", {
            "assessment_id": assessment.id}, format="json")
        assert start.status_code == 201, start.data
        attempt_id = start.data["id"]

        layout1 = student.get(f"/api/attempts/{attempt_id}/layout/")
        layout2 = student.get(f"/api/attempts/{attempt_id}/layout/")
        assert layout1.status_code == 200, layout1.data

        def option_orders(layout):
            return {
                slot["question"]["id"]: [
                    o["id"] for o in
                    slot["question"]["content"].get("options", [])]
                for page in layout.data["pages"] for slot in page["slots"]
            }

        # Resume/layout calls show the identical paper.
        assert option_orders(layout1) == option_orders(layout2)
        slots1 = [s["slot_number"] for p in layout1.data["pages"]
                  for s in p["slots"]]
        assert slots1 == sorted(slots1)

        # Snapshot (frozen at start) agrees with the layout order.
        snapshot_questions = start.data["snapshot"]["assessment_data"][
            "sections"][0]["questions"]
        for question in snapshot_questions:
            if question["options"]:
                assert [o["id"] for o in question["options"]] == (
                    option_orders(layout1)[question["id"]])

        # Answer every MCQ with the correct option *id*, wherever the
        # shuffle put it; grading must still award full marks.
        answers = []
        for page in layout1.data["pages"]:
            for slot in page["slots"]:
                if slot["question"]["question_type"] == "mcq_single":
                    answers.append({
                        "slot_number": slot["slot_number"],
                        "answer_data": {"selected_option_id": "b"},
                    })
        assert len(answers) == 4
        saved = student.post(
            f"/api/attempts/{attempt_id}/page/1/save/",
            {"idempotency_key": uuid.uuid4().hex, "answers": answers},
            format="json")
        assert saved.status_code == 200, saved.data
        submit = student.post(
            f"/api/attempts/{attempt_id}/submit/",
            {"idempotency_key": uuid.uuid4().hex}, format="json")
        assert submit.status_code == 200, submit.data
        # Essay pending manual grading, but the 4 MCQs scored 5 each:
        # check the per-answer scores directly.
        from assessment.models import AttemptAnswer

        mcq_scores = AttemptAnswer.objects.filter(
            attempt_id=attempt_id,
            question_version__in=paper["mcq_versions"],
        ).values_list("score", flat=True)
        assert sorted(mcq_scores) == [Decimal("5.00")] * 4
