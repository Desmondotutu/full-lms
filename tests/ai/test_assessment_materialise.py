"""Part B: AI assessment drafts materialise into the question bank.

Generation now requires real MCQ options + a correct option; a draft
generated against a target category materialises *draft* questions
(Question + bank entry + version + answer key, mirroring POST
/questions/) plus rubric rows on approve+publish — and nothing before
approval. Legacy MCQs without options convert to essay, recorded.
"""
from __future__ import annotations

import json
import uuid
from datetime import date
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db

API = "/api/ai"
OUTCOME = "Identify the nine hazard classes"


def _user(prefix, role="instructor"):
    from accounts.models import CustomUser

    return CustomUser.objects.create_user(
        email=f"{prefix}_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password="test-pass-123", role=role, is_active=True,
        first_name=prefix.title(), last_name="Tester",
    )


def _client(user):
    client = APIClient(SERVER_NAME="test.localhost")
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def offering(db):
    from academic.models.course import Course, CourseOffering
    from academic.models.institution import AcademicSession, Institution, Term

    institution = Institution.objects.create(name="AI Bank Academy")
    course = Course.objects.create(
        institution=institution, code=f"DG{uuid.uuid4().hex[:6]}",
        title="Dangerous Goods Awareness")
    session = AcademicSession.objects.create(
        institution=institution, name="AY", code=f"AY{uuid.uuid4().hex[:6]}",
        start_date=date(2026, 9, 1), end_date=date(2027, 8, 31))
    term = Term.objects.create(
        session=session, name="Term 1", code=f"T{uuid.uuid4().hex[:6]}",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 18),
        registration_open=date(2026, 6, 1), registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 22), drop_deadline=date(2026, 10, 6),
        grade_submission_deadline=date(2026, 12, 20))
    return CourseOffering.objects.create(
        course=course, term=term, section="01", status="open")


@pytest.fixture
def requester(db):
    user = _user("bankrequester")
    user.is_staff = True  # _may_design without a teaching assignment
    user.save(update_fields=["is_staff"])
    return user


@pytest.fixture
def approver(db):
    # Whole-desk approver: scoped oversight (28 Dec 2026) means a
    # second instructor with no staffing on the offering is refused.
    return _user("bankapprover", "institution_admin")


@pytest.fixture
def category(db):
    from assessment.models import QuestionCategory

    return QuestionCategory.objects.create(
        name="Dangerous Goods", code=f"dg-{uuid.uuid4().hex[:6]}")


BODY = {
    "rubric": {"criteria": [
        {"name": "Correctness", "weight": 0.6, "descriptor": "Right answer."},
        {"name": "Clarity", "weight": 0.4, "descriptor": "Readable work."},
    ]},
    "questions": [
        {"kind": "multiple_choice",
         "prompt": "How many hazard classes are there?",
         "bloom": "remember", "difficulty": "introductory",
         "outcome": OUTCOME, "mark_scheme": "Nine classes.",
         "marks": 2,
         "options": [{"id": "a", "text": "Seven"},
                     {"id": "b", "text": "Nine"},
                     {"id": "c", "text": "Twelve"}],
         "correct_option_id": "b"},
        {"kind": "short_answer",
         "prompt": "Explain why lithium batteries are restricted.",
         "bloom": "understand", "difficulty": "advanced",
         "outcome": OUTCOME, "mark_scheme": "Thermal runaway risk.",
         "marks": 5},
    ],
}


def _draft(offering, requester, category=None, body=None):
    from ai import drafts

    return drafts.create_draft(
        kind="assessment", body=body if body is not None else BODY,
        actor=requester, title="Assessment — 1 outcome(s)",
        course_offering=offering,
        target=({"target": "question_bank", "category_id": category.pk}
                if category else {"target": "assessment"}))


def _approved(offering, requester, approver, category=None, body=None):
    from ai import drafts

    draft = _draft(offering, requester, category, body)
    drafts.submit_for_review(actor=requester, draft=draft)
    drafts.approve(actor=approver, draft=draft)
    return draft


def _serve(payload):
    from ai import ops
    from ai.models import AIModel

    model = AIModel.objects.create(
        provider="openai", model_id=f"stub-{uuid.uuid4().hex[:6]}",
        display_name="Stub", version="1", deployment_status="production",
        cost_per_1k_input_tokens="0.010000",
        cost_per_1k_output_tokens="0.030000")
    ops.assign_provider(feature="assessment_generation", model=model,
                        priority=1)
    ops.set_transport(lambda *a, **k: ops.AICompletion(
        text=json.dumps(payload), input_tokens=10, output_tokens=10))
    return model


# ── Generation schema ────────────────────────────────────────────────────────

def test_mcq_without_options_is_refused_at_generation(
        offering, requester, category):
    from ai import design, ops

    payload = json.loads(json.dumps(BODY))
    del payload["questions"][0]["options"]
    del payload["questions"][0]["correct_option_id"]
    _serve(payload)
    try:
        with pytest.raises(design.GenerationRefused) as exc:
            design.generate_assessment(
                actor=requester, course_offering=offering,
                outcomes=[OUTCOME], count=2, category_id=category.pk)
    finally:
        ops.set_transport(None)
    assert exc.value.code == "invalid_assessment"
    assert exc.value.status == 409


@pytest.mark.parametrize("mutate", [
    lambda q: q.update(correct_option_id="zzz"),
    lambda q: q.update(options=[{"id": "a", "text": "Only"}]),
    lambda q: q.update(options=[{"id": "a", "text": "X"},
                                {"id": "a", "text": "Y"}]),
    lambda q: q.update(options=[{"id": "a", "text": " "},
                                {"id": "b", "text": "Y"}]),
    lambda q: q.pop("correct_option_id"),
])
def test_invalid_mcq_structure_fails_validation(mutate):
    from ai.design import validate_assessment

    payload = json.loads(json.dumps(BODY))
    mutate(payload["questions"][0])
    errors = validate_assessment(payload, count=2, outcomes=[OUTCOME])
    assert any("question 1" in e for e in errors), errors


def test_non_mcq_kinds_need_no_options():
    from ai.design import validate_assessment

    assert validate_assessment(BODY, count=2, outcomes=[OUTCOME]) == []


def test_generation_with_category_stores_question_bank_target(
        offering, requester, category):
    from ai import design, ops

    _serve(BODY)
    try:
        result = design.generate_assessment(
            actor=requester, course_offering=offering, outcomes=[OUTCOME],
            count=2, category_id=category.pk)
    finally:
        ops.set_transport(None)
    assert result.draft.target == {
        "target": "question_bank", "category_id": category.pk}


def test_generation_rejects_unknown_and_inactive_category(
        offering, requester, category):
    from ai import design

    with pytest.raises(design.GenerationRefused) as exc:
        design.generate_assessment(
            actor=requester, course_offering=offering, outcomes=[OUTCOME],
            count=2, category_id=999999)
    assert (exc.value.code, exc.value.status) == ("no_such_category", 404)

    category.is_active = False
    category.save(update_fields=["is_active"])
    with pytest.raises(design.GenerationRefused) as exc:
        design.generate_assessment(
            actor=requester, course_offering=offering, outcomes=[OUTCOME],
            count=2, category_id=category.pk)
    assert exc.value.code == "category_inactive"


# ── Materialisation ──────────────────────────────────────────────────────────

def test_publish_materialises_draft_questions_and_rubric(
        offering, requester, approver, category):
    from assessment.models import Question, Rubric
    from ai import drafts

    draft = _approved(offering, requester, approver, category)
    assert Question.objects.count() == 0  # nothing before publish

    drafts.publish(actor=approver, draft=draft)
    draft.refresh_from_db()
    record = draft.target["materialised"]
    assert record["kind"] == "assessment"
    assert record["category_id"] == category.pk
    assert len(record["question_ids"]) == 2
    assert record["converted"] == []

    mcq, essay = (Question.objects.get(pk=pk)
                  for pk in record["question_ids"])
    assert mcq.question_type == "mcq_single"
    assert mcq.status == "draft"
    assert mcq.difficulty == "beginner"  # introductory mapped
    assert mcq.owner_id == requester.pk
    assert list(mcq.categories.all()) == [category]
    version = mcq.versions.get()
    assert version.status == "draft"
    assert version.points == Decimal("2.00")
    assert version.bank_entry_id in record["bank_entry_ids"]
    assert version.bank_entry.category_id == category.pk
    assert version.content["stem"] == "How many hazard classes are there?"
    assert version.content["options"] == [
        {"id": "a", "text": "Seven", "is_correct": False},
        {"id": "b", "text": "Nine", "is_correct": True},
        {"id": "c", "text": "Twelve", "is_correct": False},
    ]
    meta = version.content["ai_metadata"]
    assert meta["bloom"] == "remember"
    assert meta["outcome"] == OUTCOME
    assert meta["mark_scheme"] == "Nine classes."
    assert meta["ai_draft_id"] == draft.pk
    assert str(draft.pk) in version.change_summary
    key = version.answer_key
    assert key.correct_answer == {"selected_option_id": "b"}
    assert key.explanation == "Nine classes."

    assert essay.question_type == "essay"
    assert essay.difficulty == "advanced"
    essay_version = essay.versions.get()
    assert essay_version.points == Decimal("5.00")
    assert essay_version.content["prompt"].startswith("Explain why")
    # Editor convention: empty key object carrying the marking guidance.
    assert essay_version.answer_key.correct_answer == {}
    assert essay_version.answer_key.explanation == "Thermal runaway risk."

    rubric = Rubric.objects.get(pk=record["rubric_id"])
    assert record["rubric_materialised"] is True
    assert rubric.total_max_score == Decimal("7.00")
    criteria = list(rubric.criteria.all())
    assert [c.name for c in criteria] == ["Correctness", "Clarity"]
    assert criteria[0].max_score == Decimal("4.20")  # 0.6 x 7 marks
    assert criteria[0].description == "Right answer."
    assert record["rubric_criterion_ids"] == [c.pk for c in criteria]


def test_self_approval_then_publish_materialises(
        offering, requester, category):
    """27 Dec 2026 ruling: the requester approves and publishes their own
    assessment draft in one flow; questions land in the bank as drafts."""
    from assessment.models import Question
    from ai import drafts
    from ai.models import AIDraftEvent

    draft = _draft(offering, requester, category)
    drafts.submit_for_review(actor=requester, draft=draft)
    drafts.approve(actor=requester, draft=draft)
    drafts.publish(actor=requester, draft=draft)

    draft.refresh_from_db()
    assert draft.status == "published"
    assert Question.objects.count() == 2
    approved = AIDraftEvent.objects.get(draft=draft, action="approved")
    assert approved.actor_id == requester.pk
    assert approved.detail == "self-approved"


def test_republish_is_idempotent(offering, requester, approver, category):
    from assessment.models import Question, Rubric
    from ai import drafts, materialise

    draft = _approved(offering, requester, approver, category)
    drafts.publish(actor=approver, draft=draft)
    draft.refresh_from_db()
    first = draft.target["materialised"]

    again = materialise.materialise(draft=draft, actor=approver)
    assert again == first
    assert Question.objects.count() == 2
    assert Rubric.objects.count() == 1


def test_revised_draft_reuses_root_slots(
        offering, requester, approver, category):
    """A new draft id in the same chain publishing after the root
    materialised reuses the bank questions instead of duplicating."""
    from assessment.models import Question
    from ai import drafts
    from ai.models import AIContentDraft

    draft = _approved(offering, requester, approver, category)
    drafts.publish(actor=approver, draft=draft)

    revised = AIContentDraft.objects.create(
        kind="assessment", body=BODY, title=draft.title,
        target={"target": "question_bank", "category_id": category.pk},
        course_offering=offering, requested_by=requester,
        version=2, parent=draft, latest=True, status="approved",
        approved_by=approver)
    drafts.publish(actor=approver, draft=revised)
    revised.refresh_from_db()
    record = revised.target["materialised"]
    assert Question.objects.count() == 2
    assert sorted(record["reused_question_ids"]) == sorted(
        record["question_ids"])


def test_legacy_mcq_without_options_converts_to_essay(
        offering, requester, approver, category):
    from assessment.models import Question
    from ai import drafts

    body = json.loads(json.dumps(BODY))
    del body["questions"][0]["options"]
    del body["questions"][0]["correct_option_id"]
    draft = _approved(offering, requester, approver, category, body)
    drafts.publish(actor=approver, draft=draft)
    draft.refresh_from_db()
    record = draft.target["materialised"]
    assert record["converted"] == [{
        "slot": 0, "from": "multiple_choice", "to": "essay",
        "reason": "multiple_choice without at least two options"}]
    question = Question.objects.get(pk=record["question_ids"][0])
    assert question.question_type == "essay"  # never a broken mcq_single
    version = question.versions.get()
    assert version.content["prompt"] == "How many hazard classes are there?"
    assert version.content["ai_metadata"]["converted_from"] == "multiple_choice"
    assert version.answer_key.explanation == "Nine classes."


def test_publish_without_category_is_status_only(
        offering, requester, approver):
    from assessment.models import Question
    from ai import drafts

    draft = _approved(offering, requester, approver, category=None)
    drafts.publish(actor=approver, draft=draft)
    draft.refresh_from_db()
    assert draft.status == "published"
    assert "materialised" not in draft.target
    assert Question.objects.count() == 0


def test_publish_refused_when_category_deleted(
        offering, requester, approver, category):
    from ai import drafts

    draft = _approved(offering, requester, approver, category)
    category.delete()
    with pytest.raises(drafts.AIDraftRefused) as exc:
        drafts.publish(actor=approver, draft=draft)
    assert exc.value.code == "target_category_missing"
    draft.refresh_from_db()
    assert draft.status == "approved"


def test_ai_metadata_is_stripped_from_student_render(
        offering, requester, approver, category):
    from assessment.models import Question
    from assessment.services.question_engine import render_question
    from ai import drafts

    draft = _approved(offering, requester, approver, category)
    drafts.publish(actor=approver, draft=draft)
    version = Question.objects.get(
        pk=draft.target["materialised"]["question_ids"][0]).versions.get()
    rendered = render_question(version, include_answers=False)
    assert "ai_metadata" not in json.dumps(rendered)
    assert "Nine classes" not in json.dumps(rendered)


# ── API surface ──────────────────────────────────────────────────────────────

def test_generate_api_accepts_category_id_and_validates_it(
        offering, requester, category):
    from ai import ops

    _serve(BODY)
    try:
        response = _client(requester).post(
            f"{API}/generate/assessment/", {
                "course_offering": offering.pk, "outcomes": [OUTCOME],
                "count": 2, "category_id": category.pk}, format="json")
        assert response.status_code == 201, response.data
        assert response.data["draft"]["target"] == {
            "target": "question_bank", "category_id": category.pk}

        missing = _client(requester).post(
            f"{API}/generate/assessment/", {
                "course_offering": offering.pk, "outcomes": [OUTCOME],
                "count": 2, "category_id": 999999}, format="json")
        assert missing.status_code == 404
        assert missing.data["code"] == "no_such_category"
    finally:
        ops.set_transport(None)


def test_design_course_non_numeric_weeks_is_400(offering, requester):
    response = _client(requester).post(f"{API}/design/course/", {
        "course_offering": offering.pk, "brief": "A course.",
        "weeks": "six"}, format="json")
    assert response.status_code == 400
    assert response.data["code"] == "bad_weeks"


def test_draft_actions_are_scoped_to_requester_or_admin(
        offering, requester, approver, category):
    student = _user("bankstudent", "student")
    draft = _draft(offering, requester, category)

    for method, path, payload in [
        ("post", f"{API}/drafts/{draft.pk}/submit/", {}),
        ("post", f"{API}/drafts/{draft.pk}/revise/", {"body": BODY}),
        ("get", f"{API}/drafts/{draft.pk}/history/", None),
        ("get", f"{API}/drafts/{draft.pk}/diff/", None),
    ]:
        response = getattr(_client(student), method)(
            path, payload, format="json") if payload is not None else \
            getattr(_client(student), method)(path)
        assert response.status_code == 404, (path, response.data)
        assert response.data["code"] == "no_such_draft"

    # The requester keeps their access; another instructor no longer
    # sees the whole desk (28 Dec 2026 — own drafts only), while an
    # administrator / AI-audit holder sees every draft. A genuinely
    # missing draft is a structured 404, not a 500.
    assert _client(requester).get(
        f"{API}/drafts/{draft.pk}/history/").status_code == 200
    # (``approver`` is whole-desk now, so the colleague here is a
    # separate plain instructor with no staffing on the offering.)
    colleague = _user("bankcolleague", "instructor")
    assert _client(colleague).get(
        f"{API}/drafts/{draft.pk}/history/").status_code == 404
    admin = _user("bankadmin", "institution_admin")
    assert _client(admin).get(
        f"{API}/drafts/{draft.pk}/history/").status_code == 200
    missing = _client(approver).post(
        f"{API}/drafts/999999/approve/", {}, format="json")
    assert missing.status_code == 404
    assert missing.data["code"] == "no_such_draft"
