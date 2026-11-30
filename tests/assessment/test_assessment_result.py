"""
Per-assessment result print/export — Unified Upgrade §5.1 / §5.2.

Covers the "Per-Assessment Result" matrix row (Student, Instructor,
Administrator → PDF, JSON → assessment name, score, rubric breakdown,
feedback, attempt history):

  * service (assessment.services.assessment_result_service) — the
    `aviatolms-assessment-result/1` document: score, per-question
    rubric breakdown, marker feedback, attempt history, moderation
    and appeal history, and the release gate.
  * redaction — the answer key lives *inside* QuestionVersion.content
    alongside the stem, so this suite asserts specific key values never
    appear in either format. This is the highest-value test here.
  * PDF  (assessment.services.assessment_result_pdf) — reportlab
    renderer over the same document.
  * API  — /api/assessments/{id}/result/ (self) and
    /api/assessments/{id}/result/{student_id}/ (staff), json|pdf,
    scope enforcement, rate limiting, FERPA guard wiring.
"""
import datetime
import json
import uuid
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser
from assessment.services import assessment_result_service as ars
from communications.models import AuditEvent
from core_platform import ferpa_guard

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

SELF_URL = "/api/assessments/{assessment_id}/result/"
STAFF_URL = "/api/assessments/{assessment_id}/result/{student_id}/"

ACCESS_EVENT = "user.record_accessed"
EXPORT_EVENT = "education_record.exported"
BURST_EVENT = "education_record.burst_alert"

#: Answer-key values planted in the fixture. None of these may ever
#: reach a result document or PDF.
SECRET_STEM = "Explain the difference between V1 and Vne."
KEY_TOKENS = (
    "THE-CORRECT-OPTION-B",   # option b's is_correct marker text
    "PARIS-ACCEPTABLE",       # fill_blank acceptable answer
    "SUGGESTED-ESSAY-ANSWER",  # essay suggested_answer
    "KEY-EXPLANATION",        # explanation / ObjectiveAnswerKey text
    "B612-PAIR-LEFT",         # matching pair answer
)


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
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


def _naive(day):
    """A naive datetime for the fixture's deadline columns."""
    return datetime.datetime.combine(day, datetime.time(12, 0))


@pytest.fixture
def instructor(db):
    return _user("rsinstructor", "instructor")


@pytest.fixture
def student(db):
    return _user("rsstudent", "student")


@pytest.fixture
def other_student(db):
    return _user("rsother", "student")


@pytest.fixture
def institution_admin(db):
    return _user("rsadmin", "institution_admin", is_staff=True)


@pytest.fixture
def env(db, instructor, student, other_student):
    """One assessment, two questions, a graded attempt + rubric.

    Question 1 is an essay with a rubric (2 criteria) and a manual
    marking carrying rubric scores, a general comment and inline
    comments. Question 2 is objective and carries an answer key —
    it is deliberately *not* separately marked, which is how
    objective items actually score in this platform.
    """
    from academic.models.course import Course, CourseOffering
    from academic.models.enrollment import Enrollment
    from academic.models.institution import (
        AcademicSession, Institution, Term,
    )
    from assessment.models import (
        Assessment, AssessmentAttempt, AttemptAnswer, ManualMarking,
        ObjectiveAnswerKey, Question, QuestionVersion, Rubric,
        RubricCriterion,
    )

    suffix = uuid.uuid4().hex[:6]
    institution = Institution.objects.create(
        name=f"RS Inst {suffix}", short_name=f"RS{suffix}")
    session = AcademicSession.objects.create(
        institution=institution, name="2026",
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 12, 31), is_current=True)
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"RS{suffix}",
        start_date=datetime.date(2026, 9, 1),
        end_date=datetime.date(2026, 12, 20),
        registration_open=datetime.date(2026, 8, 1),
        registration_close=datetime.date(2026, 9, 15),
        add_deadline=datetime.date(2027, 9, 10),
        drop_deadline=datetime.date(2027, 9, 20),
        grade_submission_deadline=datetime.date(2027, 12, 20))
    course = Course.objects.create(
        code=f"RS{suffix}", title="Results 101",
        institution=institution, credits=3)
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01", instructor=instructor,
        status="open", capacity=30)
    enrollment = Enrollment.objects.create(
        student=student, course_offering=offering, status="active",
        enrollment_source="test")
    Enrollment.objects.create(
        student=other_student, course_offering=offering,
        status="active", enrollment_source="test")

    assessment = Assessment.objects.create(
        course_offering=offering, title="Midterm Essay",
        total_points=Decimal("100.00"), passing_score_pct=Decimal("60.00"),
        time_limit_minutes=90, max_attempts=2,
        # Released results by default; gated tests flip this.
        show_results_after=True, status="published",
        created_by=instructor)

    essay_q = Question.objects.create(
        title="V1 vs Vne", question_type="essay",
        difficulty="advanced", owner=instructor, status="published")
    essay_v = QuestionVersion.objects.create(
        question=essay_q, version_number=1,
        points=Decimal("40.00"),
        content={
            "prompt": SECRET_STEM,
            "word_limit": 500,
            # Sensitive: the platform's model doc calls this out.
            "suggested_answer": "SUGGESTED-ESSAY-ANSWER",
            "explanation": "KEY-EXPLANATION",
            "rubric_id": None,
        })
    mcq_q = Question.objects.create(
        title="Capital", question_type="mcq_single",
        difficulty="beginner", owner=instructor, status="published")
    mcq_v = QuestionVersion.objects.create(
        question=mcq_q, version_number=1, points=Decimal("20.00"),
        content={
            "stem": "What is the capital?",
            "options": [
                {"id": "a", "text": "London", "is_correct": False},
                {"id": "b", "text": "THE-CORRECT-OPTION-B",
                 "is_correct": True},
            ],
            "explanation": "KEY-EXPLANATION",
        })
    # A fill_blank version carries the third leak shape
    # (acceptable_answers) and is answered by the student, so it
    # lands on the attempt and its content blob is genuinely walked
    # by the document builder.
    blank_q = Question.objects.create(
        title="Capital blank", question_type="fill_blank",
        difficulty="beginner", owner=instructor, status="published")
    blank_v = QuestionVersion.objects.create(
        question=blank_q, version_number=1, points=Decimal("10.00"),
        content={
            "stem_with_blanks": "The capital of France is {{0}}.",
            "acceptable_answers": [{"text": "PARIS-ACCEPTABLE",
                                    "is_exact": True}],
            "case_sensitive": True,
        })
    ObjectiveAnswerKey.objects.create(
        question_version=mcq_v,
        correct_answer={"selected_option_id": "b"},
        explanation="KEY-EXPLANATION")
    ObjectiveAnswerKey.objects.create(
        question_version=blank_v,
        correct_answer={"answers": [{"blank_index": 0,
                                     "text": "PARIS-ACCEPTABLE"}]},
        explanation="KEY-EXPLANATION")

    rubric = Rubric.objects.create(
        title="Essay Rubric", assessment=assessment,
        total_max_score=Decimal("40.00"), created_by=instructor)
    thesis = RubricCriterion.objects.create(
        rubric=rubric, name="Thesis", max_score=Decimal("20.00"),
        sort_order=0)
    evidence = RubricCriterion.objects.create(
        rubric=rubric, name="Evidence", max_score=Decimal("20.00"),
        sort_order=1)

    now = timezone.now()
    attempt = AssessmentAttempt.objects.create(
        assessment=assessment, student=student, attempt_number=1,
        status="submitted", started_at=now - datetime.timedelta(hours=2),
        deadline_at=now + datetime.timedelta(minutes=30),
        submitted_at=now - datetime.timedelta(minutes=90),
        accumulated_time_seconds=4200,
        total_score=Decimal("72.00"), percentage=Decimal("72.00"),
        passed=True)
    essay_answer = AttemptAnswer.objects.create(
        attempt=attempt, question_version=essay_v,
        section_order=0, question_order=0,
        answer_data={"text": "My essay body..."}, status="submitted",
        time_spent_seconds=3000)
    mcq_answer = AttemptAnswer.objects.create(
        attempt=attempt, question_version=mcq_v,
        section_order=0, question_order=1,
        answer_data={"selected_option_id": "b"}, status="submitted",
        time_spent_seconds=60)
    AttemptAnswer.objects.create(
        attempt=attempt, question_version=blank_v,
        section_order=0, question_order=2,
        answer_data={"answers": [{"blank_index": 0, "text": "Paris"}]},
        status="submitted", time_spent_seconds=45)
    marking = ManualMarking.objects.create(
        attempt_answer=essay_answer, marker=instructor,
        score=Decimal("32.00"), max_score=Decimal("40.00"),
        rubric_scores={str(thesis.id): "18.00", str(evidence.id): "14.00"},
        general_comment="Strong thesis; cite more sources.",
        inline_comments=[{"position": 12, "text": "Define Vne here."}],
        marked_at=now - datetime.timedelta(hours=1))

    return {
        "institution": institution, "term": term, "course": course,
        "offering": offering, "enrollment": enrollment,
        "assessment": assessment, "attempt": attempt,
        "essay_question": essay_q, "essay_version": essay_v,
        "mcq_version": mcq_v,        "essay_answer": essay_answer,
        "mcq_answer": mcq_answer, "blank_version": blank_v,
        "rubric": rubric,
        "thesis": thesis, "evidence": evidence,
        "marking": marking, "instructor": instructor,
        "student": student, "other_student": other_student,
    }


# ── Service: result document ────────────────────
class TestResultDocument:
    def _build(self, env, requester=None, student=None):
        from assessment.services import assessment_result_service as ars

        return ars.build_assessment_result(
            assessment=env["assessment"],
            student=student or env["student"],
            requester=requester or env["student"],
        )

    def test_document_shape(self, env):
        doc = self._build(env)

        assert doc["format"] == "aviatolms-assessment-result/1"
        assert doc["scope"] == "self"
        assert doc["assessment"]["title"] == "Midterm Essay"
        assert doc["assessment"]["course_code"] == env["course"].code
        assert doc["assessment"]["total_points"] == "100.00"
        assert doc["student"]["id"] == env["student"].id
        assert doc["attempt"]["attempt_number"] == 1
        assert doc["attempt"]["status"] == "submitted"
        assert doc["result"]["total_score"] == "72.00"
        assert doc["result"]["percentage"] == "72.00"
        assert doc["result"]["passed"] is True
        assert doc["results_released"] is True
        assert doc["generated_at"]

    def test_rubric_breakdown_and_feedback(self, env):
        doc = self._build(env)
        essay = next(
            q for q in doc["questions"]
            if q["answer_id"] == env["essay_answer"].id)

        assert essay["marked"] is True
        assert essay["earned_score"] == "32.00"
        assert essay["max_score"] == "40.00"
        assert essay["feedback"] == "Strong thesis; cite more sources."
        assert essay["marker"] == env["instructor"].get_full_name()
        # §5.1 "rubric breakdown": named criteria, not raw ids.
        breakdown = {b["criterion"]: b for b in essay["rubric_breakdown"]}
        assert set(breakdown) == {"Thesis", "Evidence"}
        assert breakdown["Thesis"]["earned"] == 18.0
        assert breakdown["Thesis"]["max"] == 20.0
        assert breakdown["Evidence"]["earned"] == 14.0
        # Inline comments ride along (Flexible Grading, Sprint 5).
        assert essay["inline_comments"][0]["text"] == "Define Vne here."

    def test_objective_question_reports_no_invented_score(self, env):
        """Objective items have no per-answer row — report that,
        don't fabricate a number the platform never stored."""
        doc = self._build(env)
        mcq = next(
            q for q in doc["questions"]
            if q["answer_id"] == env["mcq_answer"].id)

        assert mcq["marked"] is False
        assert mcq["earned_score"] is None
        assert mcq["points_available"] == "20.00"
        # 3 questions: 1 rubric-marked essay, 2 objective with no
        # per-answer row.
        assert doc["result"]["questions"] == 3
        assert doc["result"]["marked_questions"] == 1
        assert doc["result"]["unmarked_objective_questions"] == 2

    def test_attempt_history_lists_every_attempt(self, env):
        from assessment.models import AssessmentAttempt

        AssessmentAttempt.objects.create(
            assessment=env["assessment"], student=env["student"],
            attempt_number=2, status="submitted",
            deadline_at=timezone.now() + datetime.timedelta(minutes=5),
            submitted_at=timezone.now(),
            total_score=Decimal("85.00"), percentage=Decimal("85.00"),
            passed=True)

        doc = self._build(env)

        # Latest attempt is the document's subject; history is all of them.
        assert doc["attempt"]["attempt_number"] == 2
        assert [h["attempt_number"] for h in doc["attempt_history"]] == [1, 2]
        assert doc["attempt_history"][0]["total_score"] == "72.00"

    def test_moderation_and_appeal_history(self, env):
        from assessment.models import GradeAppeal, ModerationAction

        ModerationAction.objects.create(
            manual_marking=env["marking"],
            moderator=env["instructor"],
            action="override", reason="Recount of criterion 2",
            score_before=Decimal("30.00"), score_after=Decimal("32.00"))
        GradeAppeal.objects.create(
            attempt=env["attempt"], student=env["student"],
            reason="Evidence criterion misapplied",
            status="denied", original_score=Decimal("72.00"),
            appeal_deadline=timezone.now() + datetime.timedelta(days=7),
            review_notes="Re-mark confirmed correct.")

        doc = self._build(env)

        assert doc["moderation"][0]["action"] == "override"
        assert doc["moderation"][0]["score_before"] == "30.00"
        assert doc["moderation"][0]["score_after"] == "32.00"
        assert doc["appeals"][0]["status"] == "denied"
        assert doc["appeals"][0]["review_notes"]

    def test_secondary_marking_keeps_discrepancy_visible(self, env):
        """Double marking: the second score is shown, not averaged."""
        from assessment.models import ManualMarking

        ManualMarking.objects.create(
            attempt_answer=env["essay_answer"],
            marker=env["instructor"],
            score=Decimal("24.00"), max_score=Decimal("40.00"),
            is_secondary=True, discrepancy_flagged=True)

        doc = self._build(env)
        essay = next(
            q for q in doc["questions"]
            if q["answer_id"] == env["essay_answer"].id)

        assert essay["earned_score"] == "32.00"  # primary, unchanged
        assert essay["secondary_marking"]["earned_score"] == "24.00"
        assert essay["secondary_marking"]["discrepancy_flagged"] is True
        assert essay["discrepancy_flagged"] is False

    def test_defaults_to_highest_attempt_number(self, env):
        """A later attempt in progress must not displace the highest
        submitted one — 'latest' means the newest attempt, which is
        what a student asking for their result expects."""
        from assessment.models import AssessmentAttempt

        newer = AssessmentAttempt.objects.create(
            assessment=env["assessment"], student=env["student"],
            attempt_number=2, status="submitted",
            deadline_at=timezone.now(),
            total_score=Decimal("90.00"), percentage=Decimal("90.00"))
        # Attempt 1 (the fixture's, with the marking) is superseded.
        assert env["attempt"].attempt_number == 1

        doc = self._build(env)

        assert doc["attempt"]["attempt_id"] == newer.id
        assert doc["result"]["total_score"] == "90.00"
        # The essay lived on attempt 1, so this attempt has no
        # separately-marked question — reported, not invented.
        assert doc["questions"] == []
        assert doc["result"]["marked_questions"] == 0
        assert [h["attempt_number"] for h in doc["attempt_history"]] == [1, 2]

    def test_missing_attempt_raises_lookup_error(self, env, other_student):
        from assessment.models import AssessmentAttempt
        from assessment.services import assessment_result_service as ars

        AssessmentAttempt.objects.filter(
            assessment=env["assessment"], student=other_student).delete()
        with pytest.raises(LookupError):
            ars.build_assessment_result(
                assessment=env["assessment"], student=other_student,
                requester=env["instructor"])

    def test_attempt_belongs_to_other_student_rejected(self, env,
                                                       other_student):
        """Never render another student's attempt through a route
        that resolved a different subject."""
        from assessment.services import assessment_result_service as ars

        with pytest.raises(LookupError):
            ars.build_assessment_result(
                assessment=env["assessment"], student=other_student,
                requester=env["instructor"], attempt=env["attempt"])

    def test_specific_attempt_selectable(self, env):
        """An explicit attempt wins over the highest-numbered one."""
        from assessment.models import AssessmentAttempt
        from assessment.services import assessment_result_service as ars

        AssessmentAttempt.objects.create(
            assessment=env["assessment"], student=env["student"],
            attempt_number=2, status="submitted",
            deadline_at=timezone.now(), total_score=Decimal("90.00"))

        doc = ars.build_assessment_result(
            assessment=env["assessment"], student=env["student"],
            requester=env["instructor"], attempt=env["attempt"])

        assert doc["attempt"]["attempt_id"] == env["attempt"].id
        assert doc["result"]["total_score"] == "72.00"
        # The marking belongs to this attempt, so detail is present.
        assert doc["result"]["marked_questions"] == 1


class TestAnswerKeyNeverLeaks:
    """The result document is built from a whitelist, not by
    filtering a dump. The answer key lives *inside*
    QuestionVersion.content next to the stem, so a naive
    ``content`` copy would leak it — these tests pin that down.
    """

    @staticmethod
    def _doc(env, requester=None):
        from assessment.services import assessment_result_service as ars

        return ars.build_assessment_result(
            assessment=env["assessment"], student=env["student"],
            requester=requester or env["student"],
        )

    def test_no_key_values_anywhere_in_json(self, env):
        import json

        document = self._doc(env)
        blob = json.dumps(document, default=str)

        for token in KEY_TOKENS:
            assert token not in blob, (
                f"answer-key value {token!r} leaked into the result "
                "document")

    def test_no_key_values_in_a_staff_document_either(self, env):
        """Staff scope is not a licence to dump the key — the §5.1
        row is a student-facing result, not an authoring view."""
        import json

        blob = json.dumps(
            self._doc(env, requester=env["instructor"]), default=str)

        for token in KEY_TOKENS:
            assert token not in blob

    def test_stems_are_still_present(self, env):
        """Redaction must not over-redact: the student already saw
        the stem during the attempt, and a result without it is
        useless."""
        document = self._doc(env)
        stems = {q["stem"] for q in document["questions"]}

        assert SECRET_STEM in stems
        assert "What is the capital?" in stems
        # fill_blank carries its key in a different shape
        # (acceptable_answers); the blank prompt is still shown.
        assert any("{{0}}" in stem for stem in stems)

    def test_no_option_lists_or_correctness_flags(self, env):
        """The MCQ options (which carry is_correct) must not be
        reproduced at all — showing options invites inference."""
        document = self._doc(env)
        for question in document["questions"]:
            assert "options" not in question
            assert "is_correct" not in question
            assert "answer_data" not in question
            assert "content" not in question
            assert "correct_answer" not in question

    def test_student_answer_text_is_not_dumped(self, env):
        """The result is about the *mark*; the student's own essay
        text stays in the answers API, not in the printable."""
        document = self._doc(env)
        blob = str(document)

        assert "My essay body" not in blob

    def test_key_added_after_the_attempt_does_not_leak(self, env):
        """A key created after marking (the common case — keys are
        often finalised later) still must not appear."""
        from assessment.models import ObjectiveAnswerKey, QuestionVersion

        extra = QuestionVersion.objects.create(
            question=env["essay_question"], version_number=2,
            points=Decimal("40.00"),
            content={
                "prompt": SECRET_STEM,
                "acceptable_answers": [{"text": "PARIS-ACCEPTABLE"}],
            })
        ObjectiveAnswerKey.objects.create(
            question_version=extra,
            correct_answer={"text": "PARIS-ACCEPTABLE"},
            explanation="KEY-EXPLANATION",
            partial_credit_rules={"keyword": "PARIS-ACCEPTABLE"})

        import json
        blob = json.dumps(self._doc(env), default=str)
        for token in KEY_TOKENS:
            assert token not in blob

    def test_redaction_notice_is_present(self, env):
        document = self._doc(env)
        assert "not included" in document["redaction_notice"]


# ── PDF renderer ──────────────────────────────
class TestResultPdf:
    @staticmethod
    def _drawn_text(pdf: bytes) -> bytes:
        """All text-show literals concatenated (reportlab splits one
        line across several ``Tj`` runs)."""
        import re

        shown = re.findall(rb"\((?:[^()\\]|\\.)*\)\s*Tj", pdf)
        return b"".join(
            chunk[1:chunk.rindex(b")")] for chunk in shown
        ).replace(b"\\(", b"(").replace(b"\\)", b")")

    def _render(self, document):
        from reportlab.pdfgen import canvas as pdf_canvas

        from academic.services.education_record_pdf import NumberedCanvas
        from assessment.services.assessment_result_pdf import (
            render_assessment_result_pdf,
        )

        class PlainCanvas(NumberedCanvas):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.setPageCompression(0)

        assert issubclass(PlainCanvas, pdf_canvas.Canvas)
        return render_assessment_result_pdf(
            document, canvasmaker=PlainCanvas)

    def _document(self, env):
        from assessment.services import assessment_result_service as ars

        return ars.build_assessment_result(
            assessment=env["assessment"], student=env["student"],
            requester=env["student"])

    def test_renders_every_matrix_column(self, env):
        """§5.1: assessment name, score, rubric breakdown, feedback,
        attempt history — all present in the printable."""
        pdf = self._render(self._document(env))
        drawn = self._drawn_text(pdf)

        assert pdf.startswith(b"%PDF-")
        assert b"Assessment Result" in drawn
        assert b"Midterm Essay" in drawn           # assessment name
        assert b"72.00" in drawn                   # score
        assert b"Thesis" in drawn and b"Evidence" in drawn  # rubric
        assert b"Strong thesis" in drawn           # feedback
        assert b"Attempt History" in drawn         # attempt history
        assert env["student"].get_full_name().encode() in drawn
        assert b"CONFIDENTIAL" in drawn
        assert b"FERPA" in drawn
        import re
        assert re.search(rb"Page 1 of \d+", pdf)

    def test_pdf_carries_no_answer_key(self, env):
        """The PDF is the artefact that leaves the building — the
        redaction guarantee must hold there too, not just in JSON."""
        drawn = self._render(self._document(env))

        for token in KEY_TOKENS:
            assert token.encode() not in drawn, (
                f"answer-key value {token!r} leaked into the result PDF")

    def test_renders_moderation_and_appeals_when_present(self, env):
        from assessment.models import GradeAppeal, ModerationAction
        from assessment.services import assessment_result_service as ars

        ModerationAction.objects.create(
            manual_marking=env["marking"], moderator=env["instructor"],
            action="override", reason="Recount", score_before=Decimal("30.00"),
            score_after=Decimal("32.00"))
        GradeAppeal.objects.create(
            attempt=env["attempt"], student=env["student"],
            reason="Criterion misapplied", status="upheld",
            original_score=Decimal("72.00"), revised_score=Decimal("76.00"),
            appeal_deadline=timezone.now() + datetime.timedelta(days=7))

        document = ars.build_assessment_result(
            assessment=env["assessment"], student=env["student"],
            requester=env["student"])
        drawn = self._drawn_text(self._render(document))

        assert b"Moderation Actions" in drawn
        assert b"Recount" in drawn
        assert b"Grade Appeals" in drawn
        assert b"upheld" in drawn

    def test_omits_empty_sections(self, env):
        """No moderation/appeal history means no empty headings."""
        drawn = self._drawn_text(self._render(self._document(env)))

        assert b"Moderation Actions" not in drawn
        assert b"Grade Appeals" not in drawn

    def test_escapes_markup_in_marker_text(self, env):
        """Marker comments are free text — markup must not break
        the render or leak entity syntax."""
        env["marking"].general_comment = "Cite <i>R&D</i> & more"
        env["marking"].save(update_fields=["general_comment"])

        drawn = self._drawn_text(self._render(self._document(env)))

        assert b"R&D" in drawn
        assert b"<i>" in drawn
        assert b"&amp;" not in drawn
        assert b"&lt;" not in drawn


# ── Release gate ────────────────────────────────
class TestReleaseGate:
    def _build(self, env, requester, student=None):
        from assessment.services import assessment_result_service as ars

        return ars.build_assessment_result(
            assessment=env["assessment"],
            student=student or env["student"],
            requester=requester,
        )

    def test_unreleased_result_denied_to_student(self, env):
        from assessment.services import assessment_result_service as ars

        assessment = env["assessment"]
        assessment.show_results_after = False
        assessment.save(update_fields=["show_results_after"])

        with pytest.raises(ars.ResultNotReleased) as excinfo:
            self._build(env, env["student"])
        assert "not released" in str(excinfo.value).lower()
        assert excinfo.value.reason

    def test_unreleased_result_still_visible_to_staff(self, env):
        """The marker is not gated by the student release rule."""
        assessment = env["assessment"]
        assessment.show_results_after = False
        assessment.save(update_fields=["show_results_after"])

        doc = self._build(env, env["instructor"])

        assert doc["scope"] == "staff"
        assert doc["results_released"] is False
        assert doc["result"]["total_score"] == "72.00"

    def test_hide_exception_withdraws_a_released_result(self, env):
        from assessment.models import AssessmentException
        from assessment.services import assessment_result_service as ars

        AssessmentException.objects.create(
            assessment=env["assessment"], student=env["student"],
            extra_attempts=0,
            hide_results_at=timezone.now() - datetime.timedelta(minutes=1),
            granted_by=env["instructor"])

        with pytest.raises(ars.ResultNotReleased):
            self._build(env, env["student"])
        # Staff can still read it.
        assert self._build(env, env["instructor"])["scope"] == "staff"

    def test_show_exception_releases_early(self, env):
        assessment = env["assessment"]
        assessment.show_results_after = False
        assessment.save(update_fields=["show_results_after"])
        from assessment.models import AssessmentException

        AssessmentException.objects.create(
            assessment=assessment, student=env["student"],
            extra_attempts=0,
            show_results_at=timezone.now() - datetime.timedelta(minutes=1),
            granted_by=env["instructor"])

        doc = self._build(env, env["student"])

        assert doc["results_released"] is True
        assert "instructor" in doc["release_reason"].lower()


# ── API: self-service route ────────────────────────
class TestSelfEndpoint:
    def test_json_served_and_logged(self, env, student):
        url = SELF_URL.format(assessment_id=env["assessment"].id)
        response = _client(student).get(url)

        assert response.status_code == 200
        assert response.data["format"] == ars.DOCUMENT_FORMAT
        assert response.data["scope"] == "self"
        assert response.data["result"]["total_score"] == "72.00"

        events = AuditEvent.objects.filter(action=ACCESS_EVENT)
        assert events.count() == 1
        event = events.first()
        assert event.actor_id == student.id
        assert event.target_id == str(student.id)
        assert event.metadata["record_type"] == "assessment_result"
        assert event.metadata["scope"] == "self"
        assert event.metadata["assessment_id"] == env["assessment"].id
        # The read carries this window's counters — triage source.
        assert event.metadata["access_frequency"]["actor_accesses"] == 1

    def test_json_is_a_read_not_an_export(self, env, student):
        _client(student).get(
            SELF_URL.format(assessment_id=env["assessment"].id))

        assert not AuditEvent.objects.filter(
            action=EXPORT_EVENT).exists()

    def test_pdf_served_as_attachment_and_logged(self, env, student):
        url = SELF_URL.format(assessment_id=env["assessment"].id)
        response = _client(student).get(url, {"format": "pdf"})

        assert response.status_code == 200
        assert response["Content-Type"] == "application/pdf"
        assert response["Content-Disposition"].startswith("attachment")
        assert response.content.startswith(b"%PDF")

        events = AuditEvent.objects.filter(action=EXPORT_EVENT)
        assert events.count() == 1
        assert events.first().metadata["record_type"] == (
            "assessment_result")
        assert events.first().metadata["export_frequency"][
            "actor_exports"] == 1
        assert not AuditEvent.objects.filter(action=ACCESS_EVENT).exists()

    def test_attempt_query_param_selects_earlier_attempt(self, env,
                                                         student):
        from assessment.models import AssessmentAttempt

        AssessmentAttempt.objects.create(
            assessment=env["assessment"], student=student,
            attempt_number=2, status="submitted",
            deadline_at=timezone.now(), submitted_at=timezone.now(),
            total_score=Decimal("90.00"))
        url = SELF_URL.format(assessment_id=env["assessment"].id)

        response = _client(student).get(url, {"attempt": 1})

        assert response.status_code == 200
        assert response.data["attempt"]["attempt_number"] == 1
        assert response.data["result"]["total_score"] == "72.00"

    def test_unknown_attempt_number_404(self, env, student):
        response = _client(student).get(
            SELF_URL.format(assessment_id=env["assessment"].id),
            {"attempt": 7})
        assert response.status_code == 404

    @pytest.mark.parametrize("bad", ["latest", "1.5", ""])
    def test_non_integer_attempt_handled(self, env, student, bad):
        """A typo cannot silently show a different attempt; the empty
        string means "use the default"."""
        url = SELF_URL.format(assessment_id=env["assessment"].id)
        response = _client(student).get(url, {"attempt": bad})

        if bad == "":
            assert response.status_code == 200
        else:
            assert response.status_code == 400
            assert "integer" in response.data["detail"]

    def test_student_answer_text_is_not_in_the_json(self, env, student):
        """The route returns the document built by the service, so
        the redaction guarantee holds over HTTP too."""
        response = _client(student).get(
            SELF_URL.format(assessment_id=env["assessment"].id))

        body = json.dumps(response.data)
        for token in KEY_TOKENS:
            assert token not in body
        assert "My essay body" not in body

    def test_caller_with_no_attempt_gets_404_not_a_record(
            self, env, other_student):
        """other_student is enrolled but never took the assessment.
        The route is always the caller's *own* record, so there is
        nothing to disclose — the answer is 'no attempt', never
        someone else's result."""
        response = _client(other_student).get(
            SELF_URL.format(assessment_id=env["assessment"].id))

        assert response.status_code == 404
        assert "attempt" in response.data["detail"].lower()
        assert not AuditEvent.objects.filter(
            action=ACCESS_EVENT).exists()

    def test_own_result_readable_after_unenrolling(self, env, student):
        """A student's own record is theirs whether or not they are
        still enrolled — withdrawal does not erase a FERPA-protected
        result they earned."""
        from academic.models import Enrollment

        Enrollment.objects.filter(
            student=student, course_offering=env["offering"]).delete()
        response = _client(student).get(
            SELF_URL.format(assessment_id=env["assessment"].id))

        assert response.status_code == 200
        assert response.data["scope"] == "self"
        assert response.data["student"]["id"] == student.id

    def test_unknown_assessment_404(self, student):
        response = _client(student).get(
            SELF_URL.format(assessment_id=999999))
        assert response.status_code == 404

    def test_unauthenticated(self):
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        response = c.get(SELF_URL.format(assessment_id=1))
        assert response.status_code in (401, 403)


# ── API: staff route ──────────────────────────────
class TestStaffEndpoint:
    def _url(self, env, student=None):
        return STAFF_URL.format(
            assessment_id=env["assessment"].id,
            student_id=(student or env["student"]).id)

    def test_instructor_reads_and_logs_staff_scope(self, env, instructor,
                                                   student):
        response = _client(instructor).get(self._url(env))

        assert response.status_code == 200
        assert response.data["scope"] == "staff"
        assert response.data["student"]["id"] == student.id
        event = AuditEvent.objects.filter(action=ACCESS_EVENT).first()
        assert event.actor_id == instructor.id
        assert event.target_id == str(student.id)
        assert event.metadata["scope"] == "staff"

    def test_institution_admin_allowed(self, env, institution_admin, student):
        response = _client(institution_admin).get(self._url(env))

        assert response.status_code == 200
        assert response.data["scope"] == "staff"

    def test_unrelated_instructor_denied(self, env, student):
        """Not the offering's instructor, no teaching assignment, not
        an admin: no legitimate educational interest."""
        outsider = _user("rsoutsider", "instructor")
        response = _client(outsider).get(self._url(env))

        assert response.status_code == 403
        assert "legitimate educational interest" in (
            response.data["detail"])
        # Scope denial short-circuits before the guard and the
        # audit call, so it leaves no record-access event behind:
        # only the release-gate denial is audited (it is a denial
        # *of an entitled* caller, which is the useful signal).
        assert not AuditEvent.objects.filter(
            action=ACCESS_EVENT).exists()

    def test_student_cannot_read_another_student(self, env,
                                                 other_student):
        """The route is the *staff* route: ASSESSMENT_VIEW is a
        student permission too, so scope enforcement has to be in the
        view. Either a denial or a miss — never another student's
        data."""
        response = _client(other_student).get(self._url(env))

        assert response.status_code in (403, 404)
        assert not AuditEvent.objects.filter(
            action=ACCESS_EVENT).exists()

    def test_self_via_staff_route_is_self_scope(self, env, student):
        """A student hitting /result/{own_id}/ gets self semantics —
        the release gate applies even though the URL looks like a
        staff route."""
        response = _client(student).get(self._url(env, student))

        assert response.status_code == 200
        assert response.data["scope"] == "self"

    def test_both_routes_agree_for_an_unenrolled_caller(self, env,
                                                        student):
        """The two routes must not disagree about a student's access
        to their own record — an enrollment rule on one and not the
        other would make the stricter route bypassable rather than
        protective."""
        from academic.models import Enrollment

        Enrollment.objects.filter(
            student=student, course_offering=env["offering"]).delete()
        via_staff = _client(student).get(self._url(env))
        via_self = _client(student).get(
            SELF_URL.format(assessment_id=env["assessment"].id))

        assert via_staff.status_code == 200
        assert via_self.status_code == 200
        assert via_staff.data["scope"] == via_self.data["scope"] == "self"

    def test_export_logged_for_staff_scope(self, env, instructor):
        response = _client(instructor).get(
            self._url(env), {"format": "pdf"})

        assert response.status_code == 200
        event = AuditEvent.objects.filter(action=EXPORT_EVENT).first()
        assert event.metadata["scope"] == "staff"
        assert event.metadata["viewer_role"] == "instructor"

    def test_unknown_student_404(self, env, instructor):
        response = _client(instructor).get(STAFF_URL.format(
            assessment_id=env["assessment"].id, student_id=999999))
        assert response.status_code == 404


class TestFormatAndGate:
    """§5.1's Per-Assessment row is PDF + JSON only, so an unknown
    format is a 400 naming the supported set — not a silent fall back
    to JSON, which would turn a download link typo into an inline
    read of a FERPA record."""

    @pytest.mark.parametrize("fmt", ["csv", "xlsx", "html", "docx"])
    def test_unsupported_format_400(self, env, student, fmt):
        response = _client(student).get(
            SELF_URL.format(assessment_id=env["assessment"].id),
            {"format": fmt})

        assert response.status_code == 400
        assert "json" in response.data["detail"]
        assert "pdf" in response.data["detail"]

    def test_uppercase_format_accepted(self, env, student):
        """?format=PDF is the same request as ?format=pdf."""
        response = _client(student).get(
            SELF_URL.format(assessment_id=env["assessment"].id),
            {"format": "PDF"})
        assert response.status_code == 200
        assert response["Content-Type"] == "application/pdf"

    def test_unreleased_result_403_with_reason(self, env, student):
        """The release gate is the service's, enforced over HTTP too:
        a 403 carrying the reason, never a partial document."""
        assessment = env["assessment"]
        assessment.show_results_after = False
        assessment.save(update_fields=["show_results_after"])

        response = _client(student).get(
            SELF_URL.format(assessment_id=assessment.id))

        assert response.status_code == 403
        assert "not released" in response.data["detail"].lower()
        event = AuditEvent.objects.filter(action=ACCESS_EVENT).first()
        assert event.metadata["denied"] == "results_not_released"
        assert event.metadata["reason"]
        # Nothing of the record itself is in the response or the
        # denial event's metadata.
        assert "result" not in (event.metadata or {})

    def test_gate_is_per_student(self, env, instructor, student,
                                 other_student):
        """Withdrawing one student's results must not hide another's:
        the exception row is scoped to its subject."""
        from assessment.models import AssessmentAttempt, AssessmentException

        AssessmentAttempt.objects.create(
            assessment=env["assessment"], student=other_student,
            attempt_number=1, status="submitted",
            started_at=timezone.now(), submitted_at=timezone.now(),
            deadline_at=timezone.now(), total_score=Decimal("55.00"),
            percentage=Decimal("55.00"))
        AssessmentException.objects.create(
            assessment=env["assessment"], student=student,
            extra_attempts=0,
            hide_results_at=timezone.now() - datetime.timedelta(minutes=1),
            granted_by=instructor)
        url_for = lambda target: STAFF_URL.format(
            assessment_id=env["assessment"].id,
            student_id=target.id)

        withdrawn = _client(student).get(url_for(student))
        neighbour = _client(other_student).get(url_for(other_student))
        # Staff are not gated by the student release rule at all.
        staff_view = _client(instructor).get(url_for(student))

        assert withdrawn.status_code == 403
        assert neighbour.status_code == 200
        assert neighbour.data["results_released"] is True
        assert staff_view.status_code == 200
        assert staff_view.data["results_released"] is False


# ── FERPA burst wiring ────────────────────────
class _DeadCache:
    """Cache backend that is always down."""

    def add(self, *args, **kwargs):
        raise ConnectionError("redis down")

    def incr(self, *args, **kwargs):
        raise ConnectionError("redis down")


def _allow_limiter(monkeypatch):
    """Open the render bucket so a burst reaches the guard.

    The guard's own thresholds (50 reads / 10 exports) are what is
    under test, and the 30/min bucket would 429 first — same
    convention as the education-record and attendance burst tests.
    """
    from assessment.api import assessment_result_views as views

    monkeypatch.setattr(
        views, "check_rate_limit", lambda request, key: (True, 0))


class TestBurstAlerts:
    def test_staff_read_burst_alerts_on_actor_and_student(
            self, env, instructor, student, monkeypatch):
        _allow_limiter(monkeypatch)
        url = STAFF_URL.format(
            assessment_id=env["assessment"].id, student_id=student.id)
        client = _client(instructor)
        for _ in range(ferpa_guard.ACCESS_BURST_THRESHOLD):
            assert client.get(url).status_code == 200

        alerts = AuditEvent.objects.filter(action=BURST_EVENT)
        assert {a.metadata["kind"] for a in alerts} == {
            "read_actor", "read_student"}
        # Two thresholds, two counts: the subject trips first.
        student_alert = next(
            a for a in alerts if a.metadata["kind"] == "read_student")
        assert student_alert.target_id == str(student.id)
        assert student_alert.metadata["count"] == (
            ferpa_guard.STUDENT_ACCESS_BURST_THRESHOLD)
        actor_alert = next(
            a for a in alerts if a.metadata["kind"] == "read_actor")
        assert actor_alert.metadata["count"] == (
            ferpa_guard.ACCESS_BURST_THRESHOLD)
        # Attribution contract for a per-student read: the *subject*
        # is the target (who was exposed), the official is actor_id.
        # Only bulk alerts target the actor themself.
        assert actor_alert.target_id == str(student.id)
        assert actor_alert.actor_id == instructor.id
        assert "runbook" in actor_alert.metadata

    def test_self_read_burst_alerts(self, env, student, monkeypatch):
        """student == actor here, so both latch ids belong to the
        same person and both fire."""
        _allow_limiter(monkeypatch)
        url = SELF_URL.format(assessment_id=env["assessment"].id)
        client = _client(student)
        for _ in range(ferpa_guard.ACCESS_BURST_THRESHOLD):
            assert client.get(url).status_code == 200

        alerts = AuditEvent.objects.filter(action=BURST_EVENT)
        assert {a.metadata["kind"] for a in alerts} == {
            "read_actor", "read_student"}

    def test_latch_holds_one_alert_per_window(self, env, student,
                                              monkeypatch):
        """Past the threshold the counter keeps climbing and auditing,
        but the alert latches: one per window per latch id, so a
        1000-read sweep is one page worth of signal, not a thousand."""
        _allow_limiter(monkeypatch)
        url = SELF_URL.format(assessment_id=env["assessment"].id)
        client = _client(student)
        for _ in range(ferpa_guard.ACCESS_BURST_THRESHOLD * 2):
            assert client.get(url).status_code == 200

        assert AuditEvent.objects.filter(
            action=BURST_EVENT, metadata__kind="read_actor").count() == 1
        assert AuditEvent.objects.filter(
            action=ACCESS_EVENT).count() == (
            ferpa_guard.ACCESS_BURST_THRESHOLD * 2)

    def test_export_burst_alerts(self, env, student, monkeypatch):
        _allow_limiter(monkeypatch)
        url = SELF_URL.format(assessment_id=env["assessment"].id)
        client = _client(student)
        for _ in range(ferpa_guard.EXPORT_BURST_THRESHOLD):
            assert client.get(
                url, {"format": "pdf"}).status_code == 200

        alerts = AuditEvent.objects.filter(action=BURST_EVENT)
        assert alerts.count() == 1
        assert alerts.first().metadata["kind"] == "export"
        assert alerts.first().metadata["count"] == (
            ferpa_guard.EXPORT_BURST_THRESHOLD)

    def test_downloads_trip_the_export_budget_not_the_read_one(
            self, env, student, monkeypatch):
        """A download is the export path: it draws ``actor_export``
        (threshold 10) rather than ``actor_read`` (threshold 50), so
        ten PDFs alert while ten JSON reads would not — the tighter
        budget on the scarier action. Note the export path does *not*
        also draw the read budget: an export is not logged as a
        record_access, and the two trails stay distinct."""
        _allow_limiter(monkeypatch)
        url = SELF_URL.format(assessment_id=env["assessment"].id)
        client = _client(student)
        for _ in range(ferpa_guard.EXPORT_BURST_THRESHOLD):
            assert client.get(
                url, {"format": "pdf"}).status_code == 200

        alerts = AuditEvent.objects.filter(action=BURST_EVENT)
        assert {a.metadata["kind"] for a in alerts} == {"export"}
        assert alerts.first().metadata["count"] == (
            ferpa_guard.EXPORT_BURST_THRESHOLD)
        assert not AuditEvent.objects.filter(
            action=ACCESS_EVENT).exists()

    def test_result_and_roster_exports_share_one_export_budget(
            self, env, instructor, student, monkeypatch):
        """Rotating *document types* cannot dilute an export burst:
        the per-student result PDF and the bulk attendance roster both
        draw ``actor_export``, so 9 + 1 trips the alert."""
        _allow_limiter(monkeypatch)
        from academic.api import attendance_report_views as att_views

        monkeypatch.setattr(
            att_views, "check_rate_limit", lambda request, key: (True, 0))
        client = _client(instructor)
        result_url = STAFF_URL.format(
            assessment_id=env["assessment"].id, student_id=student.id)
        for _ in range(ferpa_guard.EXPORT_BURST_THRESHOLD - 1):
            assert client.get(
                result_url, {"format": "pdf"}).status_code == 200

        roster_url = (
            f"/api/courses/{env['offering'].id}/attendance/print/")
        assert client.get(
            roster_url, {"format": "csv"}).status_code == 200

        alerts = AuditEvent.objects.filter(action=BURST_EVENT)
        assert alerts.count() == 1
        assert alerts.first().metadata["kind"] == "export"
        assert alerts.first().metadata["count"] == (
            ferpa_guard.EXPORT_BURST_THRESHOLD)

    def test_rotating_students_shares_one_actor_budget(
            self, env, instructor, student, other_student, monkeypatch):
        """Half the reads on one student, half on another: neither
        crosses the per-student threshold (30), but the official
        crossed their own (50) — which is exactly the pattern the
        shared actor budget catches."""
        from assessment.models import AssessmentAttempt

        AssessmentAttempt.objects.create(
            assessment=env["assessment"], student=other_student,
            attempt_number=1, status="submitted",
            started_at=timezone.now(), submitted_at=timezone.now(),
            deadline_at=timezone.now(),
            total_score=Decimal("55.00"),
            percentage=Decimal("55.00"))
        _allow_limiter(monkeypatch)
        client = _client(instructor)
        half = ferpa_guard.ACCESS_BURST_THRESHOLD // 2
        for target, count in ((student, half),
                              (other_student,
                               ferpa_guard.ACCESS_BURST_THRESHOLD - half)):
            url = STAFF_URL.format(
                assessment_id=env["assessment"].id,
                student_id=target.id)
            for _ in range(count):
                assert client.get(url).status_code == 200

        alerts = AuditEvent.objects.filter(action=BURST_EVENT)
        assert {a.metadata["kind"] for a in alerts} == {"read_actor"}
        assert alerts.first().metadata["count"] == (
            ferpa_guard.ACCESS_BURST_THRESHOLD)

    def test_rotating_endpoints_cannot_dilute_the_budget(
            self, env, instructor, monkeypatch):
        """Result reads and grade-record reads draw one actor budget."""
        _allow_limiter(monkeypatch)
        client = _client(instructor)
        half = ferpa_guard.ACCESS_BURST_THRESHOLD // 2
        url = STAFF_URL.format(
            assessment_id=env["assessment"].id,
            student_id=env["student"].id)
        for _ in range(half):
            assert client.get(url).status_code == 200
        for _ in range(ferpa_guard.ACCESS_BURST_THRESHOLD - half):
            assert client.get("/api/grade-records/").status_code == 200

        alerts = AuditEvent.objects.filter(action=BURST_EVENT)
        assert alerts.count() == 1
        assert alerts.first().metadata["kind"] == "read_actor"


# ── Rate limiting ──────────────────────────────
class TestRateLimiting:
    """The render bucket is a cost guard (assembling + rendering the
    document is the expensive part). It runs *before* authorization,
    so an exhausted caller learns nothing about scope or records."""

    def test_bucket_exhausted_429(self, env, instructor, monkeypatch):
        from assessment.api import assessment_result_views as views

        def deny(request, limit_key):
            assert limit_key == "assessment_result"
            return False, 45

        monkeypatch.setattr(views, "check_rate_limit", deny)
        response = _client(instructor).get(STAFF_URL.format(
            assessment_id=env["assessment"].id,
            student_id=env["student"].id))

        assert response.status_code == 429
        assert response.get("Retry-After") == "45"
        # The 429 is a plain JsonResponse (RFC 7807 problem body),
        # not a DRF Response — .data is not available.
        body = json.loads(response.content)
        assert "assessment result" in body["detail"].lower()

    def test_rate_limit_runs_before_any_db_lookup(self, env, student,
                                                  monkeypatch):
        """An exhausted caller gets 429 even for ids that do not
        exist: the limiter answers before ``get_object_or_404``, so
        the response leaks nothing about which ids are real and costs
        no queries."""
        from assessment.api import assessment_result_views as views

        monkeypatch.setattr(
            views, "check_rate_limit", lambda r, k: (False, 60))
        response = _client(student).get(STAFF_URL.format(
            assessment_id=999999, student_id=999999))

        assert response.status_code == 429
        assert not AuditEvent.objects.filter(
            action=ACCESS_EVENT).exists()

    def test_limiter_runs_after_format_validation(self, env, student,
                                                  monkeypatch):
        """A bad format is a client error, not load — answering it
        must not consume the render budget."""
        from assessment.api import assessment_result_views as views

        calls = []

        def record(request, limit_key):
            calls.append(limit_key)
            return True, 0

        monkeypatch.setattr(views, "check_rate_limit", record)
        response = _client(student).get(
            SELF_URL.format(assessment_id=env["assessment"].id),
            {"format": "csv"})

        assert response.status_code == 400
        assert calls == []

    def test_denied_scope_does_not_move_the_guard_counters(
            self, env, student, monkeypatch):
        """An outsider's repeated denial must not tip anyone over a
        burst threshold — the guard is not called for a 403."""
        _allow_limiter(monkeypatch)
        outsider = _user("rsoutburst", "instructor")
        url = STAFF_URL.format(
            assessment_id=env["assessment"].id,
            student_id=env["student"].id)
        for _ in range(5):
            assert _client(outsider).get(url).status_code == 403

        assert not AuditEvent.objects.filter(
            action=ACCESS_EVENT).exists()
        assert not AuditEvent.objects.filter(
            action=BURST_EVENT).exists()


# ── Fail-open wiring ──────────────────────────
class TestWiringFailOpen:
    """Neither the frequency counters nor the audit trail may take
    the endpoint down: a FERPA *monitoring* outage is not a reason to
    refuse a student their own record (runbook §5)."""

    def test_cache_down_never_blocks(self, env, student, monkeypatch):
        monkeypatch.setattr(ferpa_guard, "cache", _DeadCache())
        response = _client(student).get(
            SELF_URL.format(assessment_id=env["assessment"].id))

        assert response.status_code == 200
        assert not AuditEvent.objects.filter(
            action=BURST_EVENT).exists()
        # Still audited, with a counter of 1 instead of a real window
        # count — fail-open, not fail-silent.
        event = AuditEvent.objects.filter(action=ACCESS_EVENT).first()
        assert event.metadata["access_frequency"]["actor_accesses"] == 1

    def test_audit_down_never_breaks_the_read(self, env, student,
                                              monkeypatch):
        from core_platform.audit import AuditLogger

        def boom(*args, **kwargs):
            raise RuntimeError("audit pipeline down")

        monkeypatch.setattr(AuditLogger, "log", boom)
        response = _client(student).get(
            SELF_URL.format(assessment_id=env["assessment"].id))

        assert response.status_code == 200
        assert response.data["result"]["total_score"] == "72.00"

    def test_audit_down_never_breaks_the_export(self, env, student,
                                                monkeypatch):
        from core_platform.audit import AuditLogger

        def boom(*args, **kwargs):
            raise RuntimeError("audit pipeline down")

        monkeypatch.setattr(AuditLogger, "log", boom)
        response = _client(student).get(
            SELF_URL.format(assessment_id=env["assessment"].id),
            {"format": "pdf"})

        assert response.status_code == 200
        assert response.content.startswith(b"%PDF")

    def test_pdf_render_failure_is_500_not_a_leak(self, env, student,
                                                  monkeypatch):
        """If rendering blows up the caller gets an error page, not a
        half-written body or a traceback."""
        from assessment.api import assessment_result_views as views

        def explode(document):
            raise RuntimeError("reportlab exploded")

        monkeypatch.setattr(views, "render_assessment_result_pdf",
                            explode)
        response = _client(student).get(
            SELF_URL.format(assessment_id=env["assessment"].id),
            {"format": "pdf"})

        assert response.status_code == 500
        assert "72.00" not in str(response.data)
        assert "reportlab" not in str(response.data)


