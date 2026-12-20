"""Phase 4 tests: completion report, nested availability, calendar, notifications."""
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "Phase4Cal123!"
ASSIGNMENTS_URL = "/api/assignments/"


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
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user)
    return client


@pytest.fixture
def student(db):
    return _user("cstudent", "student", first_name="Sam", last_name="Student")


@pytest.fixture
def other_student(db):
    return _user("cother", "student", first_name="Ola", last_name="Other")


@pytest.fixture
def instructor(db):
    return _user("cinstructor", "instructor")


@pytest.fixture
def setup(db, instructor, student, other_student):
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
    inst = Institution.objects.create(name=f"P4Cal Inst {suffix}", short_name=f"P4K{suffix}")
    session = AcademicSession.objects.create(
        institution=inst, name="2026", start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31), is_current=True,
    )
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"P4K{suffix}",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 20),
        registration_open=date(2026, 8, 1), registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 10), drop_deadline=date(2026, 9, 20),
        grade_submission_deadline=date(2026, 12, 20),
    )
    course = Course.objects.create(
        institution=inst, code=f"P4K{suffix}", title="Phase 4 Course", credits=3,
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01",
        instructor=instructor, status="open",
    )
    module = CourseModule.objects.create(
        course=course, title="Week 1", order=0, is_published=True,
    )
    item = ContentItem.objects.create(
        module=module, title="Prereq Reading", content_type="rich_text",
        order=1, is_published=True, body="Read me",
    )
    enrollment = Enrollment.objects.create(
        student=student, course_offering=offering, status="active",
    )
    Enrollment.objects.create(
        student=other_student, course_offering=offering, status="active",
    )
    return {
        "institution": inst, "course": course, "offering": offering,
        "module": module, "item": item, "enrollment": enrollment,
        "student": student, "other_student": other_student,
        "instructor": instructor,
    }


class TestCompletionReport:
    def test_completion_report_staff_and_student(self, setup):
        from academic.models import (
            Activity,
            ActivityCompletion,
            CourseCompletionCriteria,
            CourseCompletionSettings,
        )
        course = setup["course"]
        activity = Activity.objects.get(content_item=setup["item"])
        CourseCompletionSettings.objects.create(
            course=course, enabled=True, aggregation_method="all",
        )
        CourseCompletionCriteria.objects.create(
            course=course, criteria_type="activity",
            params={"activity_ids": [activity.id]}, order=0,
        )
        ActivityCompletion.objects.create(
            activity=activity, user=setup["student"], state="complete",
        )
        instructor = _client(setup["instructor"])
        report = instructor.get(f"/api/courses/{course.id}/completion/report/")
        assert report.status_code == 200, report.content
        assert report.data["total"] == 2
        assert report.data["complete"] == 1
        assert report.data["incomplete"] == 1
        assert report.data["completion_rate"] == 50.0
        by_student = {
            row["student_id"]: row for row in report.data["students"]
        }
        assert by_student[setup["student"].id]["status"] == "complete"
        assert by_student[setup["other_student"].id]["status"] == "incomplete"
        assert by_student[setup["student"].id]["criteria_status"]

        student = _client(setup["student"])
        denied = student.get(f"/api/courses/{course.id}/completion/report/")
        assert denied.status_code == 403

    def test_course_completion_notification_once(self, setup):
        from academic.models import (
            Activity,
            CourseCompletionCriteria,
            CourseCompletionSettings,
        )
        from academic.services import completion_service
        from communications.models import InAppNotification
        course = setup["course"]
        activity = Activity.objects.get(content_item=setup["item"])
        CourseCompletionSettings.objects.create(
            course=course, enabled=True, aggregation_method="all",
        )
        CourseCompletionCriteria.objects.create(
            course=course, criteria_type="activity",
            params={"activity_ids": [activity.id]}, order=0,
        )
        completion_service.set_manual_complete(activity, setup["student"])
        completion_service.evaluate_course_completion(
            course, setup["student"], enrollment=setup["enrollment"],
        )
        notifications = InAppNotification.objects.filter(
            recipient=setup["student"],
            title__startswith="Course completed",
        )
        assert notifications.count() == 1
        assert notifications.first().body
        assert notifications.first().notification_type == "general"


class TestAssignmentNotificationsAndCalendar:
    def test_released_assignment_grade_creates_notification(self, setup):
        from communications.models import InAppNotification
        instructor = _client(setup["instructor"])
        assignment = instructor.post(ASSIGNMENTS_URL, {
            "offering": setup["offering"].id, "title": "Essay 1",
        }, format="json")
        assert assignment.status_code == 201, assignment.content
        student = _client(setup["student"])
        submitted = student.post(
            f"{ASSIGNMENTS_URL}{assignment.data['id']}/submit/",
            {"text_content": "My work"}, format="json",
        )
        assert submitted.status_code == 200, submitted.content
        graded = instructor.post(
            f"{ASSIGNMENTS_URL}{assignment.data['id']}/grade/",
            {"submission": submitted.data["id"], "raw_grade": 80},
            format="json",
        )
        assert graded.status_code == 200, graded.content
        notification = InAppNotification.objects.filter(
            recipient=setup["student"],
            notification_type="grade_posted",
        ).last()
        assert notification is not None
        assert "Essay 1" in notification.body

    def test_assignment_due_date_syncs_calendar_event(self, setup):
        from academic.models import CalendarEvent
        instructor = _client(setup["instructor"])
        due = timezone.now() + timedelta(days=5)
        assignment = instructor.post(ASSIGNMENTS_URL, {
            "offering": setup["offering"].id, "title": "Synced Essay",
            "due_at": due.isoformat(),
        }, format="json")
        assert assignment.status_code == 201, assignment.content
        event = CalendarEvent.objects.get(
            source_key=f"assignment:{assignment.data['id']}",
        )
        assert event.event_type == "deadline"
        assert event.course_offering_id == setup["offering"].id
        assert event.title == "Deadline: Synced Essay"
        assert event.start_datetime == due

        new_due = timezone.now() + timedelta(days=9)
        updated = instructor.patch(
            f"{ASSIGNMENTS_URL}{assignment.data['id']}/",
            {"due_at": new_due.isoformat()}, format="json",
        )
        assert updated.status_code == 200, updated.content
        event.refresh_from_db()
        assert event.start_datetime == new_due
        assert CalendarEvent.objects.filter(
            source_key=f"assignment:{assignment.data['id']}",
        ).count() == 1

        cleared = instructor.patch(
            f"{ASSIGNMENTS_URL}{assignment.data['id']}/",
            {"due_at": None}, format="json",
        )
        assert cleared.status_code == 200, cleared.content
        assert not CalendarEvent.objects.filter(
            source_key=f"assignment:{assignment.data['id']}",
        ).exists()

    def test_lesson_deadline_sync_and_delete_cleanup(self, setup):
        from academic.models import CalendarEvent, Lesson
        deadline = timezone.now() + timedelta(days=3)
        lesson = Lesson.objects.create(
            offering=setup["offering"], title="Lesson Deadline",
            deadline_at=deadline, created_by=setup["instructor"],
        )
        event = CalendarEvent.objects.get(source_key=f"lesson:{lesson.id}")
        assert event.event_type == "deadline"
        assert event.start_datetime == deadline
        key = f"lesson:{lesson.id}"
        lesson.delete()
        assert not CalendarEvent.objects.filter(source_key=key).exists()


class TestNestedAvailability:
    def _activity(self, setup, title):
        from academic.models import Activity, ContentItem
        item = ContentItem.objects.create(
            module=setup["module"], title=title, content_type="rich_text",
            order=5, is_published=True, body="x",
        )
        return Activity.objects.get(content_item=item)

    def _node(self, activity, **extra):
        from academic.models import AvailabilityNode
        return AvailabilityNode.objects.create(
            owner_type="activity", owner_id=activity.id, **extra,
        )

    def test_nested_completion_and_grade_conditions(self, setup):
        from academic.models import (
            ActivityCompletion,
            AssessmentComponent,
            AvailabilityNode,
            ScoreEntry,
        )
        from academic.services import availability_service
        activity = self._activity(setup, "Gated Page")
        prereq = self._activity(setup, "Prerequisite")
        component = AssessmentComponent.objects.create(
            course_offering=setup["offering"], name="Exam",
            max_score=100, weight=100,
        )
        root = self._node(activity, node_type="group", operator="or", order=0)
        date_node = self._node(
            activity, parent=root, condition_type="date",
            params={"release_at": (timezone.now() + timedelta(days=30)).isoformat()},
            order=1,
        )
        and_group = self._node(
            activity, parent=root, node_type="group", operator="and", order=0,
        )
        and_group.parent = root
        and_group.save()
        # Child nodes inherit the root owner fields.
        completion_node = AvailabilityNode.objects.create(
            owner_type="activity", owner_id=activity.id, parent=and_group,
            condition_type="completion",
            params={"activity_id": prereq.id, "state": "incomplete"},
            order=0,
        )
        grade_node = AvailabilityNode.objects.create(
            owner_type="activity", owner_id=activity.id, parent=and_group,
            condition_type="grade",
            params={"component": "Exam", "min_score": 50},
            order=1,
        )
        assert root and date_node and completion_node and grade_node

        def available():
            return availability_service.evaluate_availability(
                "activity", activity.id, setup["student"], setup["enrollment"],
            )

        # Prereq not complete, no grade: locked.
        state = available()
        assert state.available is False

        # Prereq still incomplete (condition requires state=incomplete), grade
        # below 50: locked. Complete the prerequisite later to flip completion.
        ActivityCompletion.objects.create(
            activity=prereq, user=setup["student"], state="complete",
        )
        entry = ScoreEntry.objects.create(
            student=setup["student"], component=component,
            earned_score=Decimal("40.00"), status="graded",
            graded_at=timezone.now(),
        )
        assert available().available is False

        entry.earned_score = Decimal("70.00")
        entry.save()
        # completion condition requires state=incomplete, so it is now false;
        # flip it to "complete" to exercise a true AND of completion + grade.
        completion_node.params = {"activity_id": prereq.id, "state": "complete"}
        completion_node.save()
        assert available().available is True

        # Non-negated date branch stays false, but the OR only needs one.
        grade_node.params = {"component": "Exam", "min_score": 90}
        grade_node.save()
        assert available().available is False
        grade_node.params = {"component": "Exam", "min_score": 50}
        grade_node.description = "Grade gate"
        grade_node.save()
        assert available().available is True
        assert date_node.params["release_at"]
