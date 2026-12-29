"""
Notification template management and multi-channel delivery.

Design:
- Templates are versioned, tenant-customizable, and rendered with Django templates.
- Multi-channel delivery: email, in-app notifications, push-ready webhooks.
- Delivery status is tracked per notification.
- Template variables are validated at render time to prevent silent failures.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Channel types
# ---------------------------------------------------------------------------

class NotificationChannel(str, Enum):
    EMAIL = "email"
    IN_APP = "in_app"
    PUSH = "push"      # Stub — push notification infrastructure deferred
    SMS = "sms"         # Stub — uses existing SMSService


class NotificationStatus(str, Enum):
    PENDING = "pending"
    SENT = "sent"
    DELIVERED = "delivered"
    FAILED = "failed"
    READ = "read"       # In-app only


class NotificationPriority(str, Enum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


# ---------------------------------------------------------------------------
# Template management
# ---------------------------------------------------------------------------

@dataclass
class NotificationTemplate:
    """Definition of a notification template."""

    template_key: str                    # e.g., 'welcome_email', 'grade_posted'
    name: str                            # Human-readable name
    description: str
    channels: list[NotificationChannel]
    default_subject: str = ""            # Email subject (with Django template variables)
    default_body_html: str = ""          # HTML body template
    default_body_text: str = ""          # Plain text fallback
    required_variables: list[str] = field(default_factory=list)
    version: int = 1
    is_active: bool = True
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


# Built-in notification templates
BUILTIN_TEMPLATES: dict[str, NotificationTemplate] = {
    "welcome": NotificationTemplate(
        template_key="welcome",
        name="Welcome Email",
        description="Sent when a new user joins a tenant.",
        channels=[NotificationChannel.EMAIL, NotificationChannel.IN_APP],
        default_subject="Welcome to {{ tenant_name }}!",
        default_body_html="""
        <h1>Welcome, {{ user_first_name }}!</h1>
        <p>You've been added to <strong>{{ tenant_name }}</strong> as a {{ user_role }}.</p>
        <p><a href="{{ login_url }}">Click here to get started</a>.</p>
        """,
        default_body_text="Welcome, {{ user_first_name }}! "
                          "You've been added to {{ tenant_name }} as a {{ user_role }}. "
                          "Visit {{ login_url }} to get started.",
        required_variables=["tenant_name", "user_first_name", "user_role", "login_url"],
    ),
    "password_reset": NotificationTemplate(
        template_key="password_reset",
        name="Password Reset",
        description="Password reset link.",
        channels=[NotificationChannel.EMAIL],
        default_subject="Reset your AviatoLMS password",
        default_body_html="""
        <h1>Password Reset</h1>
        <p>Click the link below to reset your password. It expires in {{ expiry_hours }} hours.</p>
        <p><a href="{{ reset_url }}">Reset Password</a></p>
        <p>If you didn't request this, ignore this email.</p>
        """,
        default_body_text="Reset your password: {{ reset_url }}. "
                          "This link expires in {{ expiry_hours }} hours.",
        required_variables=["reset_url", "expiry_hours"],
    ),
    "grade_posted": NotificationTemplate(
        template_key="grade_posted",
        name="Grade Posted",
        description="Sent when a new grade is available.",
        channels=[NotificationChannel.IN_APP, NotificationChannel.EMAIL],
        default_subject="New grade posted: {{ course_name }}",
        default_body_html="""
        <p>A new grade has been posted for <strong>{{ assessment_name }}</strong>
        in {{ course_name }}.</p>
        <p><a href="{{ gradebook_url }}">View your grade</a></p>
        """,
        default_body_text="A new grade has been posted for {{ assessment_name }} "
                          "in {{ course_name }}. View: {{ gradebook_url }}",
        required_variables=["course_name", "assessment_name", "gradebook_url"],
    ),
    "course_completed": NotificationTemplate(
        template_key="course_completed",
        name="Course Completed",
        description="Sent when a student meets all course completion criteria.",
        channels=[NotificationChannel.IN_APP],
        default_subject="Course completed: {{ course_name }}",
        default_body_html="""
        <p>You have completed <strong>{{ course_name }}</strong>.</p>
        <p><a href="{{ course_url }}">View course</a></p>
        """,
        default_body_text="You completed {{ course_name }}. View: {{ course_url }}",
        required_variables=["course_name", "course_url"],
    ),
    "enrollment_confirmation": NotificationTemplate(
        template_key="enrollment_confirmation",
        name="Enrollment Confirmation",
        description="Sent when a student enrolls in a course.",
        channels=[NotificationChannel.EMAIL, NotificationChannel.IN_APP],
        default_subject="Enrolled: {{ course_name }}",
        default_body_html="""
        <h1>Enrollment Confirmed</h1>
        <p>You are now enrolled in <strong>{{ course_name }}</strong>.</p>
        <p>Instructor: {{ instructor_name }}</p>
        <p><a href="{{ course_url }}">Go to course</a></p>
        """,
        default_body_text="You are now enrolled in {{ course_name }} "
                          "with {{ instructor_name }}. Visit: {{ course_url }}",
        required_variables=["course_name", "instructor_name", "course_url"],
    ),
    "file_scanned": NotificationTemplate(
        template_key="file_scanned",
        name="File Scan Complete",
        description="Sent after malware scan completes on an uploaded file.",
        channels=[NotificationChannel.IN_APP],
        default_subject="File scan complete: {{ filename }}",
        default_body_html="""
        <p>Your file <strong>{{ filename }}</strong> has been scanned.</p>
        <p>Status: {{ scan_status }}</p>
        """,
        default_body_text="File {{ filename }} scan: {{ scan_status }}",
        required_variables=["filename", "scan_status"],
    ),
    # Phase 2 Sprint 11 (QMS/SMS) — corrective actions and currency alerts.
    "corrective_action_assigned": NotificationTemplate(
        template_key="corrective_action_assigned",
        name="Corrective Action Assigned",
        description="Sent to the owner when a QMS corrective action is raised.",
        channels=[NotificationChannel.IN_APP],
        default_subject="Corrective action assigned: {{ action_title }}",
        default_body_html="""
        <p>A corrective action has been assigned to you:</p>
        <p><strong>{{ action_title }}</strong><br>
        Finding {{ finding_code }} — {{ finding_title }}<br>
        Audit {{ audit_reference }} · due {{ due_on }}</p>
        """,
        default_body_text="Corrective action assigned: {{ action_title }} "
                          "(finding {{ finding_code }} — {{ finding_title }}), "
                          "due {{ due_on }}.",
        required_variables=[
            "action_title", "finding_code", "finding_title", "due_on",
            "audit_reference",
        ],
    ),
    "corrective_action_evidence": NotificationTemplate(
        template_key="corrective_action_evidence",
        name="Corrective Action Evidence Submitted",
        description="Sent to the auditor when evidence is submitted.",
        channels=[NotificationChannel.IN_APP],
        default_subject="Evidence submitted: {{ action_title }}",
        default_body_html="""
        <p>Evidence has been submitted for <strong>{{ action_title }}</strong>
        (finding {{ finding_code }}, owner {{ owner }}). It is awaiting verification.</p>
        """,
        default_body_text="Evidence submitted for {{ action_title }} "
                          "(finding {{ finding_code }}, owner {{ owner }}).",
        required_variables=["action_title", "finding_code", "owner"],
    ),
    "corrective_action_closed": NotificationTemplate(
        template_key="corrective_action_closed",
        name="Corrective Action Closed",
        description="Sent to the owner when their action is verified and closed.",
        channels=[NotificationChannel.IN_APP],
        default_subject="Corrective action closed: {{ action_title }}",
        default_body_html="""
        <p><strong>{{ action_title }}</strong> (finding {{ finding_code }})
        has been verified and closed.</p>
        """,
        default_body_text="{{ action_title }} (finding {{ finding_code }}) "
                          "has been verified and closed.",
        required_variables=["action_title", "finding_code"],
    ),
    "licence_expiry_alert": NotificationTemplate(
        template_key="licence_expiry_alert",
        name="Licence / Medical Expiry Alert",
        description="Sent to the pilot, their instructors and the "
                    "coordinators when a credential expires or is about to.",
        channels=[NotificationChannel.IN_APP, NotificationChannel.EMAIL],
        default_subject="{{ pilot_name }}: {{ item_label }} {{ days_left }}",
        default_body_html="""
        <p><strong>{{ pilot_name }}</strong> — {{ item_label }}
        ({{ item_kind }}) {{ days_left }}, expiring {{ expires_on }}.</p>
        <p><a href="{{ currency_url }}">Review currency</a></p>
        """,
        default_body_text="{{ pilot_name }}: {{ item_label }} {{ days_left }}, "
                          "expiring {{ expires_on }}. Review: {{ currency_url }}",
        required_variables=[
            "pilot_name", "item_label", "item_kind", "expires_on",
            "days_left", "currency_url",
        ],
    ),

    # -- Phase 3 Sprint 13: classroom bookings ---------------------------
    "classroom_booking_changed": NotificationTemplate(
        template_key="classroom_booking_changed",
        name="Room Booking Confirmed or Moved",
        description="Sent to the instructor and the coordinator when a "
                    "classroom session is booked or its time changes.",
        channels=[NotificationChannel.IN_APP, NotificationChannel.EMAIL],
        default_subject="Room booked: {{ title }} — {{ when }}",
        default_body_html="""
        <p><strong>{{ title }}</strong> is booked for
        <strong>{{ when }}</strong>.</p>
        <p>{{ classroom }}</p>
        {% if reason %}<p>Reason: {{ reason }}</p>{% endif %}
        <p>Booked by {{ actor }}.</p>
        """,
        default_body_text="Room booked: {{ title }} on {{ when }} in "
                          "{{ classroom }}. Booked by {{ actor }}.",
        required_variables=["title", "classroom", "when", "actor"],
    ),
    "classroom_booking_cancelled": NotificationTemplate(
        template_key="classroom_booking_cancelled",
        name="Room Booking Cancelled",
        description="Sent to the instructor and the coordinator when a "
                    "classroom session is cancelled and the room released.",
        channels=[NotificationChannel.IN_APP, NotificationChannel.EMAIL],
        default_subject="Cancelled: {{ title }} — {{ when }}",
        default_body_html="""
        <p><strong>{{ title }}</strong> on {{ when }} has been cancelled and
        <strong>{{ classroom }}</strong> released.</p>
        {% if reason %}<p>Reason: {{ reason }}</p>{% endif %}
        <p>Cancelled by {{ actor }}.</p>
        """,
        default_body_text="Cancelled: {{ title }} on {{ when }} in "
                          "{{ classroom }}. Cancelled by {{ actor }}.",
        required_variables=["title", "classroom", "when", "actor"],
    ),

    # -- Phase 3 Sprint 14: instructor absence ---------------------------
    "instructor_absence_recorded": NotificationTemplate(
        template_key="instructor_absence_recorded",
        name="Absence Recorded or Approved",
        description="Sent to the instructor when time off is recorded for "
                    "them or a coordinator approves their request.",
        channels=[NotificationChannel.IN_APP, NotificationChannel.EMAIL],
        default_subject="{{ category }} recorded: {{ when }}",
        default_body_html="""
        <p>Your <strong>{{ category }}</strong> is now {{ status|lower }}:</p>
        <p>{{ when }} → {{ until }}</p>
        <p>Recorded by {{ actor }}.</p>
        """,
        default_body_text="Your {{ category }} is {{ status|lower }}: "
                          "{{ when }} to {{ until }}. Recorded by {{ actor }}.",
        required_variables=["category", "when", "until", "status", "actor"],
    ),

    # -- Phase 4 Sprint 27: certificate lifecycle to the holder ----------
    "certificate_issued": NotificationTemplate(
        template_key="certificate_issued",
        name="Certificate Issued / Released",
        description="Sent to the holder when their certificate lands on "
                    "their dashboard.",
        channels=[NotificationChannel.IN_APP, NotificationChannel.EMAIL],
        default_subject="Your certificate is ready: {{ certificate_number }}",
        default_body_html="""
        <p>Your certificate <strong>{{ certificate_number }}</strong>
        for {{ course }} has been issued.</p>
        <p><a href="{{ verify_url }}">Verify or share it</a></p>
        """,
        default_body_text="Your certificate {{ certificate_number }} for "
                          "{{ course }} has been issued. Verify: "
                          "{{ verify_url }}",
        required_variables=["certificate_number", "course", "verify_url"],
    ),
    "certificate_revoked": NotificationTemplate(
        template_key="certificate_revoked",
        name="Certificate Revoked",
        description="Sent to the holder when a released certificate is "
                    "withdrawn — with the reason, because the holder is "
                    "the person most affected.",
        channels=[NotificationChannel.IN_APP, NotificationChannel.EMAIL],
        default_subject="Certificate revoked: {{ certificate_number }}",
        default_body_html="""
        <p>Your certificate <strong>{{ certificate_number }}</strong>
        has been revoked.</p>
        <p>Reason: {{ reason }}</p>
        """,
        default_body_text="Your certificate {{ certificate_number }} has "
                          "been revoked. Reason: {{ reason }}",
        required_variables=["certificate_number", "reason"],
    ),
}


# ---------------------------------------------------------------------------
# Template resolver
# ---------------------------------------------------------------------------

class TemplateResolver:
    """
    Resolves notification templates, merging defaults with per-tenant overrides.

    For Phase 1, uses in-memory BUILTIN_TEMPLATES. In Phase 2+, loads from
    the database for tenant-specific customization.
    """

    def __init__(self):
        self._templates: dict[str, NotificationTemplate] = dict(BUILTIN_TEMPLATES)

    def get_template(self, template_key: str) -> Optional[NotificationTemplate]:
        """Get a notification template by key."""
        return self._templates.get(template_key)

    def list_templates(self) -> list[NotificationTemplate]:
        """List all available templates."""
        return list(self._templates.values())

    def register_template(self, template: NotificationTemplate) -> None:
        """Register a new or updated template."""
        self._templates[template.template_key] = template

    def render(self, template_key: str, variables: dict) -> tuple[str, str]:
        """
        Render a template with the given variables.

        Returns:
            (subject, body_html) as rendered strings.

        Raises:
            ValueError: If required variables are missing.
        """
        template = self.get_template(template_key)
        if not template:
            raise ValueError(f"Unknown notification template: '{template_key}'")

        # Validate required variables
        missing = set(template.required_variables) - set(variables.keys())
        if missing:
            raise ValueError(
                f"Template '{template_key}' missing required variables: {missing}"
            )

        # Simple {{ variable }} substitution (no Django template engine needed for Phase 1)
        subject = _simple_render(template.default_subject, variables)
        body_html = _simple_render(template.default_body_html, variables)
        body_text = _simple_render(template.default_body_text, variables)

        return subject, body_html or body_text


def _simple_render(template_str: str, variables: dict) -> str:
    """Render {{ var }} placeholders in a template string."""
    result = template_str
    for key, value in variables.items():
        result = result.replace(f"{{{{ {key} }}}}", str(value))
    return result.strip()


# ---------------------------------------------------------------------------
# Notification service
# ---------------------------------------------------------------------------

class NotificationService:
    """
    Main notification service.

    Usage:
        notifier = NotificationService()
        notifier.send(
            template_key="welcome",
            recipient=user,
            channels=[NotificationChannel.EMAIL, NotificationChannel.IN_APP],
            variables={...},
        )
    """

    def __init__(self, template_resolver: Optional[TemplateResolver] = None):
        self._templates = template_resolver or TemplateResolver()

    def send(
        self,
        *,
        template_key: str,
        recipient: Any,           # CustomUser
        channels: list[NotificationChannel],
        variables: dict,
        priority: NotificationPriority = NotificationPriority.NORMAL,
        sender: Any = None,
    ) -> dict[str, NotificationStatus]:
        """
        Send a notification through one or more channels.

        Returns:
            Dict mapping channel → status.

        Each channel delivery is tracked independently — if one channel fails,
        the others still attempt delivery.
        """
        subject, body = self._templates.render(template_key, variables)

        results: dict[str, NotificationStatus] = {}

        for channel in channels:
            try:
                if channel == NotificationChannel.EMAIL:
                    self._send_email(recipient, subject, body)
                    results[channel.value] = NotificationStatus.SENT
                elif channel == NotificationChannel.IN_APP:
                    self._send_in_app(template_key, recipient, subject, body, priority)
                    results[channel.value] = NotificationStatus.DELIVERED
                elif channel == NotificationChannel.SMS:
                    self._send_sms(recipient, body)
                    results[channel.value] = NotificationStatus.SENT
                else:
                    results[channel.value] = NotificationStatus.FAILED
                    logger.warning("Channel %s not implemented", channel.value)
            except Exception as exc:
                logger.error(
                    "Notification delivery failed: template=%s channel=%s recipient=%s error=%s",
                    template_key, channel.value, recipient.email, exc,
                )
                results[channel.value] = NotificationStatus.FAILED

        return results

    def _send_email(self, recipient: Any, subject: str, body: str) -> None:
        """Send via EmailService."""
        from communications.services.email_service import EmailService
        service = EmailService()
        service.send(
            to_email=recipient.email,
            template_name="notification",
            subject=subject,
            context={"body": body},
        )

    def _send_in_app(
        self,
        template_key: str,
        recipient: Any,
        subject: str,
        body: str,
        priority: NotificationPriority,
    ) -> None:
        """Persist an in-app notification to the database."""
        from communications.models import InAppNotification

        # Map template keys to notification types
        type_map = {
            "grade_posted": InAppNotification.NotificationType.GRADE_POSTED,
            "course_completed": InAppNotification.NotificationType.GENERAL,
            "enrollment_confirmation": InAppNotification.NotificationType.ENROLLMENT,
            "file_scanned": InAppNotification.NotificationType.FILE_SCANNED,
            "welcome": InAppNotification.NotificationType.SYSTEM,
            # Sprint 27: aviation regulatory routing.
            "licence_expiry_alert": (
                InAppNotification.NotificationType.CURRENCY_EXPIRY),
            "certificate_issued": (
                InAppNotification.NotificationType.CERTIFICATE_STATUS),
            "certificate_revoked": (
                InAppNotification.NotificationType.CERTIFICATE_STATUS),
            "regulatory_deadline": (
                InAppNotification.NotificationType.REGULATORY_DEADLINE),
        }

        InAppNotification.objects.create(
            recipient=recipient,
            title=subject,
            body=body,
            notification_type=type_map.get(
                template_key,
                InAppNotification.NotificationType.GENERAL,
            ),
        )

        logger.info(
            "IN-APP NOTIFICATION | to=%s subject='%s' priority=%s",
            recipient.email, subject, priority.value,
        )

    def _send_sms(self, recipient: Any, body: str) -> None:
        """Send via SMSService. Stub if SMS_API_URL not configured."""
        from communications.services.sms_service import SMSService
        service = SMSService()
        service.send_sms(phone_number=recipient.phone_number, message=body)

    def get_delivery_status(self, notification_id: str) -> dict:
        """Return delivery status for a notification. Stub for Phase 1."""
        return {"notification_id": notification_id, "status": "unknown"}
