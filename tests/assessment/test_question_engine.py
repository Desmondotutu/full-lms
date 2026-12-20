"""Phase 1 tests: question bank versions, engine behaviours, types, import/export."""
import uuid
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser
from assessment.models import (
    ObjectiveAnswerKey,
    Question,
    QuestionAnswer,
    QuestionAttemptStep,
    QuestionBankEntry,
    QuestionCategory,
    QuestionReference,
    QuestionSetReference,
    QuestionUsage,
    QuestionVersion,
)
from assessment.services import question_engine
from assessment.services.question_import_export import (
    export_questions,
    import_questions,
    parse_gift,
)

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "Phase1Test123!"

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


def _make_version(qtype="mcq_single", *, points="2.00", answers=None,
                  key=None, content=None, status="ready"):
    question = Question.objects.create(
        title=f"{qtype} test", question_type=qtype, status="published",
    )
    version = QuestionVersion.objects.create(
        question=question, version_number=1,
        content=content or {"stem": "Question stem?"},
        points=Decimal(points), status=status,
    )
    for index, row in enumerate(answers or []):
        QuestionAnswer.objects.create(
            question_version=version, answer=row["answer"],
            fraction=Decimal(str(row.get("fraction", 0))),
            feedback=row.get("feedback", ""), sort_order=index,
        )
    if key is not None:
        ObjectiveAnswerKey.objects.create(
            question_version=version, correct_answer=key,
            explanation="Because.",
        )
    return question, version


@pytest.fixture
def instructor(db):
    return _user("p1inst", "instructor")


@pytest.fixture
def student(db):
    return _user("p1student", "student")


class TestBankVersions:
    def test_new_version_is_draft_and_publish_hides_old_ready(self, instructor):
        category = QuestionCategory.objects.create(
            name="Aviation", code=f"AV{uuid.uuid4().hex[:4]}",
            context_type="course", context_id=7, sharing=True,
        )
        entry = QuestionBankEntry.objects.create(
            category=category, idnumber="AV-001", owner=instructor,
        )
        v1 = entry.new_version({"stem": "v1"}, question_type="mcq_single", user=instructor)
        assert v1.status == "draft"
        entry.publish_version(v1, user=instructor)
        v1.refresh_from_db()
        assert v1.status == "ready"
        assert entry.status == "ready"

        v2 = entry.new_version({"stem": "v2"}, question_type="mcq_single", user=instructor)
        assert v2.version_number == 2
        assert entry.versions.filter(status="ready").count() == 1
        entry.publish_version(v2, user=instructor)
        v1.refresh_from_db()
        v2.refresh_from_db()
        assert v1.status == "hidden"
        assert v2.status == "ready"
        assert v1.content == {"stem": "v1"}
        assert entry.question.current_version_number == 2

    def test_reference_resolves_specific_and_latest(self, instructor):
        entry = QuestionBankEntry.objects.create(idnumber="R-1", owner=instructor)
        v1 = entry.new_version({"stem": "v1"}, question_type="mcq_single", user=instructor)
        entry.publish_version(v1, user=instructor)
        ref_latest = QuestionReference.objects.create(
            bank_entry=entry, version_policy="latest",
        )
        assert ref_latest.resolve_version().id == v1.id

        v2 = entry.new_version({"stem": "v2"}, question_type="mcq_single", user=instructor)
        entry.publish_version(v2, user=instructor)
        assert ref_latest.resolve_version().id == v2.id

        ref_specific = QuestionReference.objects.create(
            bank_entry=entry, version_policy="specific", question_version=v1,
        )
        assert ref_specific.resolve_version().id == v1.id


class TestBehavioursAndSteps:
    def _setup(self, behaviour, qtype="mcq_single", answers=None, key=None, content=None):
        question, version = _make_version(qtype, answers=answers, key=key, content=content)
        usage = QuestionUsage.objects.create(
            context_type="assessment", context_id=1, behaviour=behaviour,
        )
        attempt = question_engine.start_question_attempt(usage, 1, version)
        return usage, attempt, version

    def test_deferred_feedback_saves_then_grades_on_submit(self):
        _, attempt, _ = self._setup(
            "deferredfeedback",
            key={"selected_option_id": "b"},
            content={"stem": "2+2?", "options": [
                {"id": "a", "text": "3"}, {"id": "b", "text": "4"},
            ]},
        )
        save_step = question_engine.process_step(
            attempt, "save", data={"selected_option_id": "b"}, sequence_number=1,
        )
        assert save_step.state == "complete"
        assert save_step.response["answer_saved"] is True
        assert save_step.response.get("feedback") == ""
        attempt.refresh_from_db()
        assert attempt.final_fraction is None

        submit_step = question_engine.process_step(
            attempt, "submit", data={"selected_option_id": "b"}, sequence_number=2,
        )
        assert submit_step.state == "gradedright"
        assert submit_step.fraction == Decimal("1.0000")
        assert submit_step.response["correct"] is True
        assert submit_step.response["feedback"] == "Because."
        attempt.refresh_from_db()
        assert attempt.final_fraction == Decimal("1.0000")

    def test_duplicate_sequence_returns_same_step(self):
        _, attempt, _ = self._setup(
            "deferredfeedback",
            key={"selected_option_id": "a"},
            content={"stem": "Q", "options": [{"id": "a", "text": "A"}]},
        )
        s1 = question_engine.process_step(
            attempt, "save", data={"selected_option_id": "a"}, sequence_number=1,
        )
        s2 = question_engine.process_step(
            attempt, "save", data={"selected_option_id": "WRONG"}, sequence_number=1,
        )
        assert s1.id == s2.id
        assert QuestionAttemptStep.objects.filter(attempt=attempt).count() == 1
        assert s2.response == s1.response

    def test_immediate_feedback_gives_result_on_save(self):
        _, attempt, _ = self._setup(
            "immediatefeedback",
            key={"selected_option_id": "a"},
            content={"stem": "Q", "options": [{"id": "a", "text": "A"}]},
        )
        step = question_engine.process_step(
            attempt, "save", data={"selected_option_id": "a"}, sequence_number=1,
        )
        assert step.state == "gradedright"
        assert step.response["feedback"] == "Because."

    def test_adaptive_allows_retry_after_wrong_save(self):
        _, attempt, _ = self._setup(
            "adaptive",
            answers=[
                {"answer": "A", "fraction": 1, "feedback": "Yes"},
                {"answer": "B", "fraction": 0, "feedback": "No, try again"},
            ],
        )
        wrong = question_engine.process_step(
            attempt, "save", data={"selected_option_id": "B"}, sequence_number=1,
        )
        assert wrong.state == "inprogress"
        assert wrong.response["can_retry"] is True
        assert wrong.response["feedback"] == "No, try again"

        right = question_engine.process_step(
            attempt, "save", data={"selected_option_id": "A"}, sequence_number=2,
        )
        assert right.state == "gradedright"
        assert right.fraction == Decimal("1.0000")
        assert right.response["feedback"] == "Yes"

    def test_interactive_shows_feedback_and_can_retry(self):
        _, attempt, _ = self._setup(
            "interactive",
            answers=[{"answer": "A", "fraction": 1}, {"answer": "B", "fraction": 0}],
        )
        first = question_engine.process_step(
            attempt, "save", data={"selected_option_id": "B"}, sequence_number=1,
        )
        assert first.state == "gradedwrong"
        assert first.response["can_retry"] is True
        second = question_engine.process_step(
            attempt, "submit", data={"selected_option_id": "A"}, sequence_number=2,
        )
        assert second.state == "gradedright"
        assert second.fraction == Decimal("1.0000")

    def test_manual_graded_and_manual_grade(self, instructor):
        _, attempt, _ = self._setup("manualgraded", qtype="essay")
        step = question_engine.process_step(
            attempt, "submit", data={"text": "My essay"}, sequence_number=1,
            user=None,
        )
        assert step.state == "needsgrading"
        assert step.fraction is None
        graded = question_engine.manual_grade(
            attempt, Decimal("0.5"), comment="Half marks", grader=instructor,
            sequence_number=2,
        )
        assert graded.state == "gradedpartial"
        assert graded.fraction == Decimal("0.5000")
        attempt.refresh_from_db()
        assert attempt.final_fraction == Decimal("0.5000")
        summary = question_engine.attempt_summary(attempt)
        assert summary["state"] == "gradedpartial"
        assert summary["response"]["comment"] == "Half marks"

    def test_information_item_finishes_with_zero_mark(self):
        _, version = _make_version(
            "informationitem", points="0.00", content={"stem": "Read this"},
        )
        version.general_feedback = "Just read."
        version.save()
        usage = QuestionUsage.objects.create(behaviour="deferredfeedback")
        attempt = question_engine.start_question_attempt(usage, 1, version)
        assert attempt.behaviour == "informationitem"
        assert attempt.current_state == "finished"
        assert attempt.max_mark == Decimal("0")
        assert attempt.final_fraction == Decimal("0.0000")
        assert attempt.steps.count() == 1


class TestQuestionTypes:
    def test_mcq_multi_partial_and_true_false(self):
        _, version = _make_version(
            "mcq_multi",
            answers=[
                {"answer": "A", "fraction": 0.5},
                {"answer": "B", "fraction": 0.5},
                {"answer": "C", "fraction": 0},
            ],
        )
        row_a = version.answers.get(answer="A")
        row_b = version.answers.get(answer="B")
        ratio, correct, _ = question_engine.evaluate_answer(
            version, {"selected_option_ids": [str(row_a.id)]},
        )
        assert ratio == Decimal("0.5000")
        assert correct is False
        ratio, correct, _ = question_engine.evaluate_answer(
            version, {"selected_option_ids": [str(row_a.id), str(row_b.id)]},
        )
        assert ratio == Decimal("1.0000")
        assert correct is True

        _, tf_version = _make_version(
            "true_false",
            answers=[
                {"answer": "true", "fraction": 1},
                {"answer": "false", "fraction": 0},
            ],
        )
        ratio, correct, _ = question_engine.evaluate_answer(tf_version, {"answer": True})
        assert ratio == Decimal("1.0000")
        assert correct is True

    def test_fill_blank_ordering_matching_legacy_keys(self):
        _, fb = _make_version(
            "fill_blank",
            answers=[{"answer": "Paris", "fraction": 1}],
        )
        ratio, correct, _ = question_engine.evaluate_answer(
            fb, {"answers": [{"blank_index": 0, "text": "paris"}]},
        )
        assert ratio == Decimal("1.0000")
        assert correct is True

        _, ordering = _make_version(
            "ordering",
            key={"ordered_item_ids": ["a", "b", "c"]},
        )
        ratio, correct, _ = question_engine.evaluate_answer(
            ordering, {"ordered_item_ids": ["a", "b", "c"]},
        )
        assert ratio == Decimal("1.0000")
        assert correct is True

        _, matching = _make_version(
            "matching",
            key={"pairs": [{"left_id": "l1", "right_id": "r1"}]},
        )
        ratio, correct, _ = question_engine.evaluate_answer(
            matching, {"pairs": [{"left_id": "l1", "right_id": "r1"}]},
        )
        assert ratio == Decimal("1.0000")
        assert correct is True

    def test_essay_and_passage_return_none_from_evaluate(self):
        _, essay = _make_version("essay")
        _, passage = _make_version("passage_based")
        assert question_engine.evaluate_answer(essay, {"text": "x"}) is None
        assert question_engine.evaluate_answer(passage, {}) is None


class TestImportExport:
    def _seed_bank(self, instructor):
        category = QuestionCategory.objects.create(
            name="Round Trip", code=f"RT{uuid.uuid4().hex[:4]}",
        )
        q1, v1 = _make_version(
            "mcq_single",
            answers=[
                {"answer": "4", "fraction": 1, "feedback": "Correct"},
                {"answer": "5", "fraction": 0},
            ],
            content={"stem": "What is 2+2?"},
        )
        q1.categories.add(category)
        q2, v2 = _make_version(
            "true_false",
            answers=[
                {"answer": "true", "fraction": 1},
                {"answer": "false", "fraction": 0},
            ],
            content={"stem": "The sky is blue."},
        )
        q2.categories.add(category)
        q3, v3 = _make_version(
            "fill_blank",
            answers=[{"answer": "Paris", "fraction": 1}],
            content={"stem_with_blanks": "Capital of France is ____."},
        )
        q3.categories.add(category)
        q4, v4 = _make_version("essay", content={"stem": "Explain lift."})
        q4.categories.add(category)
        return category, [q1, q2, q3, q4]

    def test_moodle_xml_round_trip(self, instructor):
        category, questions = self._seed_bank(instructor)
        xml = export_questions("xml", category=category)
        assert "<quiz>" in xml
        assert "What is 2+2?" in xml
        assert "multichoice" in xml and "truefalse" in xml and "shortanswer" in xml

        new_category = QuestionCategory.objects.create(
            name="Imported", code=f"IM{uuid.uuid4().hex[:4]}",
        )
        created = import_questions(xml, "xml", category=new_category, owner=instructor)
        assert len(created) == 4
        by_type = {q.question_type: q for q in created}
        assert set(by_type) == {"mcq_single", "true_false", "fill_blank", "essay"}
        version = by_type["mcq_single"].versions.first()
        assert version.status == "ready"
        assert version.answers.count() == 2
        assert version.answers.get(fraction=Decimal("1")).answer == "4"
        assert version.answers.get(fraction=Decimal("0")).answer == "5"
        key = ObjectiveAnswerKey.objects.get(question_version=version)
        assert key.correct_answer["selected_option_id"] is not None

    def test_gift_round_trip(self, instructor):
        category, questions = self._seed_bank(instructor)
        gift = export_questions("gift", category=category)
        assert "What is 2+2?" in gift
        assert "{ T }" in gift or "{ F }" in gift
        assert "####" in gift

        parsed = parse_gift(gift)
        assert len(parsed) == 4
        types = {r["question_type"] for r in parsed}
        assert {"mcq_single", "true_false", "essay"} <= types

        new_category = QuestionCategory.objects.create(
            name="GIFT Imported", code=f"GI{uuid.uuid4().hex[:4]}",
        )
        created = import_questions(gift, "gift", category=new_category, owner=instructor)
        assert len(created) == 4
        mcq = next(q for q in created if q.question_type == "mcq_single")
        version = mcq.versions.first()
        answers = list(version.answers.all())
        assert answers[0].answer == "4"
        assert answers[0].fraction == Decimal("1")
        assert answers[1].fraction == Decimal("0")
        assert version.general_feedback == "Correct"

    def test_gift_parse_multi_and_feedback(self):
        records = parse_gift(
            "::Q1:: Pick two { =%50%One =%50%Two ~Three } ####Good\n\n"
            "::Q2:: True? { T }\n\n::Q3:: Write an essay {}"
        )
        assert records[0]["question_type"] == "mcq_multi"
        assert records[0]["feedback"] == "Good"
        assert records[1]["question_type"] == "true_false"
        assert records[2]["question_type"] == "essay"


class TestQuestionEngineAPI:
    def test_preview_strips_answers_for_student(self, instructor, student):
        question, version = _make_version(
            "mcq_single",
            answers=[{"answer": "4", "fraction": 1}],
            content={"stem": "2+2?", "options": [
                {"id": "a", "text": "4", "is_correct": True},
            ]},
        )
        url = f"/api/questions/{question.id}/preview/"
        student_response = _client(student).get(url)
        assert student_response.status_code == 200
        assert student_response.data["content"]["options"][0] == {
            "id": "a", "text": "4",
        }
        assert "answers" not in student_response.data["content"]
        assert student_response.data["content"].get("is_correct") is None and (
            "is_correct" not in student_response.data["content"]
        )

        staff_response = _client(instructor).get(url)
        assert staff_response.status_code == 200
        assert staff_response.data["content"]["answers"][0]["answer"] == "4"

    def test_bank_entry_api_new_version_publish(self, instructor):
        c = _client(instructor)
        r = c.post("/api/question-bank-entries/", {
            "idnumber": "API-1",
        }, format="json")
        assert r.status_code == 201, r.content
        entry_id = r.data["id"]
        nv = c.post(
            f"/api/question-bank-entries/{entry_id}/new-version/",
            {
                "question_type": "mcq_single",
                "content": {"stem": "API question"},
            },
            format="json",
        )
        assert nv.status_code == 201, nv.content
        pub = c.post(
            f"/api/question-bank-entries/{entry_id}/publish/",
            {"version": nv.data["id"]}, format="json",
        )
        assert pub.status_code == 200, pub.content
        entry = QuestionBankEntry.objects.get(id=entry_id)
        assert entry.status == "ready"
        assert entry.versions.get().status == "ready"

    def test_set_reference_preview_does_not_leak_answers(self, instructor, student):
        category = QuestionCategory.objects.create(
            name="Set Pool", code=f"SP{uuid.uuid4().hex[:4]}",
        )
        q, _ = _make_version(
            "mcq_single", answers=[{"answer": "Secret", "fraction": 1}],
        )
        q.categories.add(category)
        entry = QuestionBankEntry.objects.create(
            category=category, question=q, status="ready",
        )
        ref = QuestionSetReference.objects.create(
            source_category=category, count=5,
        )
        r = _client(student).get(f"/api/question-set-references/{ref.id}/preview/")
        assert r.status_code == 200, r.content
        assert r.data["count"] == 1
        assert r.data["sample"][0]["bank_entry"] == entry.id
        assert "Secret" not in str(r.data)

    def test_step_api_replay(self, instructor):
        _, version = _make_version(
            "mcq_single",
            answers=[{"answer": "A", "fraction": 1}, {"answer": "B", "fraction": 0}],
        )
        usage = QuestionUsage.objects.create(behaviour="immediatefeedback")
        attempt = question_engine.start_question_attempt(usage, 1, version)
        c = _client(instructor)
        url = f"/api/question-attempts/{attempt.id}/step/"
        r1 = c.post(url, {
            "action": "save", "sequence_number": 5,
            "data": {"selected_option_id": "A"},
        }, format="json")
        assert r1.status_code == 200, r1.content
        assert r1.data["step"]["state"] == "gradedright"
        r2 = c.post(url, {
            "action": "save", "sequence_number": 5,
            "data": {"selected_option_id": "B"},
        }, format="json")
        assert r2.status_code == 200
        assert r2.data["step"]["id"] == r1.data["step"]["id"]
        assert QuestionAttemptStep.objects.filter(attempt=attempt).count() == 1

    def test_export_import_api(self, instructor):
        category = QuestionCategory.objects.create(
            name="API Export", code=f"AE{uuid.uuid4().hex[:4]}",
        )
        q, _ = _make_version(
            "mcq_single",
            answers=[{"answer": "A", "fraction": 1}],
            content={"stem": "API export?"},
        )
        q.categories.add(category)
        c = _client(instructor)
        exp = c.get("/api/questions/export/", {"format": "gift", "category": category.id})
        assert exp.status_code == 200
        body = exp.content.decode()
        assert "API export?" in body
        imp = c.post("/api/questions/import-questions/", {
            "format": "gift", "payload": body, "category": category.id,
        }, format="json")
        assert imp.status_code == 201, imp.content
        assert imp.data["count"] == 1
