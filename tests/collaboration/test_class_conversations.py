"""
T-BB-04 acceptance tests — Class Conversations.

A discussion thread anchored to a content item (Document/Assignment). Replies
are visible to the course's enrolled users; staff moderate. The thread and
its posts are auditable.
"""

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from academic.models import (
    AcademicSession,
    ContentItem,
    Course,
    CourseModule,
    CourseOffering,
    Department,
    Enrollment,
    Institution,
    Term,
)
from collaboration.models import Conversation

pytestmark = pytest.mark.django_db

TEST_DOMAIN = "test.localhost"


@pytest.fixture(autouse=True)
def enable_conversations_flag():
    from ai.models import FeatureFlag
    from collaboration.permissions import FLAG_CONVERSATIONS

    FeatureFlag.objects.update_or_create(
        key=FLAG_CONVERSATIONS,
        scope="global",
        defaults={
            "enabled": True,
            "rollout_percentage": 100,
            "roles": [],
        },
    )


@pytest.fixture
def course_data(db):
    inst = Institution.objects.create(name="Test Institution", short_name="TI")
    dept = Department.objects.create(name="Aviation", code="AVN", institution=inst)
    session = AcademicSession.objects.create(
        institution=inst,
        name="2026-2027",
        code="AY26",
        start_date="2026-09-01",
        end_date="2027-06-15",
    )
    now = timezone.now().date()
    term = Term.objects.create(
        session=session,
        name="Fall 2026",
        code="F26",
        start_date=now,
        end_date=now + timezone.timedelta(days=120),
        registration_open=now - timezone.timedelta(days=30),
        registration_close=now + timezone.timedelta(days=30),
        add_deadline=now + timezone.timedelta(days=14),
        drop_deadline=now + timezone.timedelta(days=30),
        grade_submission_deadline=now + timezone.timedelta(days=135),
    )
    course = Course.objects.create(
        institution=inst,
        department=dept,
        code="AVN101",
        title="Aviation Fundamentals",
        credits=3,
        level="undergraduate",
    )
    offering = CourseOffering.objects.create(
        course=course,
        term=term,
        section="A1",
        capacity=30,
        status="open",
    )
    mod = CourseModule.objects.create(
        course=course,
        title="Module 1",
        order=1,
        is_published=True,
    )
    item = ContentItem.objects.create(
        module=mod,
        title="Reading",
        content_type="rich_text",
        order=1,
        is_published=True,
        body="<p>R</p>",
    )
    return {"course": course, "offering": offering, "item": item}


@pytest.fixture
def instructor(course_data, db):
    from django.contrib.auth import get_user_model

    User = get_user_model()
    inst = User.objects.create(
        email="instructor@test.com",
        first_name="Prof",
        last_name="Teacher",
        role="instructor",
        is_active=True,
    )
    course_data["offering"].instructor = inst
    course_data["offering"].save()
    return inst


@pytest.fixture
def student(course_data, db):
    from django.contrib.auth import get_user_model

    User = get_user_model()
    s = User.objects.create(
        email="student@test.com",
        first_name="A",
        last_name="S",
        role="student",
        is_active=True,
    )
    Enrollment.objects.create(
        student=s,
        course_offering=course_data["offering"],
        status="active",
        enrollment_source="test",
    )
    return s


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user=user)
    return c


class TestCreateClassConversation:
    def test_create_class_conversation_on_item(self, course_data, instructor):
        c = _client(instructor)
        resp = c.post(
            "/api/collaboration/conversations/",
            {
                "kind": "class_conversation",
                "title": "Discuss the reading",
                "course_offering": course_data["offering"].id,
                "content_item_id": course_data["item"].id,
            },
            format="json",
        )
        assert resp.status_code == 201, resp.content
        conv = Conversation.objects.get(pk=resp.data["id"])
        assert conv.kind == Conversation.Kind.CLASS_CONVERSATION
        assert conv.content_item_id == course_data["item"].id
        assert conv.course_offering_id == course_data["offering"].id

    def test_class_conversation_requires_content_item(self, course_data, instructor):
        c = _client(instructor)
        resp = c.post(
            "/api/collaboration/conversations/",
            {
                "kind": "class_conversation",
                "title": "No anchor",
                "course_offering": course_data["offering"].id,
            },
            format="json",
        )
        assert resp.status_code == 403

    def test_content_item_must_match_course(self, course_data, instructor, db):
        inst2 = Institution.objects.create(name="Other", short_name="OT")
        dept2 = Department.objects.create(name="Other", code="OTH", institution=inst2)
        other = Course.objects.create(
            institution=inst2,
            department=dept2,
            code="OTH101",
            title="Other",
            credits=2,
            level="undergraduate",
        )
        mod2 = CourseModule.objects.create(
            course=other,
            title="M",
            order=1,
            is_published=True,
        )
        other_item = ContentItem.objects.create(
            module=mod2,
            title="Other",
            content_type="rich_text",
            order=1,
            is_published=True,
        )
        c = _client(instructor)
        resp = c.post(
            "/api/collaboration/conversations/",
            {
                "kind": "class_conversation",
                "title": "Cross-course",
                "course_offering": course_data["offering"].id,
                "content_item_id": other_item.id,
            },
            format="json",
        )
        assert resp.status_code == 403

    def test_student_can_create_class_conversation(self, course_data, student):
        c = _client(student)
        resp = c.post(
            "/api/collaboration/conversations/",
            {
                "kind": "class_conversation",
                "title": "Student question",
                "course_offering": course_data["offering"].id,
                "content_item_id": course_data["item"].id,
            },
            format="json",
        )
        assert resp.status_code == 201, resp.content


class TestClassConversationPosts:
    def test_post_on_class_conversation(self, course_data, instructor, student):
        c = _client(instructor)
        created = c.post(
            "/api/collaboration/conversations/",
            {
                "kind": "class_conversation",
                "title": "Discuss",
                "course_offering": course_data["offering"].id,
                "content_item_id": course_data["item"].id,
            },
            format="json",
        )
        conv_id = created.data["id"]
        post = c.post(
            f"/api/collaboration/conversations/{conv_id}/posts/",
            {"body": "Good question."},
            format="json",
        )
        assert post.status_code in (201, 200), post.content

    def test_student_sees_posts(self, course_data, instructor, student):
        c_instr = _client(instructor)
        created = c_instr.post(
            "/api/collaboration/conversations/",
            {
                "kind": "class_conversation",
                "title": "Discuss",
                "course_offering": course_data["offering"].id,
                "content_item_id": course_data["item"].id,
            },
            format="json",
        )
        conv_id = created.data["id"]
        c_instr.post(
            f"/api/collaboration/conversations/{conv_id}/posts/",
            {"body": "Instructor comment."},
            format="json",
        )
        c_stu = _client(student)
        posts = c_stu.get(f"/api/collaboration/conversations/{conv_id}/posts/")
        assert posts.status_code == 200
        assert any("Instructor comment." in p.get("body", "") for p in posts.data)
