"""
Phase 0 Moodle spec tests: sections, unified activity placement,
availability trees, activity completion and course completion.
"""
import uuid
from datetime import date, timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "Phase0Test123!"

SECTIONS_URL = "/api/course-sections/"
ACTIVITIES_URL = "/api/activities/"
NODES_URL = "/api/availability-nodes/"
RULES_URL = "/api/activity-completion-rules/"
COURSE_CRITERIA_URL = "/api/course-completion-criteria/"
COURSE_SETTINGS_URL = "/api/course-completion-settings/"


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


@pytest.fixture
def student(db):
    return _user("p0student", "student")


@pytest.fixture
def other_student(db):
    return _user("p0other", "student")


@pytest.fixture
def instructor(db):
    return _user("p0instructor", "instructor")


@pytest.fixture
def setup(db, instructor, student):
    from academic.models import (
        AcademicSession,
        ContentItem,
        Course,
        CourseModule,
        CourseOffering,
        Enrollment,
        Institution,
        Term,
    )
    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(name=f"P0 Inst {suffix}", short_name=f"P0{suffix}")
    session = AcademicSession.objects.create(
        institution=inst, name="2026", start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31), is_current=True,
    )
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"P0{suffix}",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 20),
        registration_open=date(2026, 8, 1), registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 10), drop_deadline=date(2026, 9, 20),
        grade_submission_deadline=date(2026, 12, 20),
    )
    course = Course.objects.create(
        institution=inst, code=f"P0C{suffix}", title="Phase 0 Course", credits=3,
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01",
        instructor=instructor, status="open",
    )
    module = CourseModule.objects.create(
        course=course, title="Week 1", order=0, is_published=True,
    )
    item = ContentItem.objects.create(
        module=module, title="Intro Reading", content_type="rich_text",
        order=1, is_published=True, body="Hello",
    )
    enrollment = Enrollment.objects.create(
        student=student, course_offering=offering, status="active",
    )
    return {
        "institution": inst, "course": course, "offering": offering,
        "module": module, "item": item, "enrollment": enrollment,
    }


class TestSectionsAndPlacement:
    def test_content_item_creates_default_section_and_activity(self, setup):
        from academic.models import Activity, CourseSection
        section = CourseSection.objects.get(course=setup["course"])
        assert section.title == "General"
        activity = Activity.objects.get(content_item=setup["item"])
        assert activity.course_id == setup["course"].id
        assert activity.section_id == section.id
        assert activity.title == "Intro Reading"
        assert activity.activity_type == "content_item"

    def test_existing_content_item_api_still_creates_placement(self, setup, instructor):
        from academic.models import Activity
        c = _client(instructor)
        payload = {
            "module": setup["module"].id,
            "title": "API Item",
            "content_type": "rich_text",
            "order": 2,
            "is_published": True,
            "body": "Created through the existing API",
        }
        r = c.post("/api/content-items/", payload, format="json")
        assert r.status_code == 201, r.content
        item_id = r.data["id"]
        activity = Activity.objects.get(content_item_id=item_id)
        assert activity.course_id == setup["course"].id
        assert activity.title == "API Item"

    def test_assessment_creates_activity_placement(self, setup):
        from academic.models import Activity
        from assessment.models import Assessment
        assessment = Assessment.objects.create(
            course_offering=setup["offering"], title="Quiz 1",
            status="published",
        )
        activity = Activity.objects.get(assessment=assessment)
        assert activity.activity_type == "assessment"
        assert activity.is_visible is True
        assert activity.section.course_id == setup["course"].id

    def test_section_crud_and_reorder(self, setup, instructor, student):
        c = _client(instructor)
        r1 = c.post(SECTIONS_URL, {
            "course": setup["course"].id, "title": "Week 2", "order": 1,
        }, format="json")
        assert r1.status_code == 201, r1.content
        r2 = c.post(SECTIONS_URL, {
            "course": setup["course"].id, "title": "Week 3", "order": 2,
        }, format="json")
        assert r2.status_code == 201, r2.content
        from academic.models import CourseSection
        general = CourseSection.objects.get(course=setup["course"], title="General")
        r = c.post(
            f"{SECTIONS_URL}reorder/",
            {
                "course_id": setup["course"].id,
                "ordered_ids": [r1.data["id"], r2.data["id"], general.id],
            },
            format="json",
        )
        assert r.status_code == 200, r.content
        orders = {row["title"]: row["order"] for row in r.data}
        assert orders["Week 2"] == 0
        assert orders["Week 3"] == 1
        assert orders["General"] == 2

        sc = _client(student)
        denied = sc.post(SECTIONS_URL, {
            "course": setup["course"].id, "title": "Nope",
        }, format="json")
        assert denied.status_code == 403

    def test_activity_move_between_sections(self, setup, instructor):
        from academic.models import Activity, CourseSection
        c = _client(instructor)
        sec = CourseSection.objects.create(
            course=setup["course"], title="Week 2", order=1,
        )
        activity = Activity.objects.get(content_item=setup["item"])
        r = c.post(
            f"{ACTIVITIES_URL}{activity.id}/move/",
            {"section": sec.id}, format="json",
        )
        assert r.status_code == 200, r.content
        activity.refresh_from_db()
        assert activity.section_id == sec.id
        assert r.data["section"] == sec.id

        from academic.models import Course
        other_course = Course.objects.create(
            institution=setup["institution"], code=f"OTHER{uuid.uuid4().hex[:4]}",
            title="Other",
        )
        other_section = CourseSection.objects.create(
            course=other_course, title="Other Section", order=0,
        )
        bad = c.post(
            f"{ACTIVITIES_URL}{activity.id}/move/",
            {"section": other_section.id}, format="json",
        )
        assert bad.status_code == 400


class TestAvailabilityTree:
    def _node(self, owner_type, owner_id, *, node_type="condition", **extra):
        from academic.models import AvailabilityNode
        return AvailabilityNode.objects.create(
            owner_type=owner_type, owner_id=owner_id,
            node_type=node_type, **extra,
        )

    def test_and_tree_with_completion_and_date(self, setup, student):
        from academic.models import Activity, ActivityCompletion
        from academic.services import availability_service
        prereq_item = setup["item"]
        prereq_activity = Activity.objects.get(content_item=prereq_item)
        ActivityCompletion.objects.create(
            activity=prereq_activity, user=student, state="complete",
        )
        target_module = setup["module"]
        from academic.models import ContentItem
        target = ContentItem.objects.create(
            module=target_module, title="Target", content_type="rich_text",
            order=3, is_published=True, body="Target",
        )
        target_activity = Activity.objects.get(content_item=target)
        root = self._node(
            "activity", target_activity.id, node_type="group", operator="and",
        )
        future = (timezone.now() + timedelta(days=2)).isoformat()
        self._node(
            "activity", target_activity.id, parent=root,
            condition_type="completion", params={"activity_id": prereq_activity.id},
        )
        date_node = self._node(
            "activity", target_activity.id, parent=root,
            condition_type="date", params={"release_at": future},
        )
        state = availability_service.evaluate_availability(
            "activity", target_activity.id, student,
        )
        assert state.available is False
        assert any("Not available yet" in reason for reason in state.reasons)

        date_node.params = {"release_at": (timezone.now() - timedelta(days=1)).isoformat()}
        date_node.save()
        state = availability_service.evaluate_availability(
            "activity", target_activity.id, student,
        )
        assert state.available is True

    def test_or_tree_and_api_creation(self, setup, instructor, student):
        from academic.models import Activity, ContentItem
        from academic.services import availability_service
        target = ContentItem.objects.create(
            module=setup["module"], title="OR target", content_type="rich_text",
            order=4, is_published=True, body="x",
        )
        target_activity = Activity.objects.get(content_item=target)
        c = _client(instructor)
        root = c.post(NODES_URL, {
            "owner_type": "activity", "owner_id": target_activity.id,
            "node_type": "group", "operator": "or",
        }, format="json")
        assert root.status_code == 201, root.content
        root_id = root.data["id"]
        # First child fails (specific user list does not include student).
        r1 = c.post(NODES_URL, {
            "owner_type": "activity", "owner_id": target_activity.id,
            "parent": root_id, "condition_type": "user",
            "params": {"user_ids": [999999]},
        }, format="json")
        assert r1.status_code == 201, r1.content
        # Second child passes (date in past).
        r2 = c.post(NODES_URL, {
            "owner_type": "activity", "owner_id": target_activity.id,
            "parent": root_id, "condition_type": "date",
            "params": {"release_at": (timezone.now() - timedelta(days=1)).isoformat()},
        }, format="json")
        assert r2.status_code == 201, r2.content
        state = availability_service.evaluate_availability(
            "activity", target_activity.id, student,
        )
        assert state.available is True

    def test_legacy_content_rule_still_blocks_activity(self, setup, student):
        from academic.models import Activity, ContentAvailabilityRule, ContentItem
        from academic.services import availability_service
        prereq = ContentItem.objects.create(
            module=setup["module"], title="Prereq", content_type="rich_text",
            order=5, is_published=True, body="pre",
        )
        ContentAvailabilityRule.objects.create(
            content_item=setup["item"], rule_type="sequence",
            params={"prerequisite_item_id": prereq.id},
        )
        activity = Activity.objects.get(content_item=setup["item"])
        state = availability_service.evaluate_availability(
            "activity", activity.id, student,
        )
        assert state.available is False
        assert "Complete the previous item first." in state.reasons

    def test_student_cannot_create_availability_node(self, setup, student):
        from academic.models import Activity
        activity = Activity.objects.get(content_item=setup["item"])
        r = _client(student).post(NODES_URL, {
            "owner_type": "activity", "owner_id": activity.id,
            "condition_type": "date",
            "params": {"release_at": timezone.now().isoformat()},
        }, format="json")
        assert r.status_code == 403


class TestCompletion:
    def test_manual_completion_and_override(self, setup, instructor, student):
        from academic.models import Activity, ActivityCompletion, ActivityCompletionRule
        activity = Activity.objects.get(content_item=setup["item"])
        ActivityCompletionRule.objects.create(
            activity=activity, mode="manual",
        )
        c = _client(student)
        r = c.post(f"{ACTIVITIES_URL}{activity.id}/complete/", {}, format="json")
        assert r.status_code == 200, r.content
        assert r.data["state"] == "complete"
        assert ActivityCompletion.objects.get(
            activity=activity, user=student,
        ).is_complete

        # Student cannot override.
        denied = c.post(
            f"{ACTIVITIES_URL}{activity.id}/override/",
            {"user": student.id, "state": "incomplete"}, format="json",
        )
        assert denied.status_code == 403

        ic = _client(instructor)
        over = ic.post(
            f"{ACTIVITIES_URL}{activity.id}/override/",
            {"user": student.id, "state": "incomplete", "reason": "Test override"},
            format="json",
        )
        assert over.status_code == 200, over.content
        assert over.data["state"] == "incomplete"
        assert over.data["override_reason"] == "Test override"

    def test_auto_completion_requires_view_and_submit(self, setup, instructor, student):
        from academic.models import Activity, ActivityCompletionRule
        from academic.services import completion_service
        from assessment.models import Assessment, AssessmentAttempt
        assessment = Assessment.objects.create(
            course_offering=setup["offering"], title="Auto Quiz",
            status="published", max_attempts=2,
        )
        activity = Activity.objects.get(assessment=assessment)
        ActivityCompletionRule.objects.create(
            activity=activity, mode="auto", require_view=True,
            require_submit=True, require_pass_grade=True,
        )
        r = _client(student).post(
            f"{ACTIVITIES_URL}{activity.id}/mark-viewed/", {}, format="json",
        )
        assert r.status_code == 200, r.content
        assert r.data["state"] == "incomplete"

        AssessmentAttempt.objects.create(
            assessment=assessment, student=student, attempt_number=1,
            deadline_at=timezone.now() + timedelta(hours=1),
            status="submitted", submitted_at=timezone.now(),
            total_score=80, passed=True,
        )
        completion = completion_service.evaluate_activity_completion(activity, student)
        assert completion.state == "complete_pass"
        assert completion.completed_at is not None

    def test_course_completion_criteria_aggregation(self, setup, student):
        from academic.models import (
            Activity,
            ActivityCompletion,
            CourseCompletion,
            CourseCompletionCriteria,
            CourseCompletionSettings,
        )
        from academic.services import completion_service
        item2 = __import__("academic.models", fromlist=["ContentItem"]).ContentItem.objects.create(
            module=setup["module"], title="Second", content_type="rich_text",
            order=6, is_published=True, body="2",
        )
        a1 = Activity.objects.get(content_item=setup["item"])
        a2 = Activity.objects.get(content_item=item2)
        CourseCompletionSettings.objects.update_or_create(
            course=setup["course"],
            defaults={"enabled": True, "aggregation_method": "all"},
        )
        CourseCompletionCriteria.objects.create(
            course=setup["course"], criteria_type="activity",
            params={"activity_ids": [a1.id, a2.id]}, order=0,
        )
        completion = completion_service.evaluate_course_completion(
            setup["course"], student, enrollment=setup["enrollment"],
        )
        assert completion.status == "incomplete"
        ActivityCompletion.objects.create(activity=a1, user=student, state="complete")
        completion = completion_service.evaluate_course_completion(
            setup["course"], student, enrollment=setup["enrollment"],
        )
        assert completion.status == "incomplete"
        ActivityCompletion.objects.create(activity=a2, user=student, state="complete")
        completion = completion_service.evaluate_course_completion(
            setup["course"], student, enrollment=setup["enrollment"],
        )
        assert completion.status == "complete"
        assert completion.time_completed is not None

        # Fraction aggregation: one of two criteria satisfies at 0.5.
        CourseCompletion.objects.filter(course=setup["course"], user=student).delete()
        CourseCompletionCriteria.objects.filter(course=setup["course"]).delete()
        settings_obj = CourseCompletionSettings.objects.get(course=setup["course"])
        settings_obj.aggregation_method = "fraction"
        settings_obj.aggregation_value = "0.5"
        settings_obj.save()
        CourseCompletionCriteria.objects.create(
            course=setup["course"], criteria_type="activity",
            params={"activity_ids": [a1.id]}, order=0,
        )
        CourseCompletionCriteria.objects.create(
            course=setup["course"], criteria_type="self",
            params={"completed": False}, order=1,
        )
        completion = completion_service.evaluate_course_completion(
            setup["course"], student, enrollment=setup["enrollment"],
        )
        assert completion.status == "complete"

    def test_course_completion_api_and_grade_criterion(self, setup, instructor, student):
        from academic.models import (
            CourseCompletionSettings,
        )
        from academic.models.gradebook import GradeRecord
        CourseCompletionSettings.objects.create(
            course=setup["course"], enabled=True, aggregation_method="all",
        )
        r = _client(instructor).post(COURSE_CRITERIA_URL, {
            "course": setup["course"].id, "criteria_type": "grade",
            "params": {"min_grade": 50}, "order": 0,
        }, format="json")
        assert r.status_code == 201, r.content
        GradeRecord.objects.create(
            student=student, course_offering=setup["offering"],
            total_score=75, state="published", version=1,
        )
        response = _client(student).get(
            f"/api/courses/{setup['course'].id}/completion/me/",
        )
        assert response.status_code == 200, response.content
        assert response.data["status"] == "complete"

    def test_course_page_endpoint(self, setup, instructor, student, other_student):
        from academic.models import Activity, ContentItem
        # A formatted future-restricted activity.
        target = ContentItem.objects.create(
            module=setup["module"], title="Future Reading", content_type="rich_text",
            order=7, is_published=True, body="later",
        )
        activity = Activity.objects.get(content_item=target)
        activity.release_at = timezone.now() + timedelta(days=3)
        activity.save()
        # A hidden item should not be shown to students on the new course page.
        ContentItem.objects.create(
            module=setup["module"], title="Hidden", content_type="rich_text",
            order=8, is_published=False, body="hidden",
        )

        c = _client(student)
        r = c.get(f"/api/offerings/{setup['offering'].id}/course-page/")
        assert r.status_code == 200, r.content
        assert r.data["format"] == "topics"
        assert len(r.data["sections"]) == 1
        rows = {row["title"]: row for row in r.data["sections"][0]["activities"]}
        assert "Intro Reading" in rows
        assert rows["Intro Reading"]["locked"] is False
        assert rows["Future Reading"]["locked"] is True
        assert "Not available yet" in rows["Future Reading"]["lock_reason"]
        assert "Hidden" not in rows

        # Staff see the future activity unlocked.
        sr = _client(instructor).get(
            f"/api/offerings/{setup['offering'].id}/course-page/",
        )
        assert sr.status_code == 200
        staff_rows = {row["title"]: row for row in sr.data["sections"][0]["activities"]}
        assert staff_rows["Future Reading"]["locked"] is False

        # Non-enrolled user cannot open the course page.
        denied = _client(other_student).get(
            f"/api/offerings/{setup['offering'].id}/course-page/",
        )
        assert denied.status_code == 403
