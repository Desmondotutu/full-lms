"""P0a backend: rubric->assignment link, rubric-driven grades,
assignment submission receipts and receipt list scoping."""
import uuid
from datetime import date

import pytest
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "testpass123"


def _user(prefix, role):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=prefix.title(),
        last_name="Tester",
        role=role,
        is_active=True,
    )


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


@pytest.fixture
def instructor(db):
    return _user("p0ainstructor", "instructor")


@pytest.fixture
def student(db):
    return _user("p0astudent", "student")


@pytest.fixture
def other_student(db):
    return _user("p0aother", "student")


@pytest.fixture
def setup(db, instructor, student, other_student):
    from academic.models import (
        AcademicSession,
        Course,
        CourseOffering,
        Enrollment,
        Institution,
        Term,
    )

    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(name=f"P0a Inst {suffix}", short_name=f"P0{suffix}")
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
        institution=inst, code=f"P0C{suffix}", title="P0a Course", credits=3,
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01",
        instructor=instructor, status="open",
    )
    for s in (student, other_student):
        Enrollment.objects.create(
            student=s, course_offering=offering, status="active",
        )
    return {"offering": offering, "course": course}


def _assignment(instructor, offering, **extra):
    r = _client(instructor).post(
        "/api/assignments/",
        {"offering": offering.id, "title": "Essay 1", **extra},
        format="json",
    )
    assert r.status_code == 201, r.content
    return r.data


def _rubric_with_criteria(instructor, assignment_id):
    r = _client(instructor).post(
        "/api/rubrics/",
        {
            "title": "Essay rubric",
            "assignment": assignment_id,
            "total_max_score": "20.00",
            "criteria": [
                {
                    "name": "Thesis", "max_score": "10.00", "sort_order": 0,
                    "levels": [
                        {"label": "Excellent", "points": 10},
                        {"label": "Good", "points": 7},
                    ],
                },
                {
                    "name": "Evidence", "max_score": "10.00", "sort_order": 1,
                    "levels": [{"label": "Excellent", "points": 10}],
                },
            ],
        },
        format="json",
    )
    assert r.status_code == 201, r.content
    return r.data


def _submit(student, assignment_id):
    r = _client(student).post(
        f"/api/assignments/{assignment_id}/submit/",
        {"text_content": "My essay."},
        format="json",
    )
    assert r.status_code == 200, r.content
    return r.data


class TestRubricAssignmentLink:
    def test_rubric_create_with_assignment_and_criteria(
        self, setup, instructor,
    ):
        assignment = _assignment(instructor, setup["offering"])
        rubric = _rubric_with_criteria(instructor, assignment["id"])
        assert rubric["assignment"] == assignment["id"]
        assert [c["name"] for c in rubric["criteria"]] == ["Thesis", "Evidence"]
        assert rubric["criteria"][0]["levels"][0]["label"] == "Excellent"
        assert rubric["criteria"][0]["rubric"] == rubric["id"]

        # Assignment serializer exposes the attached rubric.
        r = _client(instructor).get(f"/api/assignments/{assignment['id']}/")
        assert r.status_code == 200, r.content
        assert r.data["rubric"] == {"id": rubric["id"], "title": "Essay rubric"}
        assert r.data["rubrics"] == [{"id": rubric["id"], "title": "Essay rubric"}]
        # Pre-existing fields are still present.
        for field in (
            "offering", "title", "intro", "due_at", "cutoff_at",
            "max_grade", "pass_grade", "max_attempts", "blind_marking",
            "is_published", "group_submission", "group_set",
        ):
            assert field in r.data

        # Rubric list can be filtered by assignment.
        r = _client(instructor).get(
            f"/api/rubrics/?assignment_id={assignment['id']}",
        )
        assert r.status_code == 200, r.content
        results = r.data["results"] if isinstance(r.data, dict) else r.data
        assert [x["id"] for x in results] == [rubric["id"]]
        assert results[0]["assignment"] == assignment["id"]

    def test_rubric_update_with_criteria(self, setup, instructor):
        assignment = _assignment(instructor, setup["offering"])
        rubric = _rubric_with_criteria(instructor, assignment["id"])
        thesis = rubric["criteria"][0]
        r = _client(instructor).patch(
            f"/api/rubrics/{rubric['id']}/",
            {
                "criteria": [
                    {**thesis, "name": "Thesis statement"},
                    {"name": "Style", "max_score": "5.00", "sort_order": 2,
                     "levels": []},
                ],
            },
            format="json",
        )
        assert r.status_code == 200, r.content
        names = [c["name"] for c in r.data["criteria"]]
        assert names == ["Thesis statement", "Style"]


class TestRubricDrivenGrade:
    def test_grade_with_rubric_scores_sums_into_raw_grade(
        self, setup, instructor, student,
    ):
        assignment = _assignment(instructor, setup["offering"], max_grade="20.00", pass_grade="10.00")
        rubric = _rubric_with_criteria(instructor, assignment["id"])
        submission = _submit(student, assignment["id"])
        scores = [
            {"criterion_id": rubric["criteria"][0]["id"],
             "level_label": "Good", "points": 7},
            {"criterion_id": rubric["criteria"][1]["id"],
             "level_label": "Excellent", "points": 10},
        ]
        r = _client(instructor).post(
            f"/api/assignments/{assignment['id']}/grade/",
            {"submission": submission["id"], "rubric_scores": scores},
            format="json",
        )
        assert r.status_code == 200, r.content
        grade = r.data[0]
        assert float(grade["raw_grade"]) == 17.0
        assert float(grade["final_grade"]) == 17.0
        assert grade["rubric_scores"] == scores

    def test_grade_with_both_raw_and_rubric_scores_stores_both(
        self, setup, instructor, student,
    ):
        assignment = _assignment(instructor, setup["offering"], max_grade="20.00", pass_grade="10.00")
        rubric = _rubric_with_criteria(instructor, assignment["id"])
        submission = _submit(student, assignment["id"])
        scores = [
            {"criterion_id": rubric["criteria"][0]["id"],
             "level_label": "Good", "points": 7},
        ]
        r = _client(instructor).post(
            f"/api/assignments/{assignment['id']}/grade/",
            {"submission": submission["id"], "raw_grade": "15.00",
             "rubric_scores": scores},
            format="json",
        )
        assert r.status_code == 200, r.content
        assert float(r.data[0]["raw_grade"]) == 15.0
        assert r.data[0]["rubric_scores"] == scores

    def test_grade_rejects_negative_rubric_points(
        self, setup, instructor, student,
    ):
        assignment = _assignment(instructor, setup["offering"])
        submission = _submit(student, assignment["id"])
        r = _client(instructor).post(
            f"/api/assignments/{assignment['id']}/grade/",
            {"submission": submission["id"],
             "rubric_scores": [{"criterion_id": 1, "level_label": "x",
                                "points": -1}]},
            format="json",
        )
        assert r.status_code == 400, r.content


class TestAssignmentReceipts:
    def test_submit_issues_receipt_and_lists_are_scoped(
        self, setup, instructor, student, other_student,
    ):
        assignment = _assignment(instructor, setup["offering"])
        submission = _submit(student, assignment["id"])

        receipt = submission["receipt"]
        assert receipt is not None
        assert receipt["id"]
        assert receipt["receipt_id"]
        assert receipt["submitted_at"]

        # Student lists own receipts (assignment kind, titled).
        r = _client(student).get("/api/receipts/")
        assert r.status_code == 200, r.content
        results = r.data["results"] if isinstance(r.data, dict) else r.data
        mine = [x for x in results if x["id"] == receipt["id"]]
        assert len(mine) == 1
        row = mine[0]
        assert row["kind"] == "assignment"
        assert row["receipt_id"] == receipt["receipt_id"]
        assert row["assignment"] == assignment["id"]
        assert row["assignment_title"] == "Essay 1"
        assert row["assessment"] is None
        assert row["student"] == student.id
        assert row["student_name"]

        # Staff see all, filterable by student + assignment.
        r = _client(instructor).get(
            f"/api/receipts/?student={student.id}&assignment={assignment['id']}",
        )
        assert r.status_code == 200, r.content
        results = r.data["results"] if isinstance(r.data, dict) else r.data
        assert [x["id"] for x in results] == [receipt["id"]]

        r = _client(instructor).get(
            f"/api/receipts/?student={other_student.id}",
        )
        results = r.data["results"] if isinstance(r.data, dict) else r.data
        assert receipt["id"] not in [x["id"] for x in results]

        # Owner can download the receipt PDF.
        r = _client(student).get(f"/api/receipts/{receipt['id']}/pdf/")
        assert r.status_code == 200, r.content
        assert r["Content-Type"] == "application/pdf"
        assert r.content[:4] == b"%PDF"

    def test_student_cannot_see_another_students_receipts(
        self, setup, instructor, student, other_student,
    ):
        assignment = _assignment(instructor, setup["offering"])
        submission = _submit(student, assignment["id"])
        receipt_id = submission["receipt"]["id"]

        r = _client(other_student).get("/api/receipts/")
        assert r.status_code == 200, r.content
        results = r.data["results"] if isinstance(r.data, dict) else r.data
        assert receipt_id not in [x["id"] for x in results]

        # Even with a student filter naming the owner.
        r = _client(other_student).get(f"/api/receipts/?student={student.id}")
        results = r.data["results"] if isinstance(r.data, dict) else r.data
        assert receipt_id not in [x["id"] for x in results]

        r = _client(other_student).get(f"/api/receipts/{receipt_id}/")
        assert r.status_code == 404, r.content

        r = _client(other_student).get(f"/api/receipts/{receipt_id}/pdf/")
        assert r.status_code == 403, r.content
