"""
Self-enrollment service — direct student enrollment with optional
access codes (Blackboard parity row #12).

Flow: student posts {access_code?} to POST /api/offerings/{id}/self-enroll/.
The service verifies the offering is open for self-enrollment, checks the
access code (case-sensitive), then enrolls through the standard
EnrollmentService with all its business rules (capacity, duplicates,
prerequisites) and audit trail.
"""

from django.core.exceptions import ValidationError


def self_enroll(*, offering, student, access_code: str = ""):
    """
    Enroll the student directly in the offering. Raises ValidationError
    with a user-safe message on any failure.
    """
    from academic.services.enrollment_service import EnrollmentService

    if not offering.self_enrollment_enabled:
        raise ValidationError("This course is not open for self-enrollment.")
    if offering.status != "open":
        raise ValidationError("This course is not open for enrollment.")
    expected = (offering.access_code or "").strip()
    provided = (access_code or "").strip()
    if expected and provided != expected:
        raise ValidationError("Invalid access code.")

    service = EnrollmentService()
    try:
        return service.enroll_student(
            student=student,
            course_offering=offering,
            actor=student,
            source="self",
        )
    except ValueError as exc:
        raise ValidationError(str(exc))
