"""P2 item 8 (audit C11/C12): AI publish materialises; AI Conversation item.

No external AI key: generation is stubbed through ``ai.ops.set_transport``
(the same seam the Sprint 18 generator tests use), and publish tests use
fixture design payloads directly.
"""
from __future__ import annotations

import json
import uuid
from datetime import date

import pytest

pytestmark = pytest.mark.django_db


def _user(prefix, role="instructor"):
    from accounts.models import CustomUser

    return CustomUser.objects.create_user(
        email=f"{prefix}_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password="test-pass-123", role=role, is_active=True,
        first_name=prefix.title(), last_name="Tester",
    )


@pytest.fixture
def institution(db):
    from academic.models.institution import Institution

    return Institution.objects.create(name="AI Materialise Academy")


@pytest.fixture
def course(institution):
    from academic.models.course import Course

    return Course.objects.create(
        institution=institution, code=f"AI{uuid.uuid4().hex[:6]}",
        title="Dangerous Goods Awareness")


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
def requester(db):
    return _user("airequester")


@pytest.fixture
def approver(db):
    # Whole-desk approver (scoped oversight, 28 Dec 2026 — see
    # test_assessment_materialise.approver).
    return _user("aiapprover", "institution_admin")


@pytest.fixture
def student(db):
    return _user("aistudent", "student")


DESIGN_BODY = {
    "title": "Dangerous Goods Awareness",
    "summary": "Recognise and report dangerous goods.",
    "outcomes": [
        {"text": "Identify the nine hazard classes", "bloom": "remember"},
        {"text": "Apply the acceptance checklist", "bloom": "apply"},
    ],
    "modules": [
        {"title": "Week 1 — Hazard classes", "week": 1,
         "summary": "The nine classes.",
         "outcomes": ["Identify the nine hazard classes"]},
        {"title": "Week 2 — Acceptance", "week": 2,
         "summary": "Checking a shipment.",
         "outcomes": ["Apply the acceptance checklist"],
         "items": [{"title": "Checklist walkthrough",
                    "body": "Work the checklist top to bottom."}]},
    ],
}


def _approved_draft(*, kind, body, offering, requester, approver):
    from ai import drafts

    draft = drafts.create_draft(
        kind=kind, body=body, actor=requester, title=body.get("title", ""),
        course_offering=offering,
        target={"target": "course_structure" if kind == "course_design"
                else kind},
    )
    drafts.submit_for_review(actor=requester, draft=draft)
    drafts.approve(actor=approver, draft=draft)
    return draft


def test_publish_course_design_materialises_modules_and_items(
        course, offering, requester, approver):
    from academic.models import ContentItem, CourseModule
    from ai import drafts

    draft = _approved_draft(
        kind="course_design", body=DESIGN_BODY, offering=offering,
        requester=requester, approver=approver)
    assert CourseModule.objects.filter(course=course).count() == 0

    drafts.publish(actor=approver, draft=draft)
    draft.refresh_from_db()
    assert draft.status == "published"
    record = draft.target["materialised"]
    assert record["course_id"] == course.pk
    assert len(record["module_ids"]) == 2

    modules = list(CourseModule.objects.filter(course=course).order_by("order"))
    assert [m.title for m in modules] == [
        "Week 1 — Hazard classes", "Week 2 — Acceptance"]
    assert all(m.is_published for m in modules)

    items = ContentItem.objects.filter(module__in=modules)
    titles = set(items.values_list("title", flat=True))
    assert "Course overview & outcomes" in titles
    assert "Week 1 — Hazard classes — overview" in titles
    assert "Checklist walkthrough" in titles
    overview = items.get(title="Course overview & outcomes")
    assert "Identify the nine hazard classes (remember)" in overview.body
    assert all(i.is_published for i in items)


def test_materialise_is_idempotent(course, offering, requester, approver):
    from academic.models import ContentItem, CourseModule
    from ai import drafts, materialise

    draft = _approved_draft(
        kind="course_design", body=DESIGN_BODY, offering=offering,
        requester=requester, approver=approver)
    drafts.publish(actor=approver, draft=draft)
    counts = (CourseModule.objects.filter(course=course).count(),
              ContentItem.objects.filter(module__course=course).count())

    # Republish-safe: running materialisation again creates nothing.
    record = materialise.materialise(draft=draft, actor=approver)
    assert record["module_ids"]
    assert (CourseModule.objects.filter(course=course).count(),
            ContentItem.objects.filter(module__course=course).count()) == counts


def test_publish_design_without_modules_is_refused(offering, requester,
                                                   approver):
    from ai import drafts

    draft = _approved_draft(
        kind="course_design", body={"title": "Empty", "modules": []},
        offering=offering, requester=requester, approver=approver)
    with pytest.raises(drafts.AIDraftRefused) as exc:
        drafts.publish(actor=approver, draft=draft)
    assert exc.value.code == "no_modules"
    draft.refresh_from_db()
    assert draft.status == "approved"  # refusal leaves it publishable


def test_publish_announcement_materialises_and_notifies(offering, requester,
                                                        approver, student):
    from academic.models import Announcement, Enrollment
    from ai import drafts

    Enrollment.objects.create(
        student=student, course_offering=offering, status="active")
    draft = _approved_draft(
        kind="announcement",
        body={"title": "Class moved", "body": "Room 2 on Friday."},
        offering=offering, requester=requester, approver=approver)
    drafts.publish(actor=approver, draft=draft)
    draft.refresh_from_db()

    announcement = Announcement.objects.get(
        pk=draft.target["materialised"]["announcement_id"])
    assert announcement.course_offering_id == offering.pk
    assert announcement.tenant_wide is False
    assert announcement.is_published is True
    assert announcement.published_at is not None


def test_generate_announcement_with_stubbed_transport(offering, requester):
    from ai import design, ops
    from ai.models import AIModel

    model = AIModel.objects.create(
        provider="openai", model_id=f"stub-{uuid.uuid4().hex[:6]}",
        display_name="Stub", version="1", deployment_status="production",
        cost_per_1k_input_tokens="0.010000",
        cost_per_1k_output_tokens="0.030000")
    ops.assign_provider(feature="announcement_generation", model=model,
                        priority=1)
    payload = {"title": "Welcome", "body": "Welcome to the course."}
    ops.set_transport(lambda *a, **k: ops.AICompletion(
        text=json.dumps(payload), input_tokens=10, output_tokens=10))
    try:
        # _require_designer: staff/requester must teach or be staff.
        requester.is_staff = True
        requester.save(update_fields=["is_staff"])
        result = design.generate_announcement(
            actor=requester, course_offering=offering,
            brief="Welcome the class")
    finally:
        ops.set_transport(None)
    assert result.draft.kind == "announcement"
    assert result.draft.body == payload
    assert result.draft.status == "draft"


# ── C12: AI Conversation as a course item ────────────────────────────────────

@pytest.fixture
def conversation_item(course):
    from academic.models import ContentItem, CourseModule

    module = CourseModule.objects.create(
        course=course, title="Week 1", order=1, is_published=True)
    ContentItem.objects.create(
        module=module, title="Hazard classes notes",
        content_type="rich_text", order=1, is_published=True,
        body="There are nine hazard classes of dangerous goods, "
             "from explosives to miscellaneous.")
    return ContentItem.objects.create(
        module=module, title="Ask about hazard classes",
        content_type="ai_conversation", order=2, is_published=True,
        body="Focus on the nine hazard classes and examples of each.")


def _stub_tutor(model_feature="tutor"):
    from ai import ops
    from ai.models import AIModel

    model = AIModel.objects.create(
        provider="openai", model_id=f"stub-{uuid.uuid4().hex[:6]}",
        display_name="Stub", version="1", deployment_status="production",
        cost_per_1k_input_tokens="0.010000",
        cost_per_1k_output_tokens="0.030000")
    ops.assign_provider(feature=model_feature, model=model, priority=1)
    captured = {}

    def _transport(model_, prompt, input_content, context):
        captured["prompt"] = prompt
        return ops.AICompletion(text="Nine classes [1].",
                                input_tokens=10, output_tokens=10)

    ops.set_transport(_transport)
    return captured


def test_ai_conversation_item_grounds_and_links_thread(
        offering, student, conversation_item):
    from academic.models import Enrollment
    from ai import ops, tutor

    Enrollment.objects.create(
        student=student, course_offering=offering, status="active")
    captured = _stub_tutor()
    try:
        answer = tutor.ask(
            actor=student, course_offering=offering,
            question="How many hazard classes are there?",
            content_item=conversation_item)
    finally:
        ops.set_transport(None)
    assert answer.conversation.content_item_id == conversation_item.pk
    assert "nine hazard classes" in captured["prompt"]
    assert "CONVERSATION FOCUS" in captured["prompt"]


def test_ai_conversation_rejects_unpublished_and_wrong_type(
        offering, student, conversation_item):
    from academic.models import Enrollment
    from ai import tutor

    Enrollment.objects.create(
        student=student, course_offering=offering, status="active")
    conversation_item.is_published = False
    conversation_item.save(update_fields=["is_published"])
    with pytest.raises(tutor.TutorRefused) as exc:
        tutor.ask(actor=student, course_offering=offering,
                  question="How many hazard classes are there?",
                  content_item=conversation_item)
    assert exc.value.code == "not_published"

    conversation_item.is_published = True
    conversation_item.content_type = "rich_text"
    conversation_item.save(update_fields=["is_published", "content_type"])
    with pytest.raises(tutor.TutorRefused) as exc:
        tutor.ask(actor=student, course_offering=offering,
                  question="How many hazard classes are there?",
                  content_item=conversation_item)
    assert exc.value.code == "not_ai_conversation"
