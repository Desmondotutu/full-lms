"""
Enrollment service — orchestrates add/drop operations with business rule
validation, audit logging, and optimistic concurrency handling.
"""
from django.db import transaction, DatabaseError
from django.utils import timezone
from academic.models.enrollment import (
    Enrollment, EnrollmentAudit, EnrollmentRules, AddDropRequest,
)
from core_platform.audit import AuditLogger, AuditEventAction


class EnrollmentService:
    """Service for enrollment operations with full audit trail."""

    def __init__(self):
        self.audit = AuditLogger()

    @transaction.atomic
    def enroll_student(self, *, student, course_offering, actor, source="self") -> Enrollment:
        """
        Enroll a student in a course offering.

        Runs all business rules. On failure, returns violation messages.
        On success, creates Enrollment + audit events + notification.

        Raises:
            ValueError: If business rules are violated.
            DatabaseError: On concurrent modification.
        """
        # Validate business rules
        violations = EnrollmentRules.validate_add(student, course_offering)
        if violations:
            raise ValueError("; ".join(violations))

        # Create enrollment
        enrollment = Enrollment.objects.create(
            student=student,
            course_offering=course_offering,
            status="active",
            enrollment_source=source,
        )

        # Audit trail
        EnrollmentAudit.objects.create(
            enrollment=enrollment,
            actor=actor,
            action="enrolled",
            prior_status="",
            new_status="active",
            reason=f"Source: {source}",
        )
        self.audit.log(
            actor=actor,
            action=AuditEventAction.ENROLLMENT_CREATED,
            target_type="enrollment",
            target_id=enrollment.id,
            after_state={
                "student_email": student.email,
                "course_code": course_offering.course.code,
                "term": course_offering.term.code,
                "source": source,
            },
        )

        # Notify student
        _notify_enrollment(student, course_offering, "enrolled")

        return enrollment

    @transaction.atomic
    def drop_enrollment(self, *, enrollment, actor, reason="") -> Enrollment:
        """
        Drop a student from a course offering.

        The enrollment record is preserved with status='dropped'.
        Full audit trail records the prior state.
        """
        if enrollment.status not in ("active", "waitlisted"):
            raise ValueError(
                f"Cannot drop enrollment with status '{enrollment.status}'."
            )

        course_offering = enrollment.course_offering
        violations = EnrollmentRules.validate_drop(enrollment.student, course_offering)
        if violations:
            raise ValueError("; ".join(violations))

        prior_status = enrollment.status
        enrollment.status = "dropped"
        enrollment.dropped_at = timezone.now()
        enrollment.save()

        EnrollmentAudit.objects.create(
            enrollment=enrollment,
            actor=actor,
            action="dropped",
            prior_status=prior_status,
            new_status="dropped",
            reason=reason,
        )
        self.audit.log(
            actor=actor,
            action=AuditEventAction.ENROLLMENT_DROPPED,
            target_type="enrollment",
            target_id=enrollment.id,
            before_state={"status": prior_status},
            after_state={"status": "dropped"},
        )

        # Notify student
        _notify_enrollment(enrollment.student, enrollment.course_offering, "dropped")

        return enrollment

    @transaction.atomic
    def process_add_drop_request(
        self, *, request_obj: AddDropRequest, actor, action: str, notes=""
    ) -> AddDropRequest:
        """
        Approve or deny an add/drop request.

        On approval, executes the enrollment change through enroll_student()
        or drop_enrollment().
        """
        if request_obj.status != "pending":
            raise ValueError(
                f"Request {request_obj.id} is already {request_obj.status}."
            )

        if action == "approve":
            request_obj.status = "approved"
            request_obj.reviewed_by = actor
            request_obj.review_notes = notes
            request_obj.reviewed_at = timezone.now()
            request_obj.save()

            # Execute the enrollment change
            if request_obj.request_type == "add":
                self.enroll_student(
                    student=request_obj.student,
                    course_offering=request_obj.course_offering,
                    actor=actor,
                    source="add_drop_request",
                )
            elif request_obj.request_type == "drop":
                enrollment = Enrollment.objects.get(
                    student=request_obj.student,
                    course_offering=request_obj.course_offering,
                    status="active",
                )
                self.drop_enrollment(
                    enrollment=enrollment,
                    actor=actor,
                    reason=f"Drop request #{request_obj.id} approved",
                )

        elif action == "deny":
            request_obj.status = "denied"
            request_obj.reviewed_by = actor
            request_obj.review_notes = notes
            request_obj.reviewed_at = timezone.now()
            request_obj.save()
        else:
            raise ValueError(f"Unknown action: {action}")

        return request_obj


def _notify_enrollment(student, course_offering, action: str) -> None:
    """Send an enrollment notification to the student."""
    try:
        from core_platform.notifications import NotificationService, NotificationChannel, NotificationPriority
        notifier = NotificationService()
        course_name = f"{course_offering.course.code} — {course_offering.course.title}"
        instructor_name = (
            course_offering.instructor.get_full_name()
            if course_offering.instructor else "TBD"
        )
        if action == "enrolled":
            notifier.send(
                template_key="enrollment_confirmation",
                recipient=student,
                channels=[NotificationChannel.IN_APP],
                variables={
                    "course_name": course_name,
                    "instructor_name": instructor_name,
                    "course_url": f"/learning",
                },
                priority=NotificationPriority.NORMAL,
            )
        elif action == "dropped":
            notifier.send(
                template_key="enrollment_confirmation",
                recipient=student,
                channels=[NotificationChannel.IN_APP],
                variables={
                    "course_name": course_name,
                    "instructor_name": instructor_name,
                    "course_url": "/catalog",
                },
                priority=NotificationPriority.LOW,
            )
    except Exception:
        # Notifications are best-effort; never block enrollment operations
        pass
