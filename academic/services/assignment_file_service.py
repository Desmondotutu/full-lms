"""Assignment file upload rules, permissions and download access."""
from __future__ import annotations

import os

from academic.models import AssignmentFile
from academic.services.assignment_service import is_assignment_staff
from academic.services.course_access import accessible_course_ids

ALLOWED_FILE_EXTENSIONS = frozenset({
    "pdf", "doc", "docx", "txt", "rtf", "odt",
    "xls", "xlsx", "csv", "ppt", "pptx",
    "jpg", "jpeg", "png", "gif", "zip",
})
MAX_FILE_SIZE_MB = 10
MAX_FILE_SIZE = MAX_FILE_SIZE_MB * 1024 * 1024


def _validate_upload(upload):
    if upload is None:
        raise ValueError("A file is required.")
    name = os.path.basename(getattr(upload, "name", "") or "")
    if not name:
        raise ValueError("A file name is required.")
    if len(name) > 255:
        raise ValueError("The file name is too long.")
    ext = os.path.splitext(name)[1].lower().lstrip(".")
    if ext not in ALLOWED_FILE_EXTENSIONS:
        raise ValueError(f"File type '.{ext}' is not allowed.")
    size = getattr(upload, "size", 0) or 0
    if size <= 0:
        raise ValueError("The file is empty.")
    if size > MAX_FILE_SIZE:
        raise ValueError(
            f"File is too large. Maximum size is {MAX_FILE_SIZE_MB} MB."
        )
    return name, size


def _is_submission_participant(submission, user):
    if submission.student_id == user.id:
        return True
    return submission.members.filter(student=user).exists()


def _create_file(*, kind, upload, user, name, size, submission=None, grade=None):
    return AssignmentFile.objects.create(
        kind=kind,
        submission=submission,
        grade=grade,
        file=upload,
        original_name=name,
        content_type=getattr(upload, "content_type", "") or "",
        size=size,
        uploaded_by=user,
    )


def upload_submission_file(submission, user, upload):
    if not _is_submission_participant(submission, user):
        raise PermissionError("Only the submitting student can upload files.")
    if submission.status == "submitted":
        raise ValueError("Submission is already submitted. Reopen it to add files.")
    name, size = _validate_upload(upload)
    return _create_file(
        kind="submission", upload=upload, user=user, name=name, size=size,
        submission=submission,
    )


def upload_feedback_file(grade, user, upload):
    if not is_assignment_staff(user, grade.assignment):
        raise PermissionError("Only course staff can upload feedback files.")
    name, size = _validate_upload(upload)
    return _create_file(
        kind="feedback", upload=upload, user=user, name=name, size=size,
        grade=grade,
    )


def _has_course_access(user, course_id):
    ids = accessible_course_ids(user)
    return ids is None or course_id in ids


def can_download_file(attachment, user):
    if not getattr(user, "is_authenticated", False):
        return False
    if attachment.kind == "submission":
        submission = attachment.submission
        assignment = submission.assignment
        if is_assignment_staff(user, assignment):
            return _has_course_access(user, assignment.offering.course_id)
        return _is_submission_participant(submission, user)
    grade = attachment.grade
    assignment = grade.assignment
    if is_assignment_staff(user, assignment):
        return _has_course_access(user, assignment.offering.course_id)
    return grade.student_id == user.id and grade.workflow_state == "released"
