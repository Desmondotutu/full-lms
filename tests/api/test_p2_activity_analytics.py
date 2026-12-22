"""
P2 item 9 acceptance tests — activity instrumentation + analytics + reports.

Covers: last-access tracking (throttle, membership gate, middleware),
per-student Course Activity table, assessment Student Activity Details,
Retention Center rules/acknowledge/dismiss/resolve, the five named
course reports (JSON/CSV/PDF), AdvancedAnalyticsView routing + rollup
scoping, and the privacy rule throughout: students never see other
students' activity (403 on every surface).
"""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APIClient

from academic.models import (
    AcademicSession,
    AssessmentComponent,
    ChatChannel,
    ChatMessage,
    Course,
    CourseOffering,
    Department,
    Enrollment,
    Institution,
    ScoreEntry,
    Term,
)
from academic.models.activity_tracking import (
    CourseAccessRecord,
    RetentionAlert,
    UserActivity,
)
from academic.services.activity_tracking_service import record_access

pytestmark = pytest.mark.django_db

User = get_user_model()


@pytest.fixture
def world(db):
    inst = Institution.objects.create(name="TI", short_name="TI")
    dept = Department.objects.create(name="AVN", code="AVN", institution=inst)
    session = AcademicSession.objects.create(
        institution=inst, name="AY", code="AY26",
        start_date="2026-09-01", end_date="2027-06-15",
    )
    today = timezone.now().date()
    term = Term.objects.create(
        session=session, name="F26", code="F26",
        start_date=today - timedelta(days=60), end_date=today + timedelta(days=60),
        registration_open=today - timedelta(days=90),
        registration_close=today - timedelta(days=30),
        add_deadline=today - timedelta(days=30),
        drop_deadline=today + timedelta(days=30),
        grade_submission_deadline=today + timedelta(days=75),
    )
    course = Course.objects.create(
        institution=inst, department=dept, code="AVN101",
        title="Aviation", credits=3, level="undergraduate",
    )
    instructor = User.objects.create(
        email="instructor@test.com", first_name="Ivy", last_name="Instructor",
        role="instructor", is_active=True,
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="A1", capacity=30, status="open",
        instructor=instructor,
    )
    active_student = User.objects.create(
        email="active@test.com", first_name="Ana", last_name="Active",
        role="student", is_active=True,
    )
    idle_student = User.objects.create(
        email="idle@test.com", first_name="Ian", last_name="Idle",
        role="student", is_active=True,
    )
    for student in (active_student, idle_student):
        Enrollment.objects.create(
            student=student, course_offering=offering,
            status="active", enrollment_source="test",
        )
    # A component that was due yesterday: active student graded 50 (low),
    # idle student has no entry (missed).
    comp = AssessmentComponent.objects.create(
        course_offering=offering, name="Quiz 1", max_score=Decimal("100"),
        weight=Decimal("100"), order=1, due_at=timezone.now() - timedelta(days=1),
    )
    ScoreEntry.objects.create(
        student=active_student, component=comp,
        earned_score=Decimal("50"), status="graded",
    )
    # Idle student last touched the course 10 days ago.
    CourseAccessRecord.objects.create(
        user=idle_student, offering=offering,
        first_access_at=timezone.now() - timedelta(days=20),
        last_access_at=timezone.now() - timedelta(days=10),
        access_count=3,
    )
    CourseAccessRecord.objects.create(
        user=active_student, offering=offering,
        first_access_at=timezone.now() - timedelta(days=20),
        last_access_at=timezone.now() - timedelta(hours=1),
        access_count=9,
    )
    channel = ChatChannel.objects.create(offering=offering, name="general")
    ChatMessage.objects.create(channel=channel, author=active_student, body="hi")
    from collaboration.models import Conversation, Post

    forum = Conversation.objects.create(
        kind="discussion", course_offering=offering, title="Week 1 forum",
        author=instructor,
    )
    Post.objects.create(conversation=forum, author=active_student, body="hello")
    Post.objects.create(conversation=forum, author=active_student, body="again")
    return {
        "institution": inst, "course": course, "offering": offering,
        "instructor": instructor, "active": active_student, "idle": idle_student,
        "comp": comp, "forum": forum,
    }


@pytest.fixture
def instructor_client(world):
    client = APIClient()
    client.force_authenticate(world["instructor"])
    return client


@pytest.fixture
def student_client(world):
    client = APIClient()
    client.force_authenticate(world["active"])
    return client


# ── 1. Last-access tracking ─────────────────────────────────────────────────

class TestTracking:
    def test_record_access_creates_user_and_course_rows(self, world):
        cache.clear()
        result = record_access(
            world["active"], path=f"/api/offerings/{world['offering'].id}/calendar/",
        )
        assert result["user"] is True
        assert result["course"] is True
        assert UserActivity.objects.filter(user=world["active"]).exists()
        record = CourseAccessRecord.objects.get(
            user=world["active"], offering=world["offering"],
        )
        assert record.last_access_at >= timezone.now() - timedelta(minutes=1)

    def test_throttle_suppresses_repeat_writes(self, world):
        cache.clear()
        path = f"/api/offerings/{world['offering'].id}/calendar/"
        record_access(world["idle"], path=path)
        after_first = CourseAccessRecord.objects.get(
            user=world["idle"], offering=world["offering"],
        ).access_count
        record_access(world["idle"], path=path)
        record_access(world["idle"], path=path)
        after_repeats = CourseAccessRecord.objects.get(
            user=world["idle"], offering=world["offering"],
        ).access_count
        assert after_repeats == after_first

    def test_write_resumes_after_throttle_window(self, world):
        cache.clear()
        path = f"/api/offerings/{world['offering'].id}/calendar/"
        record_access(world["idle"], path=path)
        before = CourseAccessRecord.objects.get(
            user=world["idle"], offering=world["offering"],
        ).access_count
        cache.clear()  # cold cache; conditional UPDATE is the second guard
        record_access(
            world["idle"], path=path,
            now=timezone.now() + timedelta(seconds=301),
        )
        after = CourseAccessRecord.objects.get(
            user=world["idle"], offering=world["offering"],
        ).access_count
        assert after == before + 1

    def test_non_member_course_access_not_recorded(self, world):
        cache.clear()
        outsider = User.objects.create(
            email="outsider@test.com", first_name="O", last_name="S",
            role="student", is_active=True,
        )
        result = record_access(
            outsider, path=f"/api/offerings/{world['offering'].id}/calendar/",
        )
        assert result["course"] is False
        assert not CourseAccessRecord.objects.filter(user=outsider).exists()
        # Platform access still counts.
        assert UserActivity.objects.filter(user=outsider).exists()

    def test_analytics_and_auth_paths_excluded(self, world):
        cache.clear()
        for path in (
            f"/api/offerings/{world['offering'].id}/analytics/students/",
            "/api/analytics/",
            "/api/auth/csrf/",
        ):
            result = record_access(world["active"], path=path)
            assert result == {"user": False, "offering_id": None, "course": False}

    def test_course_path_resolves_to_enrolment_offering(self, world):
        cache.clear()
        result = record_access(
            world["idle"], path=f"/api/courses/{world['course'].id}/",
        )
        assert result["offering_id"] == world["offering"].id
        assert result["course"] is True

    def test_middleware_records_session_request(self, world):
        cache.clear()
        client = APIClient()
        client.force_login(world["idle"])
        before = CourseAccessRecord.objects.get(
            user=world["idle"], offering=world["offering"],
        ).last_access_at
        response = client.get(f"/api/offerings/{world['offering'].id}/calendar/")
        assert response.status_code in (200, 404)  # tracking rides any response
        after = CourseAccessRecord.objects.get(
            user=world["idle"], offering=world["offering"],
        ).last_access_at
        assert after > before
        assert UserActivity.objects.filter(user=world["idle"]).exists()


# ── 2. Per-student Course Activity table ────────────────────────────────────

class TestStudentActivityTable:
    def test_instructor_sees_rows_with_alerts(self, world, instructor_client):
        response = instructor_client.get(
            f"/api/offerings/{world['offering'].id}/analytics/students/"
        )
        assert response.status_code == 200
        rows = {r["student_id"]: r for r in response.data["students"]}
        idle = rows[world["idle"].id]
        assert idle["days_inactive"] >= 10
        assert idle["missed_count"] == 1
        assert idle["missed"][0]["title"] == "Quiz 1"
        assert {a["rule"] for a in idle["alerts"]} == {"inactive", "missed_work"}
        assert idle["grade_percent"] is None  # nothing graded ≠ 0%

        active = rows[world["active"].id]
        assert active["message_count"] == 1
        assert active["discussion_post_count"] == 2
        assert active["grade_percent"] == 50.0
        assert {a["rule"] for a in active["alerts"]} == {"low_grade"}
        assert response.data["at_risk_count"] == 2

    def test_student_cannot_see_others_activity(self, world, student_client):
        response = student_client.get(
            f"/api/offerings/{world['offering'].id}/analytics/students/"
        )
        assert response.status_code == 403

    def test_unassigned_instructor_forbidden(self, world):
        other = User.objects.create(
            email="other@test.com", first_name="O", last_name="I",
            role="instructor", is_active=True,
        )
        client = APIClient()
        client.force_authenticate(other)
        response = client.get(
            f"/api/offerings/{world['offering'].id}/analytics/students/"
        )
        assert response.status_code == 403


# ── 3. Assessment Student Activity Details ──────────────────────────────────

class TestAssessmentActivity:
    @pytest.fixture
    def assessment(self, world):
        from assessment.models import Assessment, AssessmentAttempt

        assessment = Assessment.objects.create(
            course_offering=world["offering"], title="Midterm",
            time_limit_minutes=60, navigation_mode="free", max_attempts=2,
            passing_score_pct=Decimal("70"), status="published",
            created_by=world["instructor"],
        )
        started = timezone.now() - timedelta(days=2)
        AssessmentAttempt.objects.create(
            assessment=assessment, student=world["active"], attempt_number=1,
            started_at=started, deadline_at=started + timedelta(hours=1),
            last_activity_at=started + timedelta(minutes=40),
            accumulated_time_seconds=2400, status="submitted",
            submitted_at=started + timedelta(minutes=40),
            percentage=Decimal("80.00"), passed=True,
        )
        return assessment

    def test_instructor_sees_attempt_details(self, world, instructor_client, assessment):
        response = instructor_client.get(
            f"/api/assessments/{assessment.id}/student-activity/"
        )
        assert response.status_code == 200
        rows = {r["student_id"]: r for r in response.data["students"]}
        active = rows[world["active"].id]
        assert active["attempt_count"] == 1
        assert active["total_time_spent_seconds"] == 2400
        assert active["attempts"][0]["percentage"] == 80.0
        assert active["first_access_at"] is not None
        idle = rows[world["idle"].id]
        assert idle["attempt_count"] == 0
        assert idle["first_access_at"] is None

    def test_student_forbidden(self, student_client, assessment):
        response = student_client.get(
            f"/api/assessments/{assessment.id}/student-activity/"
        )
        assert response.status_code == 403


# ── 4. Retention Center ─────────────────────────────────────────────────────

class TestRetention:
    def test_evaluation_creates_alerts(self, world, instructor_client):
        response = instructor_client.get(
            f"/api/offerings/{world['offering'].id}/analytics/retention/"
        )
        assert response.status_code == 200
        rules = {(a["student_id"], a["rule"]) for a in response.data["alerts"]}
        assert (world["idle"].id, "inactive") in rules
        assert (world["idle"].id, "missed_work") in rules
        assert (world["active"].id, "low_grade") in rules
        assert response.data["thresholds"]["inactivity_days"] == 7

    def test_acknowledge_and_dismiss_survive_reevaluation(self, world, instructor_client):
        base = f"/api/offerings/{world['offering'].id}/analytics/retention/"
        instructor_client.get(base)
        alert = RetentionAlert.objects.get(
            offering=world["offering"], student=world["idle"], rule="inactive",
        )
        response = instructor_client.post(
            f"{base}alerts/{alert.id}/", {"action": "acknowledge"}, format="json",
        )
        assert response.status_code == 200
        assert response.data["status"] == "acknowledged"

        other = RetentionAlert.objects.get(
            offering=world["offering"], student=world["idle"], rule="missed_work",
        )
        instructor_client.post(
            f"{base}alerts/{other.id}/", {"action": "dismiss"}, format="json",
        )

        response = instructor_client.get(base)  # re-evaluate
        by_id = {a["id"]: a for a in response.data["alerts"]}
        assert by_id[alert.id]["status"] == "acknowledged"
        assert by_id[other.id]["status"] == "dismissed"

    def test_alert_resolves_when_condition_clears(self, world, instructor_client):
        base = f"/api/offerings/{world['offering'].id}/analytics/retention/"
        instructor_client.get(base)
        # Idle student comes back and submits the missed work.
        CourseAccessRecord.objects.filter(user=world["idle"]).update(
            last_access_at=timezone.now(),
        )
        ScoreEntry.objects.create(
            student=world["idle"], component=world["comp"],
            earned_score=Decimal("90"), status="graded",
        )
        response = instructor_client.get(base)
        idle_alerts = [
            a for a in response.data["alerts"] if a["student_id"] == world["idle"].id
        ]
        assert idle_alerts == []
        assert RetentionAlert.objects.filter(
            offering=world["offering"], student=world["idle"],
            status="resolved",
        ).count() == 2

    def test_thresholds_configurable(self, world, instructor_client):
        base = f"/api/offerings/{world['offering'].id}/analytics/retention/"
        response = instructor_client.put(base, {
            "inactivity_days": 30, "missed_threshold": 5,
            "grade_below_percent": 40,
        }, format="json")
        assert response.status_code == 200
        assert response.data["thresholds"]["inactivity_days"] == 30
        assert response.data["alerts"] == []

    def test_student_forbidden(self, world, student_client):
        response = student_client.get(
            f"/api/offerings/{world['offering'].id}/analytics/retention/"
        )
        assert response.status_code == 403


# ── 5. Course reports catalogue ─────────────────────────────────────────────

REPORT_SLUGS = [
    "course-activity-overview",
    "overall-summary-user-activity",
    "student-overview",
    "course-performance",
    "user-activity-in-forums",
]


class TestCourseReports:
    def test_catalogue_lists_five_named_reports(self, world, instructor_client):
        response = instructor_client.get(
            f"/api/offerings/{world['offering'].id}/analytics/reports/"
        )
        assert response.status_code == 200
        titles = [r["title"] for r in response.data["reports"]]
        assert titles == [
            "Course Activity Overview",
            "Overall Summary of User Activity",
            "Student Overview",
            "Course Performance",
            "User Activity in Forums",
        ]

    @pytest.mark.parametrize("slug", REPORT_SLUGS)
    def test_each_report_runs_json_csv_pdf(self, world, instructor_client, slug):
        base = f"/api/offerings/{world['offering'].id}/analytics/reports/{slug}/"
        params = {"student_id": world["active"].id}

        response = instructor_client.get(base, params)
        assert response.status_code == 200, response.content
        assert response.data["slug"] == slug
        assert response.data["headers"]
        assert response.data["row_count"] >= 1

        response = instructor_client.get(base, {**params, "format": "csv"})
        assert response.status_code == 200
        assert response["Content-Type"].startswith("text/csv")
        assert b"Student" in response.content or b"Metric" in response.content \
            or b"Component" in response.content

        response = instructor_client.get(base, {**params, "format": "pdf"})
        assert response.status_code == 200
        assert response["Content-Type"] == "application/pdf"
        assert response.content.startswith(b"%PDF")

    def test_student_overview_requires_student(self, world, instructor_client):
        response = instructor_client.get(
            f"/api/offerings/{world['offering'].id}/analytics/reports/student-overview/"
        )
        assert response.status_code == 400

    def test_date_range_parameter_accepted(self, world, instructor_client):
        today = timezone.now().date().isoformat()
        response = instructor_client.get(
            f"/api/offerings/{world['offering'].id}/analytics/reports/"
            "course-activity-overview/",
            {"date_from": "2020-01-01", "date_to": today},
        )
        assert response.status_code == 200
        assert response.data["parameters"]["date_from"] is not None

    def test_unknown_report_404(self, world, instructor_client):
        response = instructor_client.get(
            f"/api/offerings/{world['offering'].id}/analytics/reports/nope/"
        )
        assert response.status_code == 404

    def test_student_forbidden(self, world, student_client):
        for url in (
            f"/api/offerings/{world['offering'].id}/analytics/reports/",
            f"/api/offerings/{world['offering'].id}/analytics/reports/"
            "course-activity-overview/?format=csv",
        ):
            assert student_client.get(url).status_code == 403


# ── 6. Advanced analytics routing + rollup scoping ──────────────────────────

class TestAdvancedAnalyticsRouting:
    def test_scatter_routed_for_staff(self, world, instructor_client):
        response = instructor_client.get(
            "/api/analytics/",
            {"kind": "scatter", "offering_id": world["offering"].id},
        )
        assert response.status_code == 200
        assert len(response.data["points"]) == 2

    def test_scatter_forbidden_for_student(self, world, student_client):
        response = student_client.get(
            "/api/analytics/",
            {"kind": "scatter", "offering_id": world["offering"].id},
        )
        assert response.status_code == 403

    def test_submissions_routed_for_staff(self, world, instructor_client):
        response = instructor_client.get(
            "/api/analytics/",
            {"kind": "submissions", "offering_id": world["offering"].id},
        )
        assert response.status_code == 200
        assert response.data["components"][0]["graded"] == 1

    def test_rollup_admin_only_and_institution_optional(self, world, instructor_client):
        assert instructor_client.get(
            "/api/analytics/", {"kind": "rollup"},
        ).status_code == 403

        admin = User.objects.create(
            email="admin@test.com", first_name="A", last_name="D",
            role="institution_admin", is_active=True,
        )
        client = APIClient()
        client.force_authenticate(admin)
        response = client.get("/api/analytics/", {"kind": "rollup"})
        assert response.status_code == 200
        assert response.data["institution_id"] == world["institution"].id
        assert len(response.data["offerings"]) == 1
