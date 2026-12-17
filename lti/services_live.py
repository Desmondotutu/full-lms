"""
Live classroom engine (Phase 3, Sprint 17 — Part III §3.3).

Scheduling a live class is four things done together, because a session that
exists without its register, its calendar entry and its room is worse than a
session that was never created:

1. ask the provider for a room,
2. write the :class:`~academic.models.AttendanceMeeting` the paper register uses,
3. post a :class:`~academic.models.CalendarEvent` so it appears in the calendar,
4. record who scheduled it and against which LTI deployment.

Joining is the other direction and it is deliberately thin: a join is an
ordinary LTI launch, and the only thing this module adds is that a launch
which resolves to a live session also writes attendance. That is the whole of
"attendance capture from LTI launch data" — the launch is the evidence, so
there is nothing for an instructor to remember to tick.

Two rules this module follows because Sprint 16 paid for learning them:

- **Validate outside the transaction.** Every refusal is raised *before* any
  ``transaction.atomic`` block opens, so the audit row the refusal writes is
  not rolled back with it. A refused attempt that is then erased from the
  trail is indistinguishable from an attempt that never happened.
- **A refused attempt is still an attempt.** Scheduling as a student, reading
  someone else's register, playing an unreleased recording — all audited,
  not only the ones that succeed.

``actor`` is the user, matching every other service in this codebase.
"""

from __future__ import annotations

from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from core_platform.audit import AuditLogger
from core_platform.rbac import (
    Permission,
    course_role_permissions,
    has_course_permission,
    has_permission,
)

from . import adapters
from .models import Lti_oidc_state, LtiDeployment
from .models_live import (
    LiveAttendance,
    LiveProvider,
    LiveRecording,
    LiveSession,
)


class LiveRefused(Exception):
    """Where the session is, is wrong. 409 — retry after the other side acts."""

    def __init__(
        self, detail: str, *, code: str = "workflow_conflict", remediation: dict | None = None
    ):
        self.detail = detail
        self.code = code
        self.remediation = remediation
        super().__init__(detail)

    def as_dict(self) -> dict:
        return {"code": self.code, "detail": self.detail, "remediation": self.remediation}


class LiveForbidden(Exception):
    """The actor may not do this. 403 — nothing they sent will ever work."""

    def __init__(self, detail: str, *, code: str = "forbidden"):
        self.detail = detail
        self.code = code
        super().__init__(detail)

    def as_dict(self) -> dict:
        return {"code": self.code, "detail": self.detail, "remediation": None}


def _full_name(user) -> str:
    name = " ".join(filter(None, [user.first_name, user.last_name])).strip()
    return name or getattr(user, "email", "") or str(user)


def _audit(event, *, actor, session=None, **metadata) -> None:
    AuditLogger().log(
        actor=actor,
        action=event,
        target_type="live_session",
        target_id=str(session.pk) if session is not None else "—",
        metadata={"provider": session.provider.key if session else "—", **metadata},
    )


def _require(user, permission: Permission, detail: str) -> None:
    """A permission check that leaves a trace when it fails."""
    if not has_permission(user, permission):
        _audit("live_session.refused", actor=user, permission=permission.value, detail=detail)
        raise LiveForbidden(detail)


def _may_host(user, offering_id) -> bool:
    """
    May this person run a live class in this offering?

    Course-scoped, because "creates and manages Meet/Zoom sessions" is a
    **course** role (``live_session_host``) as well as something an
    instructor or an admin may do — and it is checked against the offering
    rather than globally. Asking globally is how one instructor ends up
    hosting another's class, the same mistake the certificate sprint made
    with ``course.edit``.
    """
    if user is None or not getattr(user, "is_active", False):
        return False
    if user.is_staff:
        return True
    return has_course_permission(user, Permission.LIVE_SESSION_MANAGE, offering_id)


def _require_host(user, offering_id, detail: str) -> None:
    if not _may_host(user, offering_id):
        _audit(
            "live_session.refused",
            actor=user,
            permission=Permission.LIVE_SESSION_MANAGE.value,
            detail=detail,
        )
        raise LiveForbidden(detail)


def _may_read_register(user, session: LiveSession) -> bool:
    """
    Who may read a live class register?

    Deliberately **not** ``gradebook.view``: that is a system permission
    students hold, because a student may read their own transcript — so
    gating a register on it would publish the whole roster. The register
    belongs to the instructor, to whoever grades in that course, and to
    staff.
    """
    if user is None or not getattr(user, "is_active", False):
        return False
    if user.is_staff:
        return True
    offering = session.course_offering
    if user == offering.instructor:
        return True
    grading = {Permission.GRADE_MARK, Permission.GRADEBOOK_EDIT}
    if course_role_permissions(user, offering.pk) & grading:
        return True
    return has_permission(user, Permission.SCHEDULE_MANAGE)


# ---------------------------------------------------------------------------
# Providers
# ---------------------------------------------------------------------------


def providers(*, only_available: bool = False) -> list[dict]:
    """
    The provider registry, as the UI needs it.

    Unavailable providers are *listed* rather than hidden, with the reason
    attached: an instructor who cannot find Google Meet cannot tell whether it
    is missing, disabled, or merely unconfigured — and "unconfigured" is a
    support ticket while "missing" looks like a bug in the product.
    """
    out = []
    for provider in LiveProvider.objects.select_related("tool").all():
        if only_available and not provider.is_available:
            continue
        out.append(
            {
                "id": provider.pk,
                "key": provider.key,
                "name": provider.name,
                "is_available": provider.is_available,
                "unavailable_reason": provider.unavailable_reason,
                "requires_oauth": provider.requires_oauth,
                "tool": provider.tool.name if provider.tool_id else None,
            }
        )
    return out


def register_provider(*, key: str, name: str, tool=None) -> LiveProvider:
    """Create or update a provider row. Used by the seed and by admin setup."""
    if key not in adapters.registered_keys():
        raise LiveRefused(
            f"'{key}' has no adapter registered.",
            code="adapter_missing",
            remediation={"action": "register_adapter"},
        )
    provider, _ = LiveProvider.objects.update_or_create(
        key=key,
        defaults={"name": name, "tool": tool},
    )
    return provider


# ---------------------------------------------------------------------------
# Scheduling
# ---------------------------------------------------------------------------


def schedule(
    *,
    actor,
    offering,
    provider_key: str,
    title: str,
    starts_at,
    duration_minutes: int,
    agenda: str = "",
    student_recording_access: bool = False,
) -> LiveSession:
    """
    Create a live session and everything that has to exist with it.

    Validation *and* the provider call both happen before the transaction
    opens, so a refusal or a provider outage leaves nothing behind to clean up.
    """
    _require_host(
        actor, offering.pk, "Only this course's instructor or host may schedule a live class."
    )

    provider = LiveProvider.objects.select_related("tool").filter(key=provider_key).first()
    if provider is None:
        raise LiveRefused(
            f"'{provider_key}' is not a registered provider.",
            code="unknown_provider",
            remediation={"action": "register_provider"},
        )
    if not provider.is_available:
        raise LiveRefused(
            provider.unavailable_reason or "That provider is not available.",
            code="provider_unavailable",
            remediation={"action": "deploy_provider_tool"},
        )
    if not str(title).strip():
        raise LiveRefused("A live class needs a title.", code="title_required")
    if duration_minutes <= 0:
        raise LiveRefused("A live class must be longer than zero minutes.", code="duration_invalid")
    if starts_at < timezone.now() - timedelta(minutes=1):
        raise LiveRefused("A live class cannot start in the past.", code="starts_in_past")
    if LiveSession.objects.filter(
        course_offering=offering,
        status__in=[LiveSession.STATUS_SCHEDULED, LiveSession.STATUS_LIVE],
        starts_at__lt=starts_at + timedelta(minutes=duration_minutes),
        ends_at__gt=starts_at,
    ).exists():
        raise LiveRefused(
            "That overlaps another live class already scheduled for this course.",
            code="time_conflict",
            remediation={"action": "pick_another_time"},
        )

    ends_at = starts_at + timedelta(minutes=duration_minutes)
    session = LiveSession(
        course_offering=offering,
        provider=provider,
        deployment=_deployment_for(offering, provider),
        title=str(title).strip(),
        agenda=agenda or "",
        starts_at=starts_at,
        ends_at=ends_at,
        student_recording_access=student_recording_access,
        created_by=actor,
    )
    try:
        session.full_clean(exclude=["attendance_meeting", "calendar_event"])
    except ValidationError as exc:
        raise LiveRefused(
            "; ".join(" ".join(v) for v in exc.message_dict.values()),
            code="invalid_session",
        ) from exc

    try:
        handle = adapters.get_adapter(provider).create_meeting(session)
    except adapters.NotAuthorised as exc:
        raise LiveRefused(exc.detail, code=exc.code, remediation=exc.remediation) from exc
    except adapters.ProviderError as exc:
        raise LiveRefused(
            f"{provider.name} could not create the room: {exc.detail}",
            code=exc.code,
            remediation=exc.remediation,
        ) from exc

    with transaction.atomic():
        session.external_id = handle.external_id
        session.join_url = handle.join_url
        session.save()
        session.attendance_meeting = _open_the_register(session, actor)
        session.calendar_event = _post_to_calendar(session, actor)
        session.save(update_fields=["attendance_meeting", "calendar_event"])

    _audit(
        "live_session.scheduled",
        actor=actor,
        session=session,
        title=session.title,
        starts_at=session.starts_at.isoformat(),
    )
    return session


def _deployment_for(offering, provider: LiveProvider):
    """The deployment a launch for this session will resolve to."""
    if not provider.tool_id:
        return None
    return LtiDeployment.objects.filter(
        course_offering=offering,
        tool=provider.tool,
    ).first()


def _open_the_register(session: LiveSession, actor):
    """
    The :class:`~academic.models.AttendanceMeeting` this class is marked in.

    ``(offering, meeting_date)`` is unique, so two live classes on one day
    share a register rather than silently splitting the day's attendance
    across two meetings — which would make the day's roll-up wrong.
    """
    from academic.models.attendance import AttendanceMeeting

    meeting, _ = AttendanceMeeting.objects.get_or_create(
        offering=session.course_offering,
        meeting_date=session.starts_at.date(),
        defaults={
            "topic": session.title,
            "duration_minutes": session.duration_minutes,
            "created_by": actor,
        },
    )
    return meeting


def _post_to_calendar(session: LiveSession, actor):
    """A class nobody can find is not a class, so it lands on the calendar."""
    from academic.models.calendar import CalendarEvent

    return CalendarEvent.objects.create(
        course_offering=session.course_offering,
        tenant_wide=False,
        title=session.title,
        description=(session.agenda or "")
        + (f"\n\nJoin: {session.join_url}" if session.join_url else ""),
        event_type="class_session",
        start_datetime=session.starts_at,
        end_datetime=session.ends_at,
        created_by=actor,
    )


def cancel(*, actor, session: LiveSession, reason: str = "") -> LiveSession:
    """Cancel a scheduled class. Refuses once it has already started."""
    if session.status == LiveSession.STATUS_CANCELLED:
        raise LiveRefused("That class is already cancelled.", code="already_cancelled")
    if session.status == LiveSession.STATUS_ENDED:
        raise LiveRefused("That class has already ended; nothing to cancel.", code="already_ended")
    if session.status == LiveSession.STATUS_LIVE:
        raise LiveRefused(
            "That class is running. End it instead of cancelling it.",
            code="already_live",
            remediation={"action": "end_session"},
        )
    _require_host(
        actor,
        session.course_offering_id,
        "Only this course's instructor or host may cancel a live class.",
    )

    with transaction.atomic():
        session.status = LiveSession.STATUS_CANCELLED
        session.save(update_fields=["status", "updated_at"])
        if session.calendar_event_id:
            session.calendar_event.delete()

    if session.external_id:
        try:
            adapters.get_adapter(session.provider).close_meeting(
                adapters.MeetingHandle(external_id=session.external_id, join_url=session.join_url)
            )
        except adapters.ProviderError:
            # The class is cancelled locally either way, and telling the
            # vendor is best-effort. Not worth refusing a cancellation over:
            # the room is unreachable because nobody holds its link.
            pass
    _audit("live_session.cancelled", actor=actor, session=session, reason=reason)
    return session


def end_session(*, actor, session: LiveSession) -> LiveSession:
    """Close a class that has run, and let the recordings out."""
    if session.status not in (LiveSession.STATUS_LIVE, LiveSession.STATUS_SCHEDULED):
        raise LiveRefused(
            f"A {session.get_status_display().lower()} class cannot be ended.",
            code=f"already_{session.status}",
        )
    _require_host(
        actor,
        session.course_offering_id,
        "Only this course's instructor or host may end a live class.",
    )

    now = timezone.now()
    with transaction.atomic():
        session.status = LiveSession.STATUS_ENDED
        if session.ends_at > now:
            session.ends_at = now
        session.save(update_fields=["status", "ends_at", "updated_at"])
    _audit("live_session.ended", actor=actor, session=session)
    return session


# ---------------------------------------------------------------------------
# Joining
# ---------------------------------------------------------------------------


def can_join(actor, session: LiveSession) -> tuple[bool, str]:
    """
    May this person join, and if not, why.

    Checked *before* anything about the class is disclosed, so someone who is
    not on the roster learns that they are not on the roster and nothing else.
    """
    user = actor
    if user is None or not getattr(user, "is_active", False):
        return False, "Your account is not active."
    if session.status == LiveSession.STATUS_CANCELLED:
        return False, "This class was cancelled."
    if session.status == LiveSession.STATUS_ENDED:
        return False, "This class has ended. The recording may be available."

    offering = session.course_offering
    if user == offering.instructor:
        return True, ""
    if user.is_staff or _may_host(user, offering.pk):
        return True, ""
    if (
        offering.enrollments.filter(
            student=user,
            status__in=["active", "completed"],
        ).first()
        is None
    ):
        return False, "You are not enrolled in this course."
    return True, ""


def join(*, actor, session: LiveSession) -> dict:
    """
    The one-click join: a signed OIDC initiation the browser can follow.

    Returns the room url and the launch url. The SPA opens the launch url and
    the student lands in the room already authenticated — that is the whole of
    "SSO passthrough, no second login", and it reuses the same login
    initiation the tool-driven flow uses, so there is one implementation of
    the protocol rather than two that can drift.
    """
    ok, why = can_join(actor, session)
    if not ok:
        _audit("live_session.join_refused", actor=actor, session=session, detail=why)
        raise LiveForbidden(why, code="cannot_join")

    handle = adapters.MeetingHandle(external_id=session.external_id, join_url=session.join_url)
    room_url = adapters.get_adapter(session.provider).join_url(handle, actor)
    _audit("live_session.joined", actor=actor, session=session, via="lti_passthrough")
    return {
        "room_url": room_url,
        "launch_url": _build_login_initiation(actor, session),
    }


def _build_login_initiation(user, session: LiveSession) -> str:
    """
    A server-built OIDC login-initiation URL for this user and this session.

    Built server-side on purpose: the SPA never assembles the signed
    parameters, so a student cannot mint their own launch; and ``prompt=none``
    means the tool re-authenticates them silently instead of asking for a
    password they have already given us.
    """
    import urllib.parse

    deployment = session.deployment
    if deployment is None or user is None or not user.is_active:
        # No deployment means nothing to sign a launch with. The room url is
        # still the honest answer, and an un-signable "launch" would be worse
        # than no launch at all.
        return session.join_url or ""
    tool = deployment.tool
    state = Lti_oidc_state.new_token()
    nonce = Lti_oidc_state.new_token(24)
    Lti_oidc_state.objects.create(
        state=state, nonce=nonce, tool=tool, user=user, deployment=deployment
    )
    params = {
        "scope": "openid",
        "response_type": "id_token",
        "response_mode": "form_post",
        "prompt": "none",
        "client_id": tool.client_id,
        "redirect_uri": tool.deep_linking_url or tool.launch_url,
        "login_hint": str(user.pk),
        "lti_deployment_id": deployment.deployment_id,
        "state": state,
        "nonce": nonce,
    }
    return tool.oidc_initiation_url + "?" + urllib.parse.urlencode(params)


def record_launch_attendance(launch_record) -> LiveAttendance | None:
    """
    Turn an LTI launch into attendance.

    Called from the launch endpoint for *every* launch and answers "no" to
    the overwhelming majority — most launches are publishers and labs, not
    rooms. Matching is on the **deployment**, not the tool alone, so two
    providers sharing a tool cannot credit each other's roster.

    A repeated launch by the same person updates the existing row rather than
    creating a second one: re-joining after a dropped connection is still one
    person attending, and two register rows would double-count them.
    """
    if launch_record is None or launch_record.course_offering_id is None:
        return None
    deployment = LtiDeployment.objects.filter(
        course_offering=launch_record.course_offering,
        tool=launch_record.tool,
    ).first()
    if deployment is None:
        return None
    session = (
        LiveSession.objects.select_related(
            "course_offering",
            "provider",
            "deployment",
        )
        .filter(
            deployment=deployment,
            status__in=[LiveSession.STATUS_SCHEDULED, LiveSession.STATUS_LIVE],
        )
        .order_by("starts_at")
        .first()
    )
    if session is None:
        return None

    user = launch_record.user
    if user is None or not user.is_active:
        return None

    roles = [str(role) for role in (launch_record.lti_roles or [])]
    is_host = (
        any(
            role.endswith(
                ("#Instructor", "#Administrator", "#ContentDeveloper", "#TeachingAssistant")
            )
            for role in roles
        )
        or user == session.course_offering.instructor
    )

    enrollment = None
    if not is_host:
        enrollment = session.course_offering.enrollments.filter(
            student=user,
            status__in=["active", "completed"],
        ).first()
        if enrollment is None:
            # A launch we can see but cannot place. Refusing here is the
            # point: attendance is evidence about a known person, and a
            # stranger's launch is not evidence about anybody's roster.
            return None

    now = timezone.now()
    row, created = LiveAttendance.objects.get_or_create(
        session=session,
        user=user,
        defaults={
            "enrollment": enrollment,
            "launch": launch_record,
            "is_host": is_host,
            "first_joined_at": now,
            "last_joined_at": now,
        },
    )
    if not created:
        row.last_joined_at = now
        row.join_count += 1
        if row.launch_id is None:
            row.launch = launch_record
        row.save(update_fields=["last_joined_at", "join_count", "launch"])

    _mark_the_register(row)
    return row


def _mark_the_register(row: LiveAttendance) -> None:
    """
    Mirror the launch into the attendance record the register already uses.

    Inside the first ten minutes counts as late, after that as present.
    """
    from academic.models.attendance import AttendanceRecord

    session = row.session
    meeting = session.attendance_meeting
    if meeting is None or row.enrollment_id is None:
        return
    status = (
        "late" if row.first_joined_at > session.starts_at + timedelta(minutes=10) else "present"
    )
    AttendanceRecord.objects.update_or_create(
        meeting=meeting,
        enrollment_id=row.enrollment_id,
        defaults={"status": status, "reason": "Joined the live class"},
    )


# ---------------------------------------------------------------------------
# Attendance
# ---------------------------------------------------------------------------


def attendance(*, actor, session: LiveSession) -> dict:
    """The register for one session, including who never showed."""
    if not _may_read_register(actor, session):
        _audit("live_session.register_refused", actor=actor, session=session)
        raise LiveForbidden("Only this course's staff may read a live class register.")
    rows = LiveAttendance.objects.select_related("user").filter(session=session)
    attended = {r.enrollment_id for r in rows if r.enrollment_id}
    absent = [
        {
            "enrollment": enrollment.pk,
            "student": _full_name(enrollment.student),
            "status": "absent",
        }
        for enrollment in session.course_offering.enrollments.filter(
            status__in=["active", "completed"],
        ).select_related("student")
        if enrollment.pk not in attended
    ]
    return {
        "session": session.pk,
        "starts_at": session.starts_at.isoformat(),
        "ends_at": session.ends_at.isoformat(),
        "attended": [
            {
                "user": row.user_id,
                "student": _full_name(row.user),
                "enrollment": row.enrollment_id,
                "is_host": row.is_host,
                "join_count": row.join_count,
                "minutes_attended": row.minutes_attended,
                "first_joined_at": row.first_joined_at.isoformat(),
                "last_joined_at": row.last_joined_at.isoformat(),
                "from_launch": row.launch_id is not None,
            }
            for row in rows
        ],
        "absent": absent,
        "counts": {"attended": len(attended), "absent": len(absent)},
    }


# ---------------------------------------------------------------------------
# Recordings
# ---------------------------------------------------------------------------


def add_recording(
    *,
    actor,
    session: LiveSession,
    title: str = "",
    provider_recording_id: str = "",
    file=None,
    duration_seconds: int = 0,
    available_at=None,
    state: str = LiveRecording.READY,
) -> LiveRecording:
    """Attach a recording to a session — fetched from the provider or uploaded."""
    if session.status == LiveSession.STATUS_CANCELLED:
        raise LiveRefused("That class was cancelled.", code="cancelled")
    _require_host(
        actor,
        session.course_offering_id,
        "Only this course's instructor or host may attach a recording.",
    )

    recording = LiveRecording.objects.create(
        session=session,
        title=title or f"{session.title} — recording",
        file=file,
        provider_recording_id=provider_recording_id,
        duration_seconds=duration_seconds,
        size_bytes=getattr(file, "size", 0) or 0,
        mime_type=getattr(file, "content_type", "") or "video/mp4",
        state=state,
        available_at=available_at or timezone.now(),
        uploaded_by=actor,
    )
    _audit(
        "live_session.recording_added",
        actor=actor,
        session=session,
        recording=recording.pk,
        state=state,
    )
    return recording


def can_play(actor, recording: LiveRecording) -> tuple[bool, str]:
    """
    May this person play this recording? Checked on **every read**.

    Three conditions, all necessary: the recording is playable, the class is
    over, and — for a student — the instructor released it. Never baked into
    a URL, because a URL that grants playback is a URL that gets shared.
    """
    user = actor
    if user is None or not getattr(user, "is_active", False):
        return False, "Sign in to watch this recording."
    session = recording.session
    if not recording.is_playable:
        return False, "This recording is not ready to play yet."
    if (
        user.is_staff
        or user == session.course_offering.instructor
        or _may_host(user, session.course_offering_id)
    ):
        return True, ""
    if session.status != LiveSession.STATUS_ENDED:
        return False, "The recording is not available until the class has ended."
    if not session.student_recording_access:
        return False, "The instructor has not released this recording to students."
    if not session.course_offering.enrollments.filter(
        student=user,
        status__in=["active", "completed"],
    ).exists():
        return False, "You are not enrolled in this course."
    return True, ""


def recordings(*, actor, session: LiveSession) -> list[dict]:
    """
    The recordings for a session, as this person is allowed to see them.

    A recording this person may not play is **absent**, not present-but-
    refused: a student's list of what their class produced should not contain
    an item they will be told they cannot open.
    """
    _require(actor, Permission.COURSE_VIEW, "You may not list recordings.")
    out = []
    for recording in LiveRecording.objects.filter(session=session):
        if not can_play(actor, recording)[0]:
            continue
        out.append(
            {
                "id": recording.pk,
                "title": recording.title,
                "duration_seconds": recording.duration_seconds,
                "size_bytes": recording.size_bytes,
                "mime_type": recording.mime_type,
                "state": recording.state,
                "is_playable": recording.is_playable,
                "available_at": (
                    recording.available_at.isoformat() if recording.available_at else None
                ),
                "can_play": True,
                "download_url": (
                    f"/api/live-sessions/{session.pk}/recordings/{recording.pk}/download/"
                ),
            }
        )
    return out


# ---------------------------------------------------------------------------
# Serialisation
# ---------------------------------------------------------------------------


def session_view(session: LiveSession) -> dict:
    """What a page needs to draw one session."""
    return {
        "id": session.pk,
        "course_offering": session.course_offering_id,
        "course": getattr(session.course_offering.course, "title", ""),
        "course_code": getattr(session.course_offering.course, "code", ""),
        "provider": session.provider.key,
        "provider_name": session.provider.name,
        "title": session.title,
        "agenda": session.agenda,
        "starts_at": session.starts_at.isoformat(),
        "ends_at": session.ends_at.isoformat(),
        "duration_minutes": session.duration_minutes,
        "status": session.status,
        "status_display": session.get_status_display(),
        "join_url": session.join_url,
        "is_open": session.is_open,
        "created_by": _full_name(session.created_by) if session.created_by_id else "",
        "student_recording_access": session.student_recording_access,
        "recording_count": session.recordings.count(),
        "attendance_count": session.attendance.count(),
    }
