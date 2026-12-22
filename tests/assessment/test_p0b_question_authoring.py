"""P0b backend: question authoring, content sanitization, layout resume.

The authoring UI needs one request to produce a usable question
(Question + frozen QuestionVersion + bank entry + answer key); the
test-taking UI needs layout payloads that carry the student's saved
answers without carrying the key.
"""
import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from academic.models import (
    AcademicSession, Course, CourseOffering, Enrollment, Institution, Term,
)
from assessment.models import (
    Assessment,
    AssessmentSlot,
    ObjectiveAnswerKey,
    Question,
    QuestionBankEntry,
    QuestionCategory,
    QuestionSetReference,
)
from assessment.services.question_engine import render_question

User = get_user_model()
pytestmark = pytest.mark.django_db


@pytest.fixture
def instructor(db):
    return User.objects.create_user(
        email="p0b-inst@test.local", password="x", role="instructor",
        first_name="P0b", last_name="Instructor",
    )


@pytest.fixture
def student(db):
    return User.objects.create_user(
        email="p0b-stud@test.local", password="x", role="student",
        first_name="P0b", last_name="Student",
    )


@pytest.fixture
def bank(db):
    return QuestionCategory.objects.create(name="P0b Bank", code="p0b-bank")


def _client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _author(client, bank, **overrides):
    payload = {
        "title": "Capital of France",
        "question_type": "mcq_single",
        "categories_ids": [bank.id],
        "content": {
            "stem": "What is the capital of France?",
            "options": [
                {"id": "a", "text": "London", "is_correct": False},
                {"id": "b", "text": "Paris", "is_correct": True},
            ],
        },
        "points": "5.00",
        "correct_answer": {"selected_option_id": "b"},
        "explanation": "Paris is the capital.",
        "publish_question": True,
    }
    payload.update(overrides)
    return client.post("/api/questions/", payload, format="json")


def test_authoring_creates_version_entry_and_key(instructor, bank):
    res = _author(_client(instructor), bank)
    assert res.status_code == 201, res.content
    question = Question.objects.get(pk=res.data["id"])
    assert question.status == "published"
    assert question.owner == instructor
    version = question.versions.get()
    assert version.status == "ready"
    assert str(version.points) == "5.00"
    assert version.content["stem"].startswith("What is")
    entry = QuestionBankEntry.objects.get(question=question)
    assert entry.category == bank
    assert entry.status == "ready"
    key = ObjectiveAnswerKey.objects.get(question_version=version)
    assert key.correct_answer == {"selected_option_id": "b"}


def test_editing_content_freezes_new_version(instructor, bank):
    client = _client(instructor)
    qid = _author(client, bank).data["id"]
    res = client.patch(
        f"/api/questions/{qid}/",
        {
            "content": {
                "stem": "Capital of Spain?",
                "options": [
                    {"id": "a", "text": "Madrid", "is_correct": True},
                    {"id": "b", "text": "Rome", "is_correct": False},
                ],
            },
            "correct_answer": {"selected_option_id": "a"},
            "publish_question": True,
            "change_summary": "Retargeted",
        },
        format="json",
    )
    assert res.status_code == 200, res.content
    question = Question.objects.get(pk=qid)
    assert question.current_version_number == 2
    versions = list(question.versions.order_by("version_number"))
    assert [v.status for v in versions] == ["hidden", "ready"]
    assert versions[1].change_summary == "Retargeted"
    assert versions[1].answer_key.correct_answer == {"selected_option_id": "a"}


def test_question_list_filters(instructor, bank):
    client = _client(instructor)
    _author(client, bank)
    _author(
        client, bank, title="True or false sky",
        question_type="true_false",
        content={"stem": "The sky is blue.", "is_true": True},
        correct_answer={"answer": True},
    )
    res = client.get(f"/api/questions/?category={bank.id}&question_type=true_false")
    assert res.status_code == 200
    rows = res.data["results"]
    assert len(rows) == 1
    assert rows[0]["latest_version_id"] is not None
    assert rows[0]["points"] == "5.00"
    res = client.get("/api/questions/?search=capital")
    assert len(res.data["results"]) == 1
    res = client.get("/api/question-categories/?search=p0b")
    assert res.data["results"][0]["question_count"] == 2


@pytest.mark.parametrize(
    "qtype,content,leaks",
    [
        ("true_false", {"stem": "Sky blue?", "is_true": True}, ["is_true"]),
        (
            "fill_blank",
            {"stem_with_blanks": "Capital is {{0}}.",
             "acceptable_answers": [{"text": "Paris"}]},
            ["acceptable_answers", "Paris"],
        ),
        (
            "matching",
            {"stem": "Match", "pairs": [
                {"left_id": "l1", "left": "France", "right_id": "r1", "right": "Paris"},
                {"left_id": "l2", "left": "Spain", "right_id": "r2", "right": "Madrid"},
            ]},
            ["pairs"],
        ),
        (
            "ordering",
            {"stem": "Order", "items": [
                {"id": "a", "text": "First", "correct_position": 1},
                {"id": "b", "text": "Second", "correct_position": 2},
            ]},
            ["correct_position"],
        ),
        (
            "essay",
            {"prompt": "Discuss.", "suggested_answer": "SECRET"},
            ["suggested_answer", "SECRET"],
        ),
    ],
)
def test_render_question_strips_keys(instructor, bank, qtype, content, leaks):
    res = _author(
        _client(instructor), bank, title=f"{qtype} q",
        question_type=qtype, content=content, correct_answer={},
    )
    assert res.status_code == 201, res.content
    version = Question.objects.get(pk=res.data["id"]).versions.get()
    rendered = render_question(version)
    blob = str(rendered)
    for leak in leaks:
        assert leak not in blob
    if qtype == "matching":
        assert rendered["content"]["left_items"][0]["text"] == "France"
        assert {i["id"] for i in rendered["content"]["right_items"]} == {"r1", "r2"}
    if qtype == "fill_blank":
        assert rendered["content"]["blank_count"] == 1


@pytest.fixture
def offering(instructor, student):
    inst = Institution.objects.create(name="P0b Inst", short_name="P0B")
    session = AcademicSession.objects.create(
        institution=inst, name="2026", start_date="2026-01-01",
        end_date="2026-12-31", is_current=True,
    )
    term = Term.objects.create(
        session=session, name="Fall 2026", code="P0B",
        start_date="2026-09-01", end_date="2026-12-20",
        registration_open="2026-08-01", registration_close="2026-09-15",
        add_deadline="2026-09-10", drop_deadline="2026-09-20",
        grade_submission_deadline="2026-12-20",
    )
    course = Course.objects.create(
        institution=inst, code="P0B101", title="P0b Course", credits=3,
    )
    off = CourseOffering.objects.create(
        course=course, term=term, section="01",
        instructor=instructor, status="open",
    )
    Enrollment.objects.create(
        student=student, course_offering=off, status="active",
    )
    return off


def test_pool_slot_attempt_layout_flag_and_autosave(
    instructor, student, bank, offering,
):
    iclient = _client(instructor)
    for i in range(3):
        res = _author(
            iclient, bank, title=f"Pool Q{i}",
            content={
                "stem": f"Pool question {i}?",
                "options": [
                    {"id": "a", "text": "Wrong", "is_correct": False},
                    {"id": "b", "text": "Right", "is_correct": True},
                ],
            },
        )
        assert res.status_code == 201, res.content
    essay = _author(
        iclient, bank, title="Essay Q", question_type="essay",
        content={"prompt": "Discuss lift.", "word_limit": 200},
        correct_answer=None, points="10.00",
    )
    assert essay.status_code == 201, essay.content
    essay_version = Question.objects.get(pk=essay.data["id"]).versions.get()

    assessment = Assessment.objects.create(
        course_offering=offering, title="P0b Test", status="published",
        created_by=instructor,
    )
    set_ref = QuestionSetReference.objects.create(
        source_category=bank, count=2,
        filter_condition={"question_type": "mcq_single"},
    )
    AssessmentSlot.objects.create(
        assessment=assessment, slot_number=1, sort_order=1,
        reference_mode="random", set_reference=set_ref,
        random_count=2, max_mark="5.00",
    )
    AssessmentSlot.objects.create(
        assessment=assessment, slot_number=2, sort_order=2,
        reference_mode="specific", question_version=essay_version,
        max_mark="10.00",
    )

    sclient = _client(student)
    res = sclient.post(
        "/api/attempts/start/", {"assessment_id": assessment.id}, format="json",
    )
    assert res.status_code == 201, res.content
    attempt_id = res.data["id"]
    # Snapshot content is present and sanitized.
    snapshot_qs = res.data["snapshot"]["assessment_data"]["sections"][0]["questions"]
    assert len(snapshot_qs) == 3
    assert "is_correct" not in str(snapshot_qs)

    layout = sclient.get(f"/api/attempts/{attempt_id}/layout/")
    assert layout.status_code == 200
    slots = layout.data["pages"][0]["slots"]
    assert len(slots) == 3

    # Autosave twice on the same page without a client sequence: the
    # second save must win (regression: derived sequence collided).
    for option in ("a", "b"):
        res = sclient.post(
            f"/api/attempts/{attempt_id}/page/1/save/",
            {
                "idempotency_key": f"save-{option}",
                "answers": [{
                    "slot_number": 1,
                    "answer_data": {"selected_option_id": option},
                }],
            },
            format="json",
        )
        assert res.status_code == 200, res.content
    # Flagging keeps the saved answer.
    res = sclient.post(
        f"/api/attempts/{attempt_id}/page/1/save/",
        {
            "idempotency_key": "flag-1",
            "answers": [{
                "slot_number": 1, "action": "flag",
                "answer_data": {"flagged": True},
            }],
        },
        format="json",
    )
    assert res.status_code == 200, res.content
    layout = sclient.get(f"/api/attempts/{attempt_id}/layout/")
    slot1 = layout.data["pages"][0]["slots"][0]
    assert slot1["flagged"] is True
    assert slot1["answer_data"] == {"selected_option_id": "b"}

    # Answer the essay, submit: objective auto-grades, essay pending.
    res = sclient.post(
        f"/api/attempts/{attempt_id}/page/1/save/",
        {
            "idempotency_key": "essay-1",
            "answers": [
                {"slot_number": 2, "answer_data": {"selected_option_id": "b"}},
                {"slot_number": 3, "answer_data": {"text": "Lift discussion."}},
            ],
        },
        format="json",
    )
    assert res.status_code == 200, res.content
    res = sclient.post(
        f"/api/attempts/{attempt_id}/submit/",
        {"idempotency_key": "submit-1"}, format="json",
    )
    assert res.status_code == 200, res.content
    assert res.data["receipt"]["receipt_id"]
    assert res.data["grading"]["pending_manual"] == 1
    assert res.data["total_score"] is None

    # Instructor manual-grades the essay slot -> totals land.
    res = iclient.post(
        f"/api/attempts/{attempt_id}/manual-grade/",
        {"slot_number": 3, "fraction": "0.8", "comment": "Good."},
        format="json",
    )
    assert res.status_code == 200, res.content
    assert res.data["attempt"]["total_score"] == "18.00"
    assert res.data["attempt"]["percentage"] == "90.00"
