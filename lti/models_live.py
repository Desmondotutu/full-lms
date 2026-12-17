"""
Live classroom models (Phase 3, Sprint 17 — Part III §3.3).

The LTI 1.3 machinery in :mod:`lti.models` is generic: it launches *any*
registered tool. A live class is a narrower thing with three extra facts the
generic model has no place for:

- **A time window.** A launch means something different at 09:00 on Tuesday
  than at 14:00 on Friday, so attendance has to know which session was joined.
- **Attendance as evidence.** Who actually turned up is a fact about the
  meeting, written into the same :class:`~academic.models.AttendanceMeeting`
  the paper register uses — not a parallel ledger that quietly disagrees.
- **Recordings outlive the call.** A recording is a media asset whose access
  is a policy decision, not a byproduct.

So the live classroom is a small layer *on top of* LTI 1.3 rather than a
parallel integration: a session points at an :class:`LtiTool` through its
provider, and joining is an ordinary LTI launch that happens to leave a mark.
"""

from django.db import models
from django.utils import timezone


class LiveProvider(models.Model):
    """A conferencing adapter the tenant may schedule sessions on.

    The provider row is deliberately thin: the *behaviour* lives in
    :mod:`lti.adapters`, keyed by ``key``. Adding Microsoft Teams is a new
    adapter and a new row — no change here, which is what the sprint's
    "prepared as a future adapter, no core changes when it arrives" means.
    """

    KEY_CHOICES = [
        ("google_meet", "Google Meet"),
        ("zoom", "Zoom"),
        ("microsoft_teams", "Microsoft Teams"),
    ]

    key = models.CharField(max_length=32, unique=True, choices=KEY_CHOICES)
    name = models.CharField(max_length=80)
    tool = models.ForeignKey(
        "lti.LtiTool",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="live_providers",
        help_text=(
            "The LTI 1.3 tool this provider launches through. Null means the "
            "adapter is registered but has no tool deployed yet — the "
            "provider appears as unavailable rather than as a broken link."
        ),
    )
    requires_oauth = models.BooleanField(
        default=True,
        help_text=(
            "True when the provider needs its own account authorising "
            "(Google/Zoom) before a meeting can be created."
        ),
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def is_available(self) -> bool:
        """Can this provider actually be used right now?"""
        return bool(self.is_active and self.tool_id and self.tool.is_active)

    @property
    def unavailable_reason(self) -> str:
        if not self.is_active:
            return "This provider is disabled."
        if not self.tool_id:
            return "No LTI tool is deployed for this provider yet."
        if not self.tool.is_active:
            return "The LTI tool behind this provider is disabled."
        return ""


class LiveSession(models.Model):
    """One scheduled live class on one provider."""

    STATUS_SCHEDULED = "scheduled"
    STATUS_LIVE = "live"
    STATUS_ENDED = "ended"
    STATUS_CANCELLED = "cancelled"
    STATUS_CHOICES = [
        (STATUS_SCHEDULED, "Scheduled"),
        (STATUS_LIVE, "Live"),
        (STATUS_ENDED, "Ended"),
        (STATUS_CANCELLED, "Cancelled"),
    ]

    course_offering = models.ForeignKey(
        "academic.CourseOffering",
        on_delete=models.CASCADE,
        related_name="live_sessions",
    )
    provider = models.ForeignKey(
        LiveProvider,
        on_delete=models.PROTECT,
        related_name="sessions",
    )
    deployment = models.ForeignKey(
        "lti.LtiDeployment",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="live_sessions",
        help_text=(
            "The deployment a launch resolves to. Attendance is matched on "
            "this rather than on the tool alone, so two providers sharing a "
            "tool cannot cross-credit each other's roster."
        ),
    )

    title = models.CharField(max_length=200)
    agenda = models.TextField(blank=True)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    status = models.CharField(
        max_length=16,
        choices=STATUS_CHOICES,
        default=STATUS_SCHEDULED,
    )

    join_url = models.CharField(
        max_length=500,
        blank=True,
        help_text="Where the room actually is, from the provider.",
    )
    external_id = models.CharField(
        max_length=255,
        blank=True,
        help_text="The provider's own meeting id — needed to fetch a recording.",
    )

    # Plain FKs, not OneToOne: ``AttendanceMeeting`` is unique per
    # (offering, date), so two live classes on one day deliberately share one
    # register. A OneToOne here made the second class unschedulable with a
    # UniqueViolation rather than a useful message.
    attendance_meeting = models.ForeignKey(
        "academic.AttendanceMeeting",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="live_sessions",
    )
    calendar_event = models.ForeignKey(
        "academic.CalendarEvent",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="live_sessions",
    )

    student_recording_access = models.BooleanField(
        default=False,
        help_text=(
            "Whether enrolled students may play the recording once the "
            "session has ended. Off by default: a recording is a second "
            "disclosure of the class, and it is the instructor's call."
        ),
    )

    created_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        related_name="live_sessions_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-starts_at"]
        indexes = [
            models.Index(fields=["course_offering", "starts_at"]),
            models.Index(fields=["status", "starts_at"]),
        ]

    def __str__(self):
        return f"{self.title} — {self.starts_at:%Y-%m-%d %H:%M}"

    def clean(self):
        if self.ends_at and self.starts_at and self.ends_at <= self.starts_at:
            from django.core.exceptions import ValidationError

            raise ValidationError({"ends_at": "The session must end after it starts."})

    @property
    def duration_minutes(self) -> int:
        if not self.starts_at or not self.ends_at:
            return 0
        return max(0, int((self.ends_at - self.starts_at).total_seconds() // 60))

    @property
    def is_open(self) -> bool:
        """Is the room joinable right now?"""
        if self.status != self.STATUS_LIVE:
            return False
        now = timezone.now()
        return self.starts_at <= now <= self.ends_at


class LiveAttendance(models.Model):
    """One person's appearance at a live session, from a real LTI launch.

    A launch is the *evidence*. Not "the instructor marked the roster" —
    a signed LTI launch record that this user produced against this
    deployment. First and last join are both kept because a student who
    drops off and comes back was here for a shorter time than one who
    never left, and the register should be able to say so.
    """

    session = models.ForeignKey(
        LiveSession,
        on_delete=models.CASCADE,
        related_name="attendance",
    )
    user = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.CASCADE,
        related_name="live_attendance",
    )
    enrollment = models.ForeignKey(
        "academic.Enrollment",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="live_attendance",
    )
    launch = models.ForeignKey(
        "lti.LtiLaunchRecord",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="live_attendance",
    )
    is_host = models.BooleanField(
        default=False,
        help_text="Instructor or teaching assistant, per the launch roles.",
    )
    first_joined_at = models.DateTimeField(default=timezone.now)
    last_joined_at = models.DateTimeField(default=timezone.now)
    join_count = models.PositiveSmallIntegerField(default=1)

    class Meta:
        ordering = ["first_joined_at"]
        unique_together = [("session", "user")]
        indexes = [models.Index(fields=["session", "user"])]

    def __str__(self):
        return f"{self.user} @ {self.session}"

    @property
    def minutes_attended(self) -> int:
        span = self.last_joined_at - self.first_joined_at
        return max(0, int(span.total_seconds() // 60))


class LiveRecording(models.Model):
    """A recording of a live session, in the platform's own media storage."""

    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"
    STATE_CHOICES = [
        (PROCESSING, "Processing"),
        (READY, "Ready"),
        (FAILED, "Failed"),
    ]

    session = models.ForeignKey(
        LiveSession,
        on_delete=models.CASCADE,
        related_name="recordings",
    )
    title = models.CharField(max_length=200, blank=True)
    file = models.FileField(
        upload_to="live-recordings/%Y/%m/",
        blank=True,
        null=True,
    )
    provider_recording_id = models.CharField(max_length=255, blank=True)
    duration_seconds = models.PositiveIntegerField(default=0)
    size_bytes = models.BigIntegerField(default=0)
    mime_type = models.CharField(max_length=100, blank=True)
    state = models.CharField(
        max_length=16,
        choices=STATE_CHOICES,
        default=PROCESSING,
    )
    available_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the provider finished producing it. Before this, it is not playable.",
    )
    uploaded_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="recordings_uploaded",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title or f"Recording of {self.session_id}"

    @property
    def is_playable(self) -> bool:
        return bool(
            self.state == self.READY
            and self.available_at
            and self.available_at <= timezone.now()
            and self.file
        )
