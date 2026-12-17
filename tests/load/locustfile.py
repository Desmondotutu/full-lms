"""
Locust load test suite for AviatoLMS.

Models realistic user behavior across three roles (student, instructor,
institution-admin) plus a weighted-traffic mix.  Designed to run against the
Django REST Framework APIs served from ``http://localhost:8000/api/``.

Usage
-----
::

    cd tests/load
    locust -f locustfile.py --config=locust.conf           # use conf defaults
    locust -f locustfile.py --host=https://staging.example.com  # override host

Requirements
------------
    pip install locust
"""

from __future__ import annotations

import os
import random
import uuid
from typing import Any

from locust import HttpUser, TaskSet, between, task
from locust.exception import StopUser

# ---- Auth -------------------------------------------------------------------
CSRF_URL = "/api/auth/csrf/"
LOGIN_URL = "/api/auth/login/"
ME_URL = "/api/auth/me/"

# ---- Academic ---------------------------------------------------------------
COURSES_URL = "/api/courses/"
OFFERINGS_URL = "/api/offerings/"
MODULES_URL = "/api/modules/"
CONTENT_ITEMS_URL = "/api/content-items/"
ENROLLMENTS_URL = "/api/enrollments/"
ANNOUNCEMENTS_URL = "/api/announcements/"
BULK_IMPORT_URL = "/api/bulk-import/"
INSTITUTIONS_URL = "/api/institutions/"
DEPARTMENTS_URL = "/api/departments/"
PROGRAMS_URL = "/api/programs/"
SESSIONS_URL = "/api/sessions/"
TERMS_URL = "/api/terms/"

# ---- Gradebook --------------------------------------------------------------
GRADE_RECORDS_URL = "/api/grade-records/"
SCORE_ENTRIES_URL = "/api/score-entries/"
STUDENT_DASHBOARD_URL = "/api/student/"

# ---- Assessment -------------------------------------------------------------
ASSESSMENTS_URL = "/api/assessments/"
ATTEMPTS_URL = "/api/attempts/"
ANSWERS_URL = "/api/answers/"
MARKING_QUEUES_URL = "/api/marking-queues/"
MANUAL_MARKINGS_URL = "/api/manual-markings/"
GRADE_APPEALS_URL = "/api/grade-appeals/"

# ---- Language / SRS ---------------------------------------------------------
LANGUAGE_TESTS_URL = "/api/language-tests/"
SRS_DECKS_URL = "/api/srs/decks/"
SRS_PROGRESS_URL = "/api/srs/progress/"
SRS_REVIEWS_URL = "/api/srs/reviews/"
SRS_SESSIONS_URL = "/api/srs/sessions/"

# ---- Diagnostics ------------------------------------------------------------
DIAGNOSTIC_TESTS_URL = "/api/diagnostics/tests/"
SKILL_PROFILES_URL = "/api/diagnostics/profiles/"
LEARNING_PATHS_URL = "/api/diagnostics/paths/"

# ---- Analytics --------------------------------------------------------------
ANALYTICS_SNAPSHOTS_URL = "/api/analytics/snapshots/"
ANALYTICS_COHORTS_URL = "/api/analytics/cohorts/"
ANALYTICS_INSTRUCTOR_URL = "/api/analytics/instructor/"
ANALYTICS_ITEMS_URL = "/api/analytics/items/"

# ---- AI ---------------------------------------------------------------------
AI_FEATURE_FLAGS_URL = "/api/ai/feature-flags/"
AI_EVALUATIONS_URL = "/api/ai/evaluations/"
AI_MODELS_URL = "/api/ai/models/"
AI_PROMPTS_URL = "/api/ai/prompts/"

# ---- Notifications / Files / Dashboard -------------------------------------
NOTIFICATIONS_URL = "/api/notifications/"
FILES_URL = "/api/files/"
DASHBOARD_URL = "/api/dashboard/"


# ============================================================================
#  Helper utilities
# ============================================================================


def _pick(*items: str) -> str:
    """Return a random item so payloads vary across virtual users."""
    return random.choice(items)


def _uuid() -> str:
    return str(uuid.uuid4())


# -- CSRF helpers ------------------------------------------------------------
# Mirrors frontend/src/api/client.ts: the frontend async-fetches a cookie from
# /api/auth/csrf/ and retries on 403.  Locust is synchronous so we replicate
# the pattern in steps.


def fetch_csrf(user: HttpUser) -> None:
    """GET /api/auth/csrf/ to prime the csrftoken cookie."""
    with user.client.get(CSRF_URL, catch_response=True) as resp:
        if resp.status_code == 200:
            resp.success()
        else:
            resp.failure(f"CSRF fetch returned {resp.status_code}")


def _csrf_header(user: HttpUser) -> dict[str, str]:
    """Return {'X-CSRFToken': '<value>'} from the cookie jar, or empty dict."""
    for cookie in user.client.cookies:
        if cookie.name == "csrftoken":
            return {"X-CSRFToken": cookie.value}
    return {}


# -- Auth helpers ------------------------------------------------------------


def authenticate(user: HttpUser, username: str, password: str) -> bool:
    """Log in and return True on success.  Fetches CSRF cookie first."""
    fetch_csrf(user)

    with user.client.post(
        LOGIN_URL,
        json={"login": username, "password": password},
        headers=_csrf_header(user),
        catch_response=True,
    ) as resp:
        if resp.status_code == 200:
            resp.success()
            return True
        resp.failure(f"Login failed ({resp.status_code}): {resp.text}")
        return False


# -- Mutation wrappers (CSRF-aware) -------------------------------------------


def _post(user: HttpUser, url: str, json_body: dict | None = None, **kw) -> Any:
    """POST with CSRF header, retrying once on 403 (mirrors client.ts pattern)."""
    headers = {**_csrf_header(user), "Content-Type": "application/json"}
    with user.client.post(url, json=json_body, headers=headers, catch_response=True, **kw) as resp:
        if resp.status_code == 403 and not kw.get("_retried"):
            fetch_csrf(user)
            headers = {**_csrf_header(user), "Content-Type": "application/json"}
            with user.client.post(
                url,
                json=json_body,
                headers=headers,
                catch_response=True,
                name=resp.request.label,
            ) as r2:
                return r2
        return resp


def _patch(user: HttpUser, url: str, json_body: dict | None = None, **kw) -> Any:
    headers = {**_csrf_header(user), "Content-Type": "application/json"}
    with user.client.patch(url, json=json_body, headers=headers, catch_response=True, **kw) as resp:
        return resp


def _safe_get(user: HttpUser, url: str, **kw) -> Any:
    with user.client.get(url, catch_response=True, **kw) as resp:
        return resp


# -- Session data (seeded once per simulated user) ----------------------------


class TestData:
    """Lazily-populated references discovered during the user session."""

    def __init__(self) -> None:
        self.course_ids: list[int] = []
        self.offering_ids: list[int] = []
        self.assessment_ids: list[int] = []
        self.attempt_id: int | None = None
        self.deck_ids: list[int] = []
        self.progress_ids: list[int] = []
        self.marking_queue_ids: list[int] = []
        self.appeal_ids: list[int] = []
        self.announcement_ids: list[int] = []


# ============================================================================
#  TaskSets
# ============================================================================


class StudentTasks(TaskSet):
    """Simulates a logged-in student: browse, learn, assess, SRS, gradebook."""

    data: TestData

    def on_start(self) -> None:
        self.data = TestData()
        username = os.environ.get("LOCUST_STUDENT_USER", "student@test.local")
        password = os.environ.get("LOCUST_STUDENT_PASS", "testpass123")
        if not authenticate(self.user, username, password):
            raise StopUser()

    # -- Browsing & content --------------------------------------------------

    @task(15)
    def browse_courses(self) -> None:
        """Browse the course catalog."""
        resp = _safe_get(self.user, f"{COURSES_URL}?page=1")
        if resp.status_code == 200:
            results = resp.json().get("results", [])
            if results:
                self.data.course_ids = [c["id"] for c in results]

    @task(12)
    def view_course_detail(self) -> None:
        """View a single course with modules and content."""
        if not self.data.course_ids:
            resp = _safe_get(self.user, f"{COURSES_URL}?page=1")
            if resp.status_code == 200:
                results = resp.json().get("results", [])
                if results:
                    self.data.course_ids = [c["id"] for c in results]
        if self.data.course_ids:
            cid = random.choice(self.data.course_ids)
            _safe_get(self.user, f"{COURSES_URL}{cid}/")

    @task(10)
    def view_modules(self) -> None:
        """List modules for a course."""
        if not self.data.course_ids:
            return
        cid = random.choice(self.data.course_ids)
        _safe_get(self.user, f"{MODULES_URL}?course_id={cid}")

    @task(8)
    def view_content_items(self) -> None:
        """View learning content items."""
        _safe_get(self.user, f"{CONTENT_ITEMS_URL}?page=1&page_size=20")

    @task(8)
    def view_offerings(self) -> None:
        """Browse course offerings."""
        resp = _safe_get(self.user, f"{OFFERINGS_URL}?page=1")
        if resp.status_code == 200:
            results = resp.json().get("results", [])
            if results:
                self.data.offering_ids = [o["id"] for o in results]

    @task(8)
    def view_enrollments(self) -> None:
        """View own enrollments."""
        _safe_get(self.user, f"{ENROLLMENTS_URL}?page=1")

    # -- Assessment flow -----------------------------------------------------

    @task(6)
    def list_assessments(self) -> None:
        """Browse available assessments."""
        resp = _safe_get(self.user, f"{ASSESSMENTS_URL}?page=1")
        if resp.status_code == 200:
            results = resp.json().get("results", [])
            if results:
                self.data.assessment_ids = [a["id"] for a in results]

    @task(4)
    def start_assessment(self) -> None:
        """Start a new assessment attempt (rate-limited: 30/min)."""
        if not self.data.assessment_ids:
            resp = _safe_get(self.user, f"{ASSESSMENTS_URL}?page=1")
            if resp.status_code == 200:
                results = resp.json().get("results", [])
                if results:
                    self.data.assessment_ids = [a["id"] for a in results]
        if self.data.assessment_ids:
            aid = random.choice(self.data.assessment_ids)
            resp = _post(
                self.user,
                f"{ATTEMPTS_URL}",
                json_body={
                    "assessment_id": aid,
                },
            )
            if resp.status_code == 201:
                self.data.attempt_id = resp.json().get("id")

    @task(3)
    def record_activity(self) -> None:
        """Heartbeat to keep attempt alive."""
        if not self.data.attempt_id:
            return
        _post(self.user, f"{ATTEMPTS_URL}{self.data.attempt_id}/record_activity/")

    @task(5)
    def answer_question(self) -> None:
        """Save an answer for the current attempt."""
        if not self.data.attempt_id:
            return
        _post(
            self.user,
            f"{ANSWERS_URL}",
            json_body={
                "attempt_id": self.data.attempt_id,
                "question_version_id": random.randint(1, 1000),
                "answer_data": {"selected": _pick("A", "B", "C", "D")},
                "status": "answered",
                "question_order": random.randint(1, 20),
            },
        )

    @task(4)
    def autosave_answers(self) -> None:
        """Autosave checkpoint (rate-limited: 120/min)."""
        if not self.data.attempt_id:
            return
        _post(
            self.user,
            f"{ATTEMPTS_URL}{self.data.attempt_id}/autosave/",
            json_body={
                "idempotency_key": _uuid(),
                "answers": [
                    {
                        "question_version_id": random.randint(1, 1000),
                        "answer_data": {"selected": _pick("A", "B", "C", "D")},
                        "status": "saved",
                        "section_order": 1,
                        "question_order": i + 1,
                        "time_spent_seconds": random.randint(5, 120),
                    }
                    for i in range(random.randint(1, 5))
                ],
            },
        )

    @task(2)
    def submit_assessment(self) -> None:
        """Submit the current attempt for grading."""
        if not self.data.attempt_id:
            return
        _post(
            self.user,
            f"{ATTEMPTS_URL}{self.data.attempt_id}/submit/",
            json_body={"confirm": True},
        )
        self.data.attempt_id = None  # consumed

    # -- SRS practice --------------------------------------------------------

    @task(7)
    def list_srs_decks(self) -> None:
        """List available SRS decks."""
        resp = _safe_get(self.user, f"{SRS_DECKS_URL}?page=1")
        if resp.status_code == 200:
            results = resp.json().get("results", [])
            if results:
                self.data.deck_ids = [d["id"] for d in results]

    @task(6)
    def get_due_items(self) -> None:
        """Fetch items due for review today."""
        if not self.data.deck_ids:
            resp = _safe_get(self.user, f"{SRS_DECKS_URL}?page=1")
            if resp.status_code == 200:
                results = resp.json().get("results", [])
                if results:
                    self.data.deck_ids = [d["id"] for d in results]
        if self.data.deck_ids:
            did = random.choice(self.data.deck_ids)
            _safe_get(self.user, f"{SRS_DECKS_URL}{did}/due_items/")

    @task(5)
    def get_srs_progress(self) -> None:
        """View SRS card progress."""
        resp = _safe_get(self.user, f"{SRS_PROGRESS_URL}?page=1")
        if resp.status_code == 200:
            results = resp.json().get("results", [])
            if results:
                self.data.progress_ids = [p["id"] for p in results]

    @task(4)
    def submit_srs_review(self) -> None:
        """Submit an SM-2 review with quality rating 0-5."""
        if not self.data.progress_ids:
            resp = _safe_get(self.user, f"{SRS_PROGRESS_URL}?page=1")
            if resp.status_code == 200:
                results = resp.json().get("results", [])
                if results:
                    self.data.progress_ids = [p["id"] for p in results]
        if self.data.progress_ids:
            pid = random.choice(self.data.progress_ids)
            # SM-2 quality: 0=complete blackout, 5=perfect recall
            # Realistic distribution: mostly 3-5, occasionally 0-2
            quality = random.choices(
                [0, 1, 2, 3, 4, 5],
                weights=[3, 5, 10, 25, 35, 22],
                k=1,
            )[0]
            _post(
                self.user,
                f"{SRS_PROGRESS_URL}{pid}/review/",
                json_body={"quality": quality},
            )

    @task(3)
    def start_srs_session(self) -> None:
        """Begin a new SRS practice session."""
        if not self.data.deck_ids:
            return
        did = random.choice(self.data.deck_ids)
        _post(self.user, f"{SRS_SESSIONS_URL}", json_body={"deck_id": did})

    @task(3)
    def view_srs_review_log(self) -> None:
        """View past SRS review history."""
        _safe_get(self.user, f"{SRS_REVIEWS_URL}?page=1&page_size=10")

    # -- Gradebook -----------------------------------------------------------

    @task(6)
    def view_grade_records(self) -> None:
        """View grade records."""
        _safe_get(self.user, f"{GRADE_RECORDS_URL}?page=1")

    @task(5)
    def view_student_dashboard(self) -> None:
        """View the consolidated student dashboard (gradebook overview)."""
        _safe_get(self.user, f"{STUDENT_DASHBOARD_URL}1/")

    # -- Analytics & diagnostics ---------------------------------------------

    @task(4)
    def view_performance_snapshots(self) -> None:
        """View personal performance analytics."""
        _safe_get(self.user, f"{ANALYTICS_SNAPSHOTS_URL}?page=1")

    @task(3)
    def view_language_tests(self) -> None:
        """Browse available language tests."""
        _safe_get(self.user, f"{LANGUAGE_TESTS_URL}?page=1")

    @task(2)
    def view_diagnostic_tests(self) -> None:
        """View diagnostic assessments."""
        _safe_get(self.user, f"{DIAGNOSTIC_TESTS_URL}?page=1")

    @task(2)
    def view_skill_profile(self) -> None:
        """View own skill profile."""
        _safe_get(self.user, f"{SKILL_PROFILES_URL}?page=1")

    @task(3)
    def view_notifications(self) -> None:
        """Check notifications."""
        _safe_get(self.user, f"{NOTIFICATIONS_URL}?page=1&unread_only=true")


class InstructorTasks(TaskSet):
    """Simulates a logged-in instructor: grading, analytics, announcements."""

    data: TestData

    def on_start(self) -> None:
        self.data = TestData()
        username = os.environ.get("LOCUST_INSTRUCTOR_USER", "instructor@test.local")
        password = os.environ.get("LOCUST_INSTRUCTOR_PASS", "testpass123")
        if not authenticate(self.user, username, password):
            raise StopUser()

    @task(15)
    def browse_offerings(self) -> None:
        """Browse course offerings being taught."""
        resp = _safe_get(self.user, f"{OFFERINGS_URL}?page=1")
        if resp.status_code == 200:
            results = resp.json().get("results", [])
            if results:
                self.data.offering_ids = [o["id"] for o in results]

    @task(6)
    def view_assessments(self) -> None:
        """View assessments for grading."""
        _safe_get(self.user, f"{ASSESSMENTS_URL}?page=1")

    @task(12)
    def view_marking_queues(self) -> None:
        """View manual marking queues."""
        resp = _safe_get(self.user, f"{MARKING_QUEUES_URL}?page=1")
        if resp.status_code == 200:
            results = resp.json().get("results", [])
            if results:
                self.data.marking_queue_ids = [q["id"] for q in results]

    @task(8)
    def grade_submission(self) -> None:
        """Grade a manual-marking submission."""
        if not self.data.marking_queue_ids:
            return
        qid = random.choice(self.data.marking_queue_ids)
        _post(
            self.user,
            f"{MANUAL_MARKINGS_URL}",
            json_body={
                "marking_queue_id": qid,
                "score": round(random.uniform(50, 100), 1),
                "feedback": "Good work. Please review the feedback comments.",
            },
        )

    @task(6)
    def view_grade_appeals(self) -> None:
        """View pending grade appeals."""
        resp = _safe_get(self.user, f"{GRADE_APPEALS_URL}?status=pending")
        if resp.status_code == 200:
            results = resp.json().get("results", [])
            if results:
                self.data.appeal_ids = [a["id"] for a in results]

    @task(4)
    def review_appeal(self) -> None:
        """Review and resolve a grade appeal."""
        if not self.data.appeal_ids:
            resp = _safe_get(self.user, f"{GRADE_APPEALS_URL}?status=pending")
            if resp.status_code == 200:
                results = resp.json().get("results", [])
                if results:
                    self.data.appeal_ids = [a["id"] for a in results]
        if self.data.appeal_ids:
            aid = random.choice(self.data.appeal_ids)
            _post(
                self.user,
                f"{GRADE_APPEALS_URL}{aid}/review/",
                json_body={
                    "resolution": _pick("upheld", "denied"),
                    "review_notes": "Reviewed based on rubric criteria.",
                },
            )

    @task(10)
    def view_cohort_analytics(self) -> None:
        """View cohort analytics."""
        _safe_get(self.user, f"{ANALYTICS_COHORTS_URL}?page=1")

    @task(8)
    def view_instructor_analytics(self) -> None:
        """View instructor-specific analytics."""
        _safe_get(self.user, f"{ANALYTICS_INSTRUCTOR_URL}?page=1")

    @task(6)
    def view_item_analysis(self) -> None:
        """View item-level analysis for assessment questions."""
        _safe_get(self.user, f"{ANALYTICS_ITEMS_URL}?page=1")

    @task(8)
    def view_cohort_performance(self) -> None:
        """View cohort performance comparison."""
        _safe_get(self.user, f"{ANALYTICS_COHORTS_URL}?page=1&page_size=50")

    @task(7)
    def create_announcement(self) -> None:
        """Create a course announcement."""
        resp = _post(
            self.user,
            f"{ANNOUNCEMENTS_URL}",
            json_body={
                "title": f"Week {random.randint(1, 12)} Update",
                "body": (
                    f"Reminder: Assignment due next Friday. "
                    f"Office hours changed to Wednesday.\n\n"
                    f"-- Prof. {random.randint(100, 999)}"
                ),
                "is_published": True,
            },
        )
        if resp.status_code == 201:
            self.data.announcement_ids.append(resp.json().get("id"))

    @task(5)
    def view_announcements(self) -> None:
        """View existing announcements."""
        _safe_get(self.user, f"{ANNOUNCEMENTS_URL}?page=1")

    @task(5)
    def view_score_entries(self) -> None:
        """View score entries for students."""
        _safe_get(self.user, f"{SCORE_ENTRIES_URL}?page=1")

    @task(5)
    def view_grade_records(self) -> None:
        """View grade records across all students."""
        _safe_get(self.user, f"{GRADE_RECORDS_URL}?page=1&page_size=50")

    @task(3)
    def view_dashboard(self) -> None:
        """View the role-aware dashboard."""
        _safe_get(self.user, f"{DASHBOARD_URL}")


class TenantAdminTasks(TaskSet):
    """Simulates a tenant admin: reference data, imports, analytics, AI flags."""

    data: TestData

    def on_start(self) -> None:
        self.data = TestData()
        username = os.environ.get("LOCUST_ADMIN_USER", "admin@test.local")
        password = os.environ.get("LOCUST_ADMIN_PASS", "testpass123")
        if not authenticate(self.user, username, password):
            raise StopUser()

    @task(6)
    def view_dashboard(self) -> None:
        """View the role-aware admin dashboard."""
        _safe_get(self.user, f"{DASHBOARD_URL}")

    # -- Reference data ------------------------------------------------------

    @task(5)
    def view_institutions(self) -> None:
        """View institution reference data."""
        _safe_get(self.user, f"{INSTITUTIONS_URL}?page=1")

    @task(5)
    def view_departments(self) -> None:
        """View department reference data."""
        _safe_get(self.user, f"{DEPARTMENTS_URL}?page=1")

    @task(5)
    def view_programs(self) -> None:
        """View program reference data."""
        _safe_get(self.user, f"{PROGRAMS_URL}?page=1")

    @task(4)
    def view_sessions(self) -> None:
        """View academic sessions."""
        _safe_get(self.user, f"{SESSIONS_URL}?page=1")

    @task(4)
    def view_terms(self) -> None:
        """View academic terms."""
        _safe_get(self.user, f"{TERMS_URL}?page=1")

    @task(5)
    def view_bulk_imports(self) -> None:
        """View bulk import history."""
        _safe_get(self.user, f"{BULK_IMPORT_URL}?page=1")

    @task(4)
    def start_bulk_import(self) -> None:
        """Initiate a bulk data import."""
        _post(
            self.user,
            f"{BULK_IMPORT_URL}",
            json_body={
                "import_type": _pick("students", "courses", "enrollments", "assessments"),
                "dry_run": True,
                "file_name": f"import-batch-{random.randint(1, 100)}.csv",
                "data_rows": [{"name": "Sample Row", "email": "sample@test.local"}],
            },
        )

    # -- Enrollment reports --------------------------------------------------

    @task(6)
    def view_enrollment_reports(self) -> None:
        """View enrollment data."""
        _safe_get(self.user, f"{ENROLLMENTS_URL}?page=1&page_size=100")

    @task(5)
    def view_offerings_overview(self) -> None:
        """View all course offerings."""
        _safe_get(self.user, f"{OFFERINGS_URL}?page=1&page_size=100")

    # -- Analytics tabs ------------------------------------------------------

    @task(7)
    def view_performance_snapshots(self) -> None:
        """View tenant-wide performance snapshots."""
        _safe_get(self.user, f"{ANALYTICS_SNAPSHOTS_URL}?page=1&page_size=50")

    @task(7)
    def view_cohort_analytics(self) -> None:
        """View cohort performance comparison."""
        _safe_get(self.user, f"{ANALYTICS_COHORTS_URL}?page=1&page_size=50")

    @task(6)
    def view_instructor_analytics(self) -> None:
        """View aggregated instructor analytics."""
        _safe_get(self.user, f"{ANALYTICS_INSTRUCTOR_URL}?page=1")

    @task(6)
    def view_item_analysis(self) -> None:
        """View assessment item analysis."""
        _safe_get(self.user, f"{ANALYTICS_ITEMS_URL}?page=1")

    # -- AI feature flags & evaluations --------------------------------------

    @task(8)
    def view_ai_feature_flags(self) -> None:
        """Manage AI feature flags."""
        _safe_get(self.user, f"{AI_FEATURE_FLAGS_URL}?page=1")

    @task(5)
    def toggle_ai_feature_flag(self) -> None:
        """Toggle an AI feature flag on/off."""
        resp = _safe_get(self.user, f"{AI_FEATURE_FLAGS_URL}?page=1")
        if resp.status_code == 200:
            results = resp.json().get("results", [])
            if results:
                flag = random.choice(results)
                new_value = not flag.get("is_enabled", False)
                _patch(
                    self.user,
                    f"{AI_FEATURE_FLAGS_URL}{flag['id']}/",
                    json_body={"is_enabled": new_value},
                )

    @task(7)
    def view_ai_evaluations(self) -> None:
        """View AI evaluation results."""
        _safe_get(self.user, f"{AI_EVALUATIONS_URL}?page=1")

    @task(5)
    def view_ai_models(self) -> None:
        """View AI model inventory."""
        _safe_get(self.user, f"{AI_MODELS_URL}?page=1")

    @task(4)
    def view_ai_prompts(self) -> None:
        """View prompt templates."""
        _safe_get(self.user, f"{AI_PROMPTS_URL}?page=1")

    @task(5)
    def view_grade_records(self) -> None:
        """View all grade records."""
        _safe_get(self.user, f"{GRADE_RECORDS_URL}?page=1&page_size=100")

    @task(4)
    def view_notifications(self) -> None:
        """View system notifications."""
        _safe_get(self.user, f"{NOTIFICATIONS_URL}?page=1")


# ============================================================================
#  User classes
# ============================================================================


class StudentUser(HttpUser):
    """Student: browse courses, take assessments, practice SRS, view grades.

    wait_time = between(1, 3)  -- students browse quickly
    """

    tasks = [StudentTasks]
    wait_time = between(1, 3)


class InstructorUser(HttpUser):
    """Instructor: grade assessments, view analytics, create announcements.

    wait_time = between(3, 10)  -- instructors spend more time reading/grading
    """

    tasks = [InstructorTasks]
    wait_time = between(3, 10)


class TenantAdminUser(HttpUser):
    """Tenant admin: manage reference data, imports, analytics, AI flags.

    wait_time = between(2, 8)  -- admin tasks vary widely
    """

    tasks = [TenantAdminTasks]
    wait_time = between(2, 8)


class MixedLoadUser(HttpUser):
    """Peak-traffic mix: 60% students, 25% instructors, 15% tenant admins.

    Each virtual user picks a role on startup and executes the tasks for that
    role.  Use for realistic concurrent-load modelling.
    """

    data: TestData

    def on_start(self) -> None:
        self.data = TestData()
        tier = random.choices(
            ["student", "instructor", "admin"],
            weights=[60, 25, 15],
            k=1,
        )[0]
        self._role = tier
        if tier == "student":
            username = os.environ.get("LOCUST_STUDENT_USER", "student@test.local")
            password = os.environ.get("LOCUST_STUDENT_PASS", "testpass123")
        elif tier == "instructor":
            username = os.environ.get("LOCUST_INSTRUCTOR_USER", "instructor@test.local")
            password = os.environ.get("LOCUST_INSTRUCTOR_PASS", "testpass123")
        else:
            username = os.environ.get("LOCUST_ADMIN_USER", "admin@test.local")
            password = os.environ.get("LOCUST_ADMIN_PASS", "testpass123")
        if not authenticate(self, username, password):
            raise StopUser()

    # -- Student actions (60% total weight) ----------------------------------

    @task(18)
    def browse_courses(self) -> None:
        resp = _safe_get(self, f"{COURSES_URL}?page=1")
        if resp.status_code == 200:
            results = resp.json().get("results", [])
            if results:
                self.data.course_ids = [c["id"] for c in results]

    @task(12)
    def view_course_detail(self) -> None:
        if not self.data.course_ids:
            return
        _safe_get(self, f"{COURSES_URL}{random.choice(self.data.course_ids)}/")

    @task(10)
    def list_assessments(self) -> None:
        resp = _safe_get(self, f"{ASSESSMENTS_URL}?page=1")
        if resp.status_code == 200:
            results = resp.json().get("results", [])
            if results:
                self.data.assessment_ids = [a["id"] for a in results]

    @task(6)
    def start_assessment(self) -> None:
        if not self.data.assessment_ids:
            return
        aid = random.choice(self.data.assessment_ids)
        resp = _post(self, f"{ATTEMPTS_URL}", json_body={"assessment_id": aid})
        if resp.status_code == 201:
            self.data.attempt_id = resp.json().get("id")

    @task(5)
    def autosave_answers(self) -> None:
        if not self.data.attempt_id:
            return
        _post(
            self,
            f"{ATTEMPTS_URL}{self.data.attempt_id}/autosave/",
            json_body={
                "idempotency_key": _uuid(),
                "answers": [
                    {
                        "question_version_id": random.randint(1, 1000),
                        "answer_data": {"selected": _pick("A", "B", "C", "D")},
                        "status": "saved",
                        "section_order": 1,
                        "question_order": i + 1,
                        "time_spent_seconds": random.randint(5, 120),
                    }
                    for i in range(random.randint(1, 3))
                ],
            },
        )

    @task(6)
    def srs_due_items(self) -> None:
        if not self.data.deck_ids:
            resp = _safe_get(self, f"{SRS_DECKS_URL}?page=1")
            if resp.status_code == 200:
                results = resp.json().get("results", [])
                if results:
                    self.data.deck_ids = [d["id"] for d in results]
        if self.data.deck_ids:
            _safe_get(self, f"{SRS_DECKS_URL}{random.choice(self.data.deck_ids)}/due_items/")

    @task(3)
    def submit_srs_review(self) -> None:
        if not self.data.progress_ids:
            resp = _safe_get(self, f"{SRS_PROGRESS_URL}?page=1")
            if resp.status_code == 200:
                results = resp.json().get("results", [])
                if results:
                    self.data.progress_ids = [p["id"] for p in results]
        if self.data.progress_ids:
            pid = random.choice(self.data.progress_ids)
            quality = random.choices(
                [0, 1, 2, 3, 4, 5],
                weights=[3, 5, 10, 25, 35, 22],
                k=1,
            )[0]
            _post(self, f"{SRS_PROGRESS_URL}{pid}/review/", json_body={"quality": quality})

    # -- Instructor actions (25% total weight) -------------------------------

    @task(8)
    def browse_offerings(self) -> None:
        resp = _safe_get(self, f"{OFFERINGS_URL}?page=1")
        if resp.status_code == 200:
            results = resp.json().get("results", [])
            if results:
                self.data.offering_ids = [o["id"] for o in results]

    @task(7)
    def view_marking_queues(self) -> None:
        resp = _safe_get(self, f"{MARKING_QUEUES_URL}?page=1")
        if resp.status_code == 200:
            results = resp.json().get("results", [])
            if results:
                self.data.marking_queue_ids = [q["id"] for q in results]

    @task(5)
    def grade_submission(self) -> None:
        if not self.data.marking_queue_ids:
            return
        qid = random.choice(self.data.marking_queue_ids)
        _post(
            self,
            f"{MANUAL_MARKINGS_URL}",
            json_body={
                "marking_queue_id": qid,
                "score": round(random.uniform(50, 100), 1),
                "feedback": "Good work. Review the feedback comments.",
            },
        )

    @task(3)
    def view_cohort_analytics(self) -> None:
        _safe_get(self, f"{ANALYTICS_COHORTS_URL}?page=1")

    @task(2)
    def create_announcement(self) -> None:
        _post(
            self,
            f"{ANNOUNCEMENTS_URL}",
            json_body={
                "title": f"Week {random.randint(1, 12)} Update",
                "body": f"Reminder: Assignment due Friday.\n\n-- Prof. {random.randint(100, 999)}",
                "is_published": True,
            },
        )

    # -- Admin actions (15% total weight) ------------------------------------

    @task(5)
    def view_dashboard(self) -> None:
        _safe_get(self, f"{DASHBOARD_URL}")

    @task(4)
    def view_ai_feature_flags(self) -> None:
        _safe_get(self, f"{AI_FEATURE_FLAGS_URL}?page=1")

    @task(3)
    def view_bulk_imports(self) -> None:
        _safe_get(self, f"{BULK_IMPORT_URL}?page=1")

    @task(3)
    def view_enrollment_reports(self) -> None:
        _safe_get(self, f"{ENROLLMENTS_URL}?page=1&page_size=100")

    wait_time = between(1, 5)
