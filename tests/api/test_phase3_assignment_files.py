"""Focused tests: Assignment submission and feedback file upload/download."""
import uuid
from datetime import date

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "Phase3Files123!"
ASSIGNMENTS_URL = "/api/assignments/"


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
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user)
    return client


def _pdf(name="essay.pdf", body=b"%PDF-1.4 test content"):
    return SimpleUploadedFile(name, body, content_type="application/pdf")


@pytest.fixture(autouse=True)
def media_root(tmp_path, settings):
    settings.MEDIA_ROOT = str(tmp_path)
    return tmp_path


@pytest.fixture
def student(db):
    return _user("fstudent", "student")


@pytest.fixture
def other_student(db):
    return _user("fother", "student")


@pytest.fixture
def instructor(db):
    return _user("finstructor", "instructor")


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
    inst = Institution.objects.create(name=f"F Inst {suffix}", short_name=f"F{suffix}")
    session = AcademicSession.objects.create(
        institution=inst, name="2026", start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31), is_current=True,
    )
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"F{suffix}",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 20),
        registration_open=date(2026, 8, 1), registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 10), drop_deadline=date(2026, 9, 20),
        grade_submission_deadline=date(2026, 12, 20),
    )
    course = Course.objects.create(
        institution=inst, code=f"FC{suffix}", title="File Course", credits=3,
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01",
        instructor=instructor, status="open",
    )
    Enrollment.objects.create(
        student=student, course_offering=offering, status="active",
    )
    return {
        "course": course, "offering": offering,
        "student": student, "instructor": instructor,
    }


def _assignment(client, offering, **extra):
    payload = {"offering": offering.id, "title": extra.pop("title", "Essay"), **extra}
    response = client.post(ASSIGNMENTS_URL, payload, format="json")
    assert response.status_code == 201, response.content
    return response.data


class TestSubmissionFiles:
    def test_submit_with_file_and_download(self, setup):
        from academic.models import AssignmentFile
        instructor = _client(setup["instructor"])
        assignment = _assignment(instructor, setup["offering"])
        student = _client(setup["student"])
        response = student.post(
            f"{ASSIGNMENTS_URL}{assignment['id']}/submit/",
            {"text_content": "See file", "file": _pdf()},
            format="multipart",
        )
        assert response.status_code == 200, response.content
        attachments = response.data["attachments"]
        assert len(attachments) == 1
        assert attachments[0]["filename"] == "essay.pdf"
        assert attachments[0]["kind"] == "submission"

        download = student.get(attachments[0]["download_url"])
        assert download.status_code == 200
        assert b"".join(download.streaming_content) == b"%PDF-1.4 test content"
        assert "essay.pdf" in download["Content-Disposition"]

        staff_download = instructor.get(attachments[0]["download_url"])
        assert staff_download.status_code == 200
        assert AssignmentFile.objects.count() == 1

    def test_draft_upload_endpoint_and_no_drafts_submit_with_file(self, setup):
        instructor = _client(setup["instructor"])
        assignment = _assignment(instructor, setup["offering"])
        student = _client(setup["student"])
        draft = student.post(
            f"{ASSIGNMENTS_URL}{assignment['id']}/save-draft/",
            {"text_content": "First draft"}, format="json",
        )
        assert draft.status_code == 200, draft.content
        submission_id = draft.data["id"]
        upload = student.post(
            f"/api/assignment-submissions/{submission_id}/attachments/",
            {"file": _pdf("draft.pdf")}, format="multipart",
        )
        assert upload.status_code == 201, upload.content
        assert upload.data["filename"] == "draft.pdf"

        # Submitted work is locked until staff reopen it.
        submitted = student.post(
            f"{ASSIGNMENTS_URL}{assignment['id']}/submit/", {}, format="json",
        )
        assert submitted.status_code == 200, submitted.content
        locked = student.post(
            f"/api/assignment-submissions/{submission_id}/attachments/",
            {"file": _pdf("late.pdf")}, format="multipart",
        )
        assert locked.status_code == 400

        # A no-drafts assignment still accepts a file in the submit call.
        strict = _assignment(
            instructor, setup["offering"], title="No drafts",
            submission_drafts_allowed=False,
        )
        response = student.post(
            f"{ASSIGNMENTS_URL}{strict['id']}/submit/",
            {"file": _pdf("strict.pdf")}, format="multipart",
        )
        assert response.status_code == 200, response.content
        assert response.data["attachments"][0]["filename"] == "strict.pdf"

    def test_rejects_bad_type_size_and_empty_file(self, setup):
        # The size limit is admin-configurable now (P3 H10, default
        # 256 MB); pin it to the old hard-coded 10 MB for this check.
        from core_platform.quotas import set_quota_settings

        set_quota_settings(max_upload_file_size_mb=10)
        instructor = _client(setup["instructor"])
        assignment = _assignment(instructor, setup["offering"])
        student = _client(setup["student"])
        bad_type = student.post(
            f"{ASSIGNMENTS_URL}{assignment['id']}/submit/",
            {"file": _pdf("script.exe", b"MZ")}, format="multipart",
        )
        assert bad_type.status_code == 400
        assert "not allowed" in str(bad_type.data["detail"])

        huge = student.post(
            f"{ASSIGNMENTS_URL}{assignment['id']}/submit/",
            {"file": _pdf("huge.pdf", b"x" * (10 * 1024 * 1024 + 1))},
            format="multipart",
        )
        assert huge.status_code == 400
        assert "too large" in str(huge.data["detail"])

        empty = student.post(
            f"{ASSIGNMENTS_URL}{assignment['id']}/submit/",
            {"file": _pdf("empty.pdf", b"")}, format="multipart",
        )
        assert empty.status_code == 400
        assert "empty" in str(empty.data["detail"])

    def test_submission_file_permissions(self, setup, other_student):
        from academic.models import AssignmentFile
        instructor = _client(setup["instructor"])
        assignment = _assignment(instructor, setup["offering"])
        student = _client(setup["student"])
        response = student.post(
            f"{ASSIGNMENTS_URL}{assignment['id']}/submit/",
            {"file": _pdf()}, format="multipart",
        )
        attachment_id = response.data["attachments"][0]["id"]
        submission_id = response.data["id"]

        outsider = _client(other_student)
        assert outsider.get(f"/api/assignment-files/{attachment_id}/download/").status_code == 403
        assert outsider.post(
            f"/api/assignment-submissions/{submission_id}/attachments/",
            {"file": _pdf("other.pdf")}, format="multipart",
        ).status_code in (403, 404)
        assert instructor.post(
            f"/api/assignment-submissions/{submission_id}/attachments/",
            {"file": _pdf("staff.pdf")}, format="multipart",
        ).status_code == 403
        assert AssignmentFile.objects.count() == 1


class TestFeedbackFiles:
    def _graded_assignment(self, setup):
        instructor = _client(setup["instructor"])
        assignment = _assignment(
            instructor, setup["offering"], title="Workflow",
            marking_workflow=True,
        )
        student = _client(setup["student"])
        submitted = student.post(
            f"{ASSIGNMENTS_URL}{assignment['id']}/submit/",
            {"text_content": "Answer"}, format="json",
        )
        assert submitted.status_code == 200, submitted.content
        graded = instructor.post(
            f"{ASSIGNMENTS_URL}{assignment['id']}/grade/",
            {"submission": submitted.data["id"], "raw_grade": 40, "release": False},
            format="json",
        )
        assert graded.status_code == 200, graded.content
        return assignment, graded.data[0]["id"], submitted.data["id"]

    def test_feedback_upload_and_release_visibility(self, setup, other_student):
        assignment, grade_id, submission_id = self._graded_assignment(setup)
        instructor = _client(setup["instructor"])
        student = _client(setup["student"])

        upload = instructor.post(
            f"/api/assignment-grades/{grade_id}/feedback-files/",
            {"file": _pdf("feedback.pdf", b"%PDF feedback")}, format="multipart",
        )
        assert upload.status_code == 201, upload.content
        assert upload.data["kind"] == "feedback"
        download_url = upload.data["download_url"]

        # Not released yet: the student cannot download the feedback file.
        assert student.get(download_url).status_code == 403
        assert instructor.get(download_url).status_code == 200

        released = instructor.post(
            f"/api/assignment-grades/{grade_id}/release/", {}, format="json",
        )
        assert released.status_code == 200, released.content
        response = student.get(download_url)
        assert response.status_code == 200
        assert b"".join(response.streaming_content) == b"%PDF feedback"
        assert "feedback.pdf" in response["Content-Disposition"]
        assert _client(other_student).get(download_url).status_code == 403

        # Grade and submission serializers include the uploaded files.
        grades = student.get(f"/api/assignment-grades/{grade_id}/")
        assert grades.data["feedback_attachments"][0]["filename"] == "feedback.pdf"
        submission = student.get(f"/api/assignment-submissions/{submission_id}/")
        assert submission.status_code == 200
        assert student.post(
            f"/api/assignment-grades/{grade_id}/feedback-files/",
            {"file": _pdf("mine.pdf")}, format="multipart",
        ).status_code == 403

    def test_feedback_upload_permissions_and_limits(self, setup):
        from core_platform.quotas import set_quota_settings

        set_quota_settings(max_upload_file_size_mb=10)
        assignment, grade_id, submission_id = self._graded_assignment(setup)
        student = _client(setup["student"])
        instructor = _client(setup["instructor"])

        assert student.post(
            f"/api/assignment-grades/{grade_id}/feedback-files/",
            {"file": _pdf()}, format="multipart",
        ).status_code in (403, 404)
        bad = instructor.post(
            f"/api/assignment-grades/{grade_id}/feedback-files/",
            {"file": _pdf("bad.exe", b"MZ")}, format="multipart",
        )
        assert bad.status_code == 400
        huge = instructor.post(
            f"/api/assignment-grades/{grade_id}/feedback-files/",
            {"file": _pdf("huge.pdf", b"x" * (10 * 1024 * 1024 + 1))},
            format="multipart",
        )
        assert huge.status_code == 400
        missing = instructor.post(
            f"/api/assignment-grades/{grade_id}/feedback-files/",
            {}, format="multipart",
        )
        assert missing.status_code == 400
