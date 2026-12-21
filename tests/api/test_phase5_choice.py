"""Phase 5 Moodle spec tests: Choice activity."""
import uuid
from datetime import date, timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "Phase5Test123!"
CHOICES_URL = "/api/choices/"
OPTIONS_URL = "/api/choice-options/"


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
    return _user("p5student", "student")


@pytest.fixture
def other_student(db):
    return _user("p5other", "student")


@pytest.fixture
def instructor(db):
    return _user("p5instructor", "instructor")


@pytest.fixture
def setup(db, instructor, student):
    from academic.models import (
        AcademicSession,
        Course,
        CourseOffering,
        Enrollment,
        Institution,
        Term,
    )
    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(name=f"P5 Inst {suffix}", short_name=f"P5{suffix}")
    session = AcademicSession.objects.create(
        institution=inst, name="2026", start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31), is_current=True,
    )
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"P5{suffix}",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 20),
        registration_open=date(2026, 8, 1), registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 10), drop_deadline=date(2026, 9, 20),
        grade_submission_deadline=date(2026, 12, 20),
    )
    course = Course.objects.create(
        institution=inst, code=f"P5C{suffix}", title="Phase 5 Course", credits=3,
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01",
        instructor=instructor, status="open",
    )
    enrollment = Enrollment.objects.create(
        student=student, course_offering=offering, status="active",
    )
    return {
        "institution": inst, "course": course, "offering": offering,
        "enrollment": enrollment,
    }


def _choice(c, offering, **extra):
    payload = {
        "offering": offering.id,
        "title": extra.pop("title", "Poll"),
        **extra,
    }
    r = c.post(CHOICES_URL, payload, format="json")
    assert r.status_code == 201, r.content
    return r.data


def _option(c, choice_id, text, **extra):
    r = c.post(OPTIONS_URL, {"choice": choice_id, "text": text, **extra}, format="json")
    assert r.status_code == 201, r.content
    return r.data


class TestChoiceCRUDAndPlacement:
    def test_create_choice_creates_activity_and_syncs_title_and_visibility(
        self, setup, instructor,
    ):
        from academic.models import Activity
        c = _client(instructor)
        data = _choice(c, setup["offering"], title="Tuesday topic")
        activity = Activity.objects.get(choice_id=data["id"])
        assert activity.course_id == setup["course"].id
        assert activity.activity_type == "choice"
        assert activity.title == "Tuesday topic"
        assert activity.is_visible is True

        r = c.patch(f"{CHOICES_URL}{data['id']}/", {"title": "Topic revised"}, format="json")
        assert r.status_code == 200, r.content
        activity.refresh_from_db()
        assert activity.title == "Topic revised"

        r = c.patch(f"{CHOICES_URL}{data['id']}/", {"is_published": False}, format="json")
        assert r.status_code == 200
        activity.refresh_from_db()
        assert activity.is_visible is False

    def test_choice_can_be_placed_in_a_course_section(self, setup, instructor, student):
        from academic.models import Activity, Course, CourseSection
        c = _client(instructor)
        week1 = CourseSection.objects.create(
            course=setup["course"], title="Week 1", order=1,
        )
        week2 = CourseSection.objects.create(
            course=setup["course"], title="Week 2", order=2,
        )

        data = _choice(c, setup["offering"], title="Placed poll", section=week1.id)
        activity = Activity.objects.get(choice_id=data["id"])
        assert activity.section_id == week1.id
        assert data["section_id"] == week1.id
        assert data["section_title"] == "Week 1"
        assert "section" not in data

        r = c.patch(
            f"{CHOICES_URL}{data['id']}/", {"section": week2.id}, format="json",
        )
        assert r.status_code == 200, r.content
        activity.refresh_from_db()
        assert activity.section_id == week2.id
        assert r.data["section_id"] == week2.id
        assert r.data["section_title"] == "Week 2"

        # A section from another course is refused.
        other_course = Course.objects.create(
            institution=setup["institution"], code=f"P5X{uuid.uuid4().hex[:4]}",
            title="Other",
        )
        other_section = CourseSection.objects.create(
            course=other_course, title="Elsewhere", order=0,
        )
        r = c.patch(
            f"{CHOICES_URL}{data['id']}/", {"section": other_section.id},
            format="json",
        )
        assert r.status_code == 400
        r = c.post(CHOICES_URL, {
            "offering": setup["offering"].id, "title": "Bad section",
            "section": other_section.id,
        }, format="json")
        assert r.status_code == 400

        # Students cannot move a choice to another section.
        r = _client(student).patch(
            f"{CHOICES_URL}{data['id']}/", {"section": week1.id}, format="json",
        )
        assert r.status_code == 403
        activity.refresh_from_db()
        assert activity.section_id == week2.id

    def test_student_cannot_manage_choice_or_options(self, setup, student, instructor):
        c = _client(instructor)
        data = _choice(c, setup["offering"])
        option = _option(c, data["id"], "Option A")

        s = _client(student)
        r = s.post(CHOICES_URL, {"offering": setup["offering"].id, "title": "Nope"}, format="json")
        assert r.status_code == 403
        r = s.patch(f"{CHOICES_URL}{data['id']}/", {"title": "Hacked"}, format="json")
        assert r.status_code == 403
        r = s.delete(f"{CHOICES_URL}{data['id']}/")
        assert r.status_code == 403
        r = s.post(OPTIONS_URL, {"choice": data["id"], "text": "Hidden"}, format="json")
        assert r.status_code == 403
        r = s.patch(f"{OPTIONS_URL}{option['id']}/", {"text": "Hidden"}, format="json")
        assert r.status_code in (403, 404)
        r = s.delete(f"{OPTIONS_URL}{option['id']}/")
        assert r.status_code in (403, 404)
        # Students get no raw option list; options come through the choice.
        r = s.get(f"{OPTIONS_URL}?choice_id={data['id']}")
        assert r.status_code == 200
        assert r.data["results"] == []

    def test_validation_rejects_bad_window_and_empty_option(
        self, setup, instructor,
    ):
        c = _client(instructor)
        now = timezone.now()
        r = c.post(CHOICES_URL, {
            "offering": setup["offering"].id, "title": "Bad window",
            "time_open": (now + timedelta(days=2)).isoformat(),
            "time_close": (now + timedelta(days=1)).isoformat(),
        }, format="json")
        assert r.status_code == 400

        choice = _choice(c, setup["offering"])
        r = c.post(OPTIONS_URL, {"choice": choice["id"], "text": "   "}, format="json")
        assert r.status_code == 400
        r = c.post(OPTIONS_URL, {
            "choice": choice["id"], "text": "Capped", "max_answers": 0,
        }, format="json")
        assert r.status_code == 400

    def test_unpublished_choice_hidden_from_students(self, setup, instructor, student):
        c = _client(instructor)
        draft = _choice(c, setup["offering"], title="Draft poll", is_published=False)
        s = _client(student)
        r = s.get(f"{CHOICES_URL}{draft['id']}/")
        assert r.status_code == 404
        r = s.get(CHOICES_URL, {"offering_id": setup["offering"].id})
        assert r.status_code == 200
        ids = [row["id"] for row in r.data["results"]]
        assert draft["id"] not in ids


class TestChoiceStudentFlow:
    def test_single_choice_submit_and_duplicate_blocked(self, setup, instructor, student):
        c = _client(instructor)
        data = _choice(c, setup["offering"], title="Pick one")
        opt_a = _option(c, data["id"], "Alpha")
        opt_b = _option(c, data["id"], "Beta")

        s = _client(student)
        r = s.get(f"{CHOICES_URL}{data['id']}/")
        assert r.status_code == 200, r.content
        assert r.data["can_submit"] is True
        assert r.data["has_submitted"] is False
        assert [o["text"] for o in r.data["options"]] == ["Alpha", "Beta"]

        r = s.post(f"{CHOICES_URL}{data['id']}/submit/", {"option": opt_a["id"]}, format="json")
        assert r.status_code == 200, r.content
        assert r.data["has_submitted"] is True
        assert r.data["my_answers"] == [opt_a["id"]]
        assert r.data["can_submit"] is False

        # Second submit is rejected when allow_update is off.
        r = s.post(f"{CHOICES_URL}{data['id']}/submit/", {"option": opt_b["id"]}, format="json")
        assert r.status_code == 400
        assert "already answered" in str(r.content).lower()

        # Single-choice choice rejects several options.
        choice2 = _choice(c, setup["offering"], title="Pick one again")
        o1 = _option(c, choice2["id"], "One")
        o2 = _option(c, choice2["id"], "Two")
        r = s.post(f"{CHOICES_URL}{choice2['id']}/submit/", {
            "options": [o1["id"], o2["id"]],
        }, format="json")
        assert r.status_code == 400

    def test_multiple_choice_and_allow_update_replaces_answers(
        self, setup, instructor, student,
    ):
        from academic.models import ChoiceAnswer
        c = _client(instructor)
        data = _choice(
            c, setup["offering"], title="Pick many",
            allow_multiple=True, allow_update=True,
        )
        opt_a = _option(c, data["id"], "A")
        opt_b = _option(c, data["id"], "B")
        opt_c = _option(c, data["id"], "C")

        s = _client(student)
        r = s.post(f"{CHOICES_URL}{data['id']}/submit/", {
            "options": [opt_a["id"], opt_b["id"]],
        }, format="json")
        assert r.status_code == 200, r.content
        assert sorted(r.data["my_answers"]) == sorted([opt_a["id"], opt_b["id"]])

        # Update replaces the old selection with the new one.
        r = s.post(f"{CHOICES_URL}{data['id']}/submit/", {
            "options": [opt_c["id"]],
        }, format="json")
        assert r.status_code == 200, r.content
        assert r.data["my_answers"] == [opt_c["id"]]
        assert ChoiceAnswer.objects.filter(choice_id=data["id"], student=student).count() == 1

    def test_answer_limits_and_inactive_option(self, setup, instructor, student, other_student):
        from academic.models import Enrollment
        Enrollment.objects.create(
            student=other_student, course_offering=setup["offering"], status="active",
        )
        c = _client(instructor)
        data = _choice(
            c, setup["offering"], title="Limited", limit_answers=True,
            allow_multiple=True,
        )
        capped = _option(c, data["id"], "One seat", max_answers=1)
        hidden = _option(c, data["id"], "Retired", is_active=False)
        open_opt = _option(c, data["id"], "Open")

        s = _client(student)
        r = s.post(f"{CHOICES_URL}{data['id']}/submit/", {"option": capped["id"]}, format="json")
        assert r.status_code == 200, r.content

        other = _client(other_student)
        r = other.post(f"{CHOICES_URL}{data['id']}/submit/", {"option": capped["id"]}, format="json")
        assert r.status_code == 400
        assert "full" in str(r.content).lower()
        r = other.post(f"{CHOICES_URL}{data['id']}/submit/", {"option": hidden["id"]}, format="json")
        assert r.status_code == 400
        r = other.post(f"{CHOICES_URL}{data['id']}/submit/", {"option": open_opt["id"]}, format="json")
        assert r.status_code == 200, r.content

    def test_window_and_enrollment_are_enforced(self, setup, instructor, student):
        c = _client(instructor)
        now = timezone.now()
        closed = _choice(
            c, setup["offering"], title="Closed",
            time_open=(now - timedelta(days=2)).isoformat(),
            time_close=(now - timedelta(days=1)).isoformat(),
        )
        opt = _option(c, closed["id"], "A")
        s = _client(student)
        r = s.post(f"{CHOICES_URL}{closed['id']}/submit/", {"option": opt["id"]}, format="json")
        assert r.status_code == 400
        assert "closed" in str(r.content).lower()

        future = _choice(
            c, setup["offering"], title="Future",
            time_open=(now + timedelta(days=1)).isoformat(),
        )
        fopt = _option(c, future["id"], "A")
        r = s.post(f"{CHOICES_URL}{future['id']}/submit/", {"option": fopt["id"]}, format="json")
        assert r.status_code == 400
        assert "not open" in str(r.content).lower()

        # Outsider cannot see or answer a published choice.
        outsider = _client(_user("p5outsider", "student"))
        r = outsider.get(f"{CHOICES_URL}{future['id']}/")
        assert r.status_code == 404


class TestChoiceResultsVisibility:
    def _setup_votes(self, c, offering, student, *, results_visibility, **extra):
        title = extra.pop("title", f"Results {results_visibility}")
        data = _choice(
            c, offering, title=title,
            results_visibility=results_visibility, **extra,
        )
        a = _option(c, data["id"], "A")
        b = _option(c, data["id"], "B")
        s = _client(student)
        r = s.post(f"{CHOICES_URL}{data['id']}/submit/", {"option": a["id"]}, format="json")
        assert r.status_code == 200, r.content
        return data, a, b

    def test_after_submit_and_never(self, setup, instructor, student):
        c = _client(instructor)
        data, a, b = self._setup_votes(
            c, setup["offering"], student, results_visibility="after_submit",
        )
        s = _client(student)
        r = s.get(f"{CHOICES_URL}{data['id']}/")
        assert r.data["results_visible"] is True
        rows = {row["option_id"]: row for row in r.data["results"]}
        assert rows[a["id"]]["votes"] == 1
        assert rows[a["id"]]["percent"] == 100.0
        assert rows[b["id"]]["votes"] == 0
        assert r.data["total_answers"] == 1

        # Staff always sees results.
        r = c.get(f"{CHOICES_URL}{data['id']}/results/")
        assert r.status_code == 200
        assert r.data["total_answers"] == 1

        never, _, _ = self._setup_votes(
            c, setup["offering"], student, results_visibility="never",
        )
        r = s.get(f"{CHOICES_URL}{never['id']}/")
        assert r.data["results_visible"] is False
        assert r.data["results"] is None
        r = s.get(f"{CHOICES_URL}{never['id']}/results/")
        assert r.status_code == 403

    def test_after_close_and_student_before_answer(self, setup, instructor, student):
        c = _client(instructor)
        now = timezone.now()
        data, a, b = self._setup_votes(
            c, setup["offering"], student, results_visibility="after_close",
            time_close=(now + timedelta(days=1)).isoformat(),
        )
        s = _client(student)
        r = s.get(f"{CHOICES_URL}{data['id']}/")
        assert r.data["results_visible"] is False

        # Move the close time into the past: results become visible.
        c.patch(f"{CHOICES_URL}{data['id']}/", {
            "time_close": (now - timedelta(minutes=1)).isoformat(),
        }, format="json")
        r = s.get(f"{CHOICES_URL}{data['id']}/")
        assert r.data["results_visible"] is True

        # A student who has not answered sees nothing with after_submit.
        data2, _, _ = self._setup_votes(
            c, setup["offering"], student, results_visibility="after_submit",
            title="Unanswered view",
        )
        viewer = _user("p5viewer", "student")
        from academic.models import Enrollment
        Enrollment.objects.create(
            student=viewer,
            course_offering=setup["offering"], status="active",
        )
        other = _client(viewer)
        r = other.get(f"{CHOICES_URL}{data2['id']}/")
        assert r.status_code == 200
        assert r.data["results_visible"] is False


class TestChoiceCompletion:
    def test_completion_submit_marks_activity_complete(self, setup, instructor, student):
        from academic.models import Activity, ActivityCompletion
        c = _client(instructor)
        data = _choice(c, setup["offering"], title="Complete me", completion_submit=True)
        opt = _option(c, data["id"], "Yes")
        activity = Activity.objects.get(choice_id=data["id"])
        assert activity.completion_mode == "auto"

        s = _client(student)
        r = s.post(f"{CHOICES_URL}{data['id']}/submit/", {"option": opt["id"]}, format="json")
        assert r.status_code == 200, r.content
        completion = ActivityCompletion.objects.get(activity=activity, user=student)
        assert completion.state == "complete"
        assert completion.source == "choice_submission"
