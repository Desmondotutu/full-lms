"""
Integration models — calendar feed tokens, SCORM packages, originality
reports (Blackboard parity rows #6–7, #18, #34).
"""
from django.conf import settings
from django.db import models

from academic.services.ics_service import generate_token


class CalendarFeedToken(models.Model):
    """
    Per-user token for the token-authenticated ICS calendar feed
    (rows #6–7: share calendar / add external calendar).
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="calendar_feed_token",
    )
    token = models.CharField(max_length=64, unique=True, editable=False)
    include_course_events = models.BooleanField(default=True)
    include_deadlines = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_accessed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["user"]

    def __str__(self):
        return f"CalendarFeedToken({self.user_id})"

    def save(self, *args, **kwargs):
        if not self.token:
            self.token = generate_token()
        super().save(*args, **kwargs)

    def touch(self):
        from django.utils import timezone
        self.last_accessed_at = timezone.now()
        self.save(update_fields=["last_accessed_at"])


class SCORMPackage(models.Model):
    """
    An imported SCORM 1.2/2004 package attached to a course
    (row #18). Import validates the manifest; playback is served by the
    SCORM player view; results flow into the gradebook via
    OriginalityReport-style integration points (rollup endpoint).
    """

    course = models.ForeignKey(
        "academic.Course", on_delete=models.CASCADE, related_name="scorm_packages",
    )
    title = models.CharField(max_length=255)
    version = models.CharField(
        max_length=10, default="1.2",
        help_text="SCORM version: '1.2' or '2004'.",
    )
    manifest_identifier = models.CharField(max_length=255, blank=True)
    launch_file = models.CharField(
        max_length=500, blank=True,
        help_text="Relative path of the launchable resource (from imsmanifest.xml).",
    )
    package_file = models.FileField(
        upload_to="scorm_packages/%Y/%m/", null=True, blank=True,
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="scorm_packages_uploaded",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["course", "title"]

    def __str__(self):
        return f"{self.course.code} — {self.title} (SCORM {self.version})"


class SCORMAttempt(models.Model):
    """
    One learner session inside a SCORM package (row #18 playback).

    Runtime data modelled on the SCORM data model subset: completion
    (completed/incomplete/unknown), success (passed/failed/unknown) and a
    0–100 raw score. The player PUTs cmi.core.lesson_status /
    cmi.core.score.raw here; the rollup endpoint aggregates per offering.
    """

    class Completion(models.TextChoices):
        COMPLETED = "completed", "Completed"
        INCOMPLETE = "incomplete", "Incomplete"
        UNKNOWN = "unknown", "Unknown"

    class Success(models.TextChoices):
        PASSED = "passed", "Passed"
        FAILED = "failed", "Failed"
        UNKNOWN = "unknown", "Unknown"

    package = models.ForeignKey(
        SCORMPackage, on_delete=models.CASCADE, related_name="attempts",
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="scorm_attempts",
    )
    completion_status = models.CharField(
        max_length=15, choices=Completion.choices, default=Completion.UNKNOWN,
    )
    success_status = models.CharField(
        max_length=10, choices=Success.choices, default=Success.UNKNOWN,
    )
    score_raw = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
        help_text="Learner's raw score, normalised to 0–100.",
    )
    session_seconds = models.PositiveIntegerField(default=0)
    started_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["package", "student", "-started_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["package", "student"],
                name="uniq_scorm_attempt_per_student",
            )
        ]

    def __str__(self):
        return f"{self.student} @ {self.package.title}: {self.completion_status}"


class OriginalityReport(models.Model):
    """
    Originality/plagiarism check result for an attempt answer or upload
    (row #34). Provider-agnostic: an integration (e.g. Turnitin,
    SafeAssign-compatible service) implements the OriginalityProvider
    interface in academic.services.originality_service and persists its
    result here.
    """

    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("processing", "Processing"),
        ("complete", "Complete"),
        ("failed", "Failed"),
    ]

    # Exactly one of ``attempt`` / ``assignment_submission`` is set,
    # depending on what was checked (assessment attempt vs assignment
    # submission).
    attempt = models.ForeignKey(
        "assessment.AssessmentAttempt", on_delete=models.CASCADE,
        related_name="originality_reports", null=True, blank=True,
    )
    assignment_submission = models.ForeignKey(
        "academic.AssignmentSubmission", on_delete=models.CASCADE,
        related_name="originality_reports", null=True, blank=True,
    )
    provider = models.CharField(
        max_length=50, default="internal",
        help_text="Which originality service produced this report.",
    )
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default="pending")
    similarity_score = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
        help_text="0–100% similarity to existing sources.",
    )
    report_url = models.URLField(blank=True)
    #: The provider's own id for this submission.
    #:
    #: Needed because a report is a *two-phase* operation for any real vendor:
    #: submit returns a reference, and only a later poll can be made against it.
    #: With one internal provider there was nothing to poll against and no
    #: column was required; adding a vendor adapter made the gap concrete.
    external_reference = models.CharField(
        max_length=255, blank=True,
        help_text="The provider's own submission id, for polling.",
    )
    matches = models.JSONField(
        default=list, blank=True,
        help_text="Provider-specific match details (source, %, url).",
    )
    checked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        target = (
            f"attempt {self.attempt_id}" if self.attempt_id
            else f"assignment submission {self.assignment_submission_id}"
        )
        return f"Originality({self.provider}, {self.status}) for {target}"
