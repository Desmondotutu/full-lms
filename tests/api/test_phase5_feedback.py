"""Phase 5 Moodle spec tests: Feedback activity."""
import uuid
from datetime import date, timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "Phase5Test123!"
FEEDBACKS_URL = "/api/feedbacks/"
QUESTIONS_URL = "/api/feedback-questions/"
OPTIONS_URL = "/api/feedback-options/"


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
    return _user("fbstudent", "student")


@pytest.fixture
def other_student(db):
    return _user("fbother", "student")


@pytest.fixture
def instructor(db):
    return _user("fbinstructor", "instructor")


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
    inst = Institution.objects.create(name=f"FB Inst {suffix}", short_name=f"FB{suffix}")
    session = AcademicSession.objects.create(
        institution=inst, name="2026", start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31), is_current=True,
    )
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"FB{suffix}",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 20),
        registration_open=date(2026, 8, 1), registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 10), drop_deadline=date(2026, 9, 20),
        grade_submission_deadline=date(2026, 12, 20),
    )
    course = Course.objects.create(
        institution=inst, code=f"FBC{suffix}", title="Feedback Course", credits=3,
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


def _feedback(c, offering, **extra):
    payload = {
        "offering": offering.id,
        "title": extra.pop("title", "Survey"),
        **extra,
    }
    r = c.post(FEEDBACKS_URL, payload, format="json")
    assert r.status_code == 201, r.content
    return r.data


def _question(c, feedback_id, text, question_type="text", required=False, **extra):
    r = c.post(QUESTIONS_URL, {
        "feedback": feedback_id,
        "text": text,
        "question_type": question_type,
        "required": required,
        **extra,
    }, format="json")
    assert r.status_code == 201, r.content
    return r.data


def _option(c, question_id, text, **extra):
    r = c.post(OPTIONS_URL, {"question": question_id, "text": text, **extra}, format="json")
    assert r.status_code == 201, r.content
    return r.data


class TestFeedbackCRUDAndPlacement:
    def test_create_feedback_creates_activity_and_syncs_title_and_visibility(
        self, setup, instructor,
    ):
        from academic.models import Activity
        c = _client(instructor)
        data = _feedback(c, setup["offering"], title="Midterm survey")
        activity = Activity.objects.get(feedback_id=data["id"])
        assert activity.course_id == setup["course"].id
        assert activity.activity_type == "feedback"
        assert activity.title == "Midterm survey"
        assert activity.is_visible is True

        r = c.patch(f"{FEEDBACKS_URL}{data['id']}/", {"title": "Midterm survey v2"}, format="json")
        assert r.status_code == 200, r.content
        activity.refresh_from_db()
        assert activity.title == "Midterm survey v2"

        r = c.patch(f"{FEEDBACKS_URL}{data['id']}/", {"is_published": False}, format="json")
        assert r.status_code == 200
        activity.refresh_from_db()
        assert activity.is_visible is False

    def test_feedback_can_be_placed_in_a_course_section(self, setup, instructor, student):
        from academic.models import Activity, Course, CourseSection
        c = _client(instructor)
        week1 = CourseSection.objects.create(
            course=setup["course"], title="Week 1", order=1,
        )
        week2 = CourseSection.objects.create(
            course=setup["course"], title="Week 2", order=2,
        )

        data = _feedback(c, setup["offering"], title="Placed survey", section=week1.id)
        activity = Activity.objects.get(feedback_id=data["id"])
        assert activity.section_id == week1.id
        assert data["section_id"] == week1.id
        assert data["section_title"] == "Week 1"
        assert "section" not in data

        r = c.patch(
            f"{FEEDBACKS_URL}{data['id']}/", {"section": week2.id}, format="json",
        )
        assert r.status_code == 200, r.content
        activity.refresh_from_db()
        assert activity.section_id == week2.id
        assert r.data["section_id"] == week2.id
        assert r.data["section_title"] == "Week 2"

        other_course = Course.objects.create(
            institution=setup["institution"], code=f"FBX{uuid.uuid4().hex[:4]}",
            title="Other",
        )
        other_section = CourseSection.objects.create(
            course=other_course, title="Elsewhere", order=0,
        )
        r = c.patch(
            f"{FEEDBACKS_URL}{data['id']}/", {"section": other_section.id},
            format="json",
        )
        assert r.status_code == 400
        r = c.post(FEEDBACKS_URL, {
            "offering": setup["offering"].id, "title": "Bad section",
            "section": other_section.id,
        }, format="json")
        assert r.status_code == 400

        r = _client(student).patch(
            f"{FEEDBACKS_URL}{data['id']}/", {"section": week1.id}, format="json",
        )
        assert r.status_code == 403
        activity.refresh_from_db()
        assert activity.section_id == week2.id

    def test_student_cannot_manage_feedback_questions_or_options(
        self, setup, student, instructor,
    ):
        c = _client(instructor)
        data = _feedback(c, setup["offering"])
        question = _question(c, data["id"], "Pick one", "multichoice")
        option = _option(c, question["id"], "Option A")

        s = _client(student)
        r = s.post(FEEDBACKS_URL, {"offering": setup["offering"].id, "title": "Nope"}, format="json")
        assert r.status_code == 403
        r = s.patch(f"{FEEDBACKS_URL}{data['id']}/", {"title": "Hacked"}, format="json")
        assert r.status_code == 403
        r = s.delete(f"{FEEDBACKS_URL}{data['id']}/")
        assert r.status_code == 403
        r = s.post(QUESTIONS_URL, {
            "feedback": data["id"], "text": "Hidden", "question_type": "text",
        }, format="json")
        assert r.status_code == 403
        r = s.post(OPTIONS_URL, {
            "question": question["id"], "text": "Hidden",
        }, format="json")
        assert r.status_code == 403
        r = s.patch(f"{OPTIONS_URL}{option['id']}/", {"text": "Hidden"}, format="json")
        assert r.status_code in (403, 404)
        r = s.delete(f"{OPTIONS_URL}{option['id']}/")
        assert r.status_code in (403, 404)
        r = s.get(f"{QUESTIONS_URL}?feedback_id={data['id']}")
        assert r.status_code == 200
        assert r.data["results"] == []
        r = s.get(f"{OPTIONS_URL}?question_id={question['id']}")
        assert r.status_code == 200
        assert r.data["results"] == []

    def test_validation_rejects_bad_window_empty_question_and_option(
        self, setup, instructor,
    ):
        c = _client(instructor)
        now = timezone.now()
        r = c.post(FEEDBACKS_URL, {
            "offering": setup["offering"].id, "title": "Bad window",
            "time_open": (now + timedelta(days=2)).isoformat(),
            "time_close": (now + timedelta(days=1)).isoformat(),
        }, format="json")
        assert r.status_code == 400

        feedback = _feedback(c, setup["offering"])
        r = c.post(QUESTIONS_URL, {
            "feedback": feedback["id"], "text": "   ", "question_type": "text",
        }, format="json")
        assert r.status_code == 400
        question = _question(c, feedback["id"], "Choice", "dropdown")
        r = c.post(OPTIONS_URL, {"question": question["id"], "text": "   "}, format="json")
        assert r.status_code == 400

    def test_unpublished_feedback_hidden_from_students(self, setup, instructor, student):
        c = _client(instructor)
        draft = _feedback(c, setup["offering"], title="Draft survey", is_published=False)
        s = _client(student)
        r = s.get(f"{FEEDBACKS_URL}{draft['id']}/")
        assert r.status_code == 404
        r = s.get(FEEDBACKS_URL, {"offering_id": setup["offering"].id})
        assert r.status_code == 200
        ids = [row["id"] for row in r.data["results"]]
        assert draft["id"] not in ids


class TestFeedbackStudentFlow:
    def _full_feedback(self, c, offering, **extra):
        data = _feedback(c, offering, title=extra.pop("title", "Full survey"), **extra)
        q_text = _question(c, data["id"], "Your name?", "text", required=True)
        q_long = _question(c, data["id"], "Comments", "textarea", required=False)
        q_num = _question(c, data["id"], "Rating", "numeric", required=False)
        q_single = _question(c, data["id"], "Best part", "multichoice", required=False)
        q_multi = _question(c, data["id"], "Topics", "checkbox", required=False)
        q_drop = _question(c, data["id"], "Format", "dropdown", required=False)
        q_yes = _question(c, data["id"], "Recommend?", "yesno", required=False)
        opts = {}
        for key, q in (
            ("single", q_single), ("multi", q_multi), ("drop", q_drop),
        ):
            opts[key] = [
                _option(c, q["id"], f"{key} A"),
                _option(c, q["id"], f"{key} B"),
            ]
        return {
            "feedback": data,
            "questions": {
                "text": q_text, "long": q_long, "num": q_num,
                "single": q_single, "multi": q_multi,
                "drop": q_drop, "yes": q_yes,
            },
            "options": opts,
        }

    def test_all_question_types_submit_and_payload(self, setup, instructor, student):
        from academic.models import FeedbackAnswer, FeedbackResponse
        c = _client(instructor)
        setup_data = self._full_feedback(c, setup["offering"])
        fb = setup_data["feedback"]
        q = setup_data["questions"]
        o = setup_data["options"]

        s = _client(student)
        r = s.get(f"{FEEDBACKS_URL}{fb['id']}/")
        assert r.status_code == 200, r.content
        assert r.data["can_submit"] is True
        assert r.data["has_submitted"] is False
        assert len(r.data["questions"]) == 7
        assert r.data["results"] is None
        assert r.data["total_responses"] is None
        assert [opt["text"] for opt in r.data["questions"][3]["options"]] == [
            "single A", "single B",
        ]

        # Required question missing is rejected.
        r = s.post(f"{FEEDBACKS_URL}{fb['id']}/submit/", {"answers": []}, format="json")
        assert r.status_code == 400
        assert "required" in str(r.content).lower()

        answers = [
            {"question": q["text"]["id"], "text": "Ada"},
            {"question": q["long"]["id"], "text": "Good pace."},
            {"question": q["num"]["id"], "number": "4.5"},
            {"question": q["single"]["id"], "option": o["single"][0]["id"]},
            {"question": q["multi"]["id"], "options": [
                o["multi"][0]["id"], o["multi"][1]["id"],
            ]},
            {"question": q["drop"]["id"], "option": o["drop"][1]["id"]},
            {"question": q["yes"]["id"], "text": "yes"},
        ]
        r = s.post(f"{FEEDBACKS_URL}{fb['id']}/submit/", {"answers": answers}, format="json")
        assert r.status_code == 200, r.content
        assert r.data["has_submitted"] is True
        assert r.data["submitted_count"] == 1
        assert r.data["can_submit"] is False

        response = FeedbackResponse.objects.get(feedback_id=fb["id"], student=student)
        assert FeedbackAnswer.objects.filter(response=response).count() == 7
        num_answer = FeedbackAnswer.objects.get(
            response=response, question_id=q["num"]["id"],
        )
        assert num_answer.number_value == 4.5
        multi_answer = FeedbackAnswer.objects.get(
            response=response, question_id=q["multi"]["id"],
        )
        assert multi_answer.selected_options.count() == 2

    def test_duplicate_submit_blocked_and_multiple_submissions_allowed(
        self, setup, instructor, student,
    ):
        c = _client(instructor)
        single = self._full_feedback(c, setup["offering"], title="Once only")
        fb = single["feedback"]
        q = single["questions"]
        s = _client(student)
        body = {"answers": [{"question": q["text"]["id"], "text": "First"}]}
        r = s.post(f"{FEEDBACKS_URL}{fb['id']}/submit/", body, format="json")
        assert r.status_code == 200, r.content
        r = s.post(f"{FEEDBACKS_URL}{fb['id']}/submit/", body, format="json")
        assert r.status_code == 400
        assert "already submitted" in str(r.content).lower()

        again = self._full_feedback(
            c, setup["offering"], title="Many times", multiple_submissions=True,
        )
        fb2 = again["feedback"]
        q2 = again["questions"]
        body2 = {"answers": [{"question": q2["text"]["id"], "text": "One"}]}
        for expected in (1, 2):
            r = s.post(f"{FEEDBACKS_URL}{fb2['id']}/submit/", body2, format="json")
            assert r.status_code == 200, r.content
            assert r.data["submitted_count"] == expected
            assert r.data["can_submit"] is True

    def test_answer_validation_rejects_bad_option_and_bad_number(
        self, setup, instructor, student,
    ):
        c = _client(instructor)
        setup_data = self._full_feedback(c, setup["offering"])
        fb = setup_data["feedback"]
        q = setup_data["questions"]
        o = setup_data["options"]
        s = _client(student)

        # Required text present, but bad numeric.
        r = s.post(f"{FEEDBACKS_URL}{fb['id']}/submit/", {"answers": [
            {"question": q["text"]["id"], "text": "Ada"},
            {"question": q["num"]["id"], "number": "abc"},
        ]}, format="json")
        assert r.status_code == 400

        # Option from another question.
        r = s.post(f"{FEEDBACKS_URL}{fb['id']}/submit/", {"answers": [
            {"question": q["text"]["id"], "text": "Ada"},
            {"question": q["single"]["id"], "option": o["drop"][0]["id"]},
        ]}, format="json")
        assert r.status_code == 400

        # Single choice with two options.
        r = s.post(f"{FEEDBACKS_URL}{fb['id']}/submit/", {"answers": [
            {"question": q["text"]["id"], "text": "Ada"},
            {"question": q["single"]["id"], "options": [
                o["single"][0]["id"], o["single"][1]["id"],
            ]},
        ]}, format="json")
        assert r.status_code == 400

        # Bad yes/no value.
        r = s.post(f"{FEEDBACKS_URL}{fb['id']}/submit/", {"answers": [
            {"question": q["text"]["id"], "text": "Ada"},
            {"question": q["yes"]["id"], "text": "maybe"},
        ]}, format="json")
        assert r.status_code == 400

        # Unknown question id.
        r = s.post(f"{FEEDBACKS_URL}{fb['id']}/submit/", {"answers": [
            {"question": 999999, "text": "x"},
        ]}, format="json")
        assert r.status_code == 400

    def test_window_enrollment_and_outsider(self, setup, instructor, student):
        c = _client(instructor)
        now = timezone.now()
        closed = _feedback(
            c, setup["offering"], title="Closed",
            time_open=(now - timedelta(days=2)).isoformat(),
            time_close=(now - timedelta(days=1)).isoformat(),
        )
        cq = _question(c, closed["id"], "Name", "text", required=True)
        s = _client(student)
        r = s.post(f"{FEEDBACKS_URL}{closed['id']}/submit/", {"answers": [
            {"question": cq["id"], "text": "x"},
        ]}, format="json")
        assert r.status_code == 400
        assert "closed" in str(r.content).lower()

        future = _feedback(
            c, setup["offering"], title="Future",
            time_open=(now + timedelta(days=1)).isoformat(),
        )
        _question(c, future["id"], "Name", "text", required=True)
        r = s.post(f"{FEEDBACKS_URL}{future['id']}/submit/", {"answers": []}, format="json")
        assert r.status_code == 400
        assert "not open" in str(r.content).lower()

        # An outsider cannot see the feedback.
        outsider = _client(_user("fboutsider", "student"))
        r = outsider.get(f"{FEEDBACKS_URL}{future['id']}/")
        assert r.status_code == 404

        # A student who is not enrolled cannot submit a published feedback.
        open_fb = _feedback(c, setup["offering"], title="Open survey")
        oq = _question(c, open_fb["id"], "Name", "text", required=True)
        unenrolled = _user("fbunenrolled", "student")
        r = _client(unenrolled).post(f"{FEEDBACKS_URL}{open_fb['id']}/submit/", {
            "answers": [{"question": oq["id"], "text": "x"}],
        }, format="json")
        assert r.status_code in (403, 404)


class TestFeedbackResultsAndCompletion:
    def test_staff_results_aggregate_and_anonymous_hides_names(
        self, setup, instructor, student, other_student,
    ):
        from academic.models import Enrollment
        Enrollment.objects.create(
            student=other_student, course_offering=setup["offering"], status="active",
        )
        c = _client(instructor)
        fb = _feedback(c, setup["offering"], title="Results survey")
        q_text = _question(c, fb["id"], "Comment", "text", required=False)
        q_num = _question(c, fb["id"], "Score", "numeric", required=False)
        q_pick = _question(c, fb["id"], "Pick", "multichoice", required=False)
        q_yes = _question(c, fb["id"], "Like?", "yesno", required=False)
        opt_a = _option(c, q_pick["id"], "A")
        opt_b = _option(c, q_pick["id"], "B")

        for user, comment, score, pick, yes in (
            (student, "Great", "4", opt_a["id"], "yes"),
            (other_student, "Fine", "2", opt_b["id"], "no"),
        ):
            r = _client(user).post(f"{FEEDBACKS_URL}{fb['id']}/submit/", {"answers": [
                {"question": q_text["id"], "text": comment},
                {"question": q_num["id"], "number": score},
                {"question": q_pick["id"], "option": pick},
                {"question": q_yes["id"], "text": yes},
            ]}, format="json")
            assert r.status_code == 200, r.content

        # Students cannot see results.
        s = _client(student)
        r = s.get(f"{FEEDBACKS_URL}{fb['id']}/")
        assert r.data["results"] is None
        assert r.data["total_responses"] is None
        r = s.get(f"{FEEDBACKS_URL}{fb['id']}/results/")
        assert r.status_code == 403

        r = c.get(f"{FEEDBACKS_URL}{fb['id']}/results/")
        assert r.status_code == 200, r.content
        assert r.data["total_responses"] == 2
        assert r.data["anonymous"] is False
        rows = {row["id"]: row for row in r.data["questions"]}
        assert rows[q_num["id"]]["average"] == 3.0
        assert rows[q_num["id"]]["min"] == 2.0
        assert rows[q_num["id"]]["max"] == 4.0
        pick_rows = {row["option_id"]: row for row in rows[q_pick["id"]]["options"]}
        assert pick_rows[opt_a["id"]]["count"] == 1
        assert pick_rows[opt_a["id"]]["percent"] == 50.0
        yes_rows = {row["option_id"]: row for row in rows[q_yes["id"]]["options"]}
        assert yes_rows["yes"]["count"] == 1
        assert yes_rows["no"]["count"] == 1
        comments = {row["value"]: row["student_name"] for row in rows[q_text["id"]]["answers"]}
        assert comments["Great"] == (student.get_full_name().strip() or student.email)
        assert comments["Fine"] == (
            other_student.get_full_name().strip() or other_student.email
        )

        # Anonymous feedback hides student names in text answers.
        anon = _feedback(c, setup["offering"], title="Anonymous survey", anonymous=True)
        aq = _question(c, anon["id"], "Comment", "text", required=False)
        r = s.post(f"{FEEDBACKS_URL}{anon['id']}/submit/", {"answers": [
            {"question": aq["id"], "text": "Private note"},
        ]}, format="json")
        assert r.status_code == 200, r.content
        r = c.get(f"{FEEDBACKS_URL}{anon['id']}/results/")
        assert r.status_code == 200
        assert r.data["anonymous"] is True
        rows = r.data["questions"]
        assert rows[0]["answers"][0]["value"] == "Private note"
        assert rows[0]["answers"][0]["student_name"] is None

    def test_completion_submit_marks_activity_complete(self, setup, instructor, student):
        from academic.models import Activity, ActivityCompletion
        c = _client(instructor)
        fb = _feedback(
            c, setup["offering"], title="Complete me", completion_submit=True,
        )
        q = _question(c, fb["id"], "Name", "text", required=True)
        activity = Activity.objects.get(feedback_id=fb["id"])
        assert activity.completion_mode == "auto"

        s = _client(student)
        r = s.post(f"{FEEDBACKS_URL}{fb['id']}/submit/", {"answers": [
            {"question": q["id"], "text": "Ada"},
        ]}, format="json")
        assert r.status_code == 200, r.content
        completion = ActivityCompletion.objects.get(activity=activity, user=student)
        assert completion.state == "complete"
        assert completion.source == "feedback_submission"
