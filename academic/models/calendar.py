"""
TG-2.5.3: Academic Calendar and Events

Tenant-level academic calendar with term dates, course schedules,
student personal calendars, event overlay, and iCal export support.
"""
from django.db import models


class CalendarEvent(models.Model):
    """
    A calendar event visible within a tenant.

    Events can be scoped to:
    - Tenant-wide (holidays, exam weeks, registration periods)
    - Course-specific (class sessions, assignment deadlines)
    - User-targeted (role-based: student, instructor, admin)

    Events are time-zone-aware and exportable to iCal.
    """

    EVENT_TYPE_CHOICES = [
        ("holiday", "Holiday"),
        ("exam", "Exam Period"),
        ("registration", "Registration Window"),
        ("class_session", "Class Session"),
        ("deadline", "Deadline"),
        ("announcement", "Announcement"),
        ("other", "Other"),
    ]

    EVENT_COLOR_CHOICES = [
        ("#ef4444", "Red"),
        ("#f97316", "Orange"),
        ("#eab308", "Yellow"),
        ("#22c55e", "Green"),
        ("#3b82f6", "Blue"),
        ("#8b5cf6", "Purple"),
        ("#6b7280", "Gray"),
    ]

    # Scope
    tenant_wide = models.BooleanField(
        default=True,
        help_text="Visible to all users in the tenant.",
    )
    course_offering = models.ForeignKey(
        "academic.CourseOffering",
        on_delete=models.CASCADE,
        null=True, blank=True,
        related_name="calendar_events",
    )
    target_role = models.CharField(
        max_length=20, blank=True,
        help_text="If set, only visible to users with this role.",
    )

    # Event details
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    event_type = models.CharField(
        max_length=20, choices=EVENT_TYPE_CHOICES, default="other",
    )
    color = models.CharField(
        max_length=7, choices=EVENT_COLOR_CHOICES, default="#3b82f6",
    )

    start_datetime = models.DateTimeField()
    end_datetime = models.DateTimeField()
    all_day = models.BooleanField(default=False)

    # Recurrence (simple: daily/weekly/biweekly/monthly with count or until)
    is_recurring = models.BooleanField(default=False)
    recurrence_rule = models.CharField(
        max_length=100, blank=True,
        help_text="RRULE string for recurrence, e.g. 'FREQ=WEEKLY;COUNT=10'.",
    )

    # Metadata
    source_key = models.CharField(
        max_length=255, null=True, blank=True, db_index=True,
        help_text="Key for events auto-synced from activities, e.g. assignment:12.",
    )
    created_by = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="created_calendar_events",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["start_datetime"]
        indexes = [
            models.Index(fields=["start_datetime", "end_datetime"]),
            models.Index(fields=["tenant_wide", "course_offering"]),
        ]

    def __str__(self):
        return f"{self.title} ({self.get_event_type_display()})"

    def to_ical_dict(self) -> dict:
        """Export event as a dict suitable for ical generation."""
        return {
            "uid": f"event-{self.id}@aviatolms",
            "summary": self.title,
            "description": self.description,
            "start": self.start_datetime,
            "end": self.end_datetime,
            "all_day": self.all_day,
            "rrule": self.recurrence_rule or None,
        }