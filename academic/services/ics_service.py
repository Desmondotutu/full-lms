"""
ICS (iCalendar) feed generator — calendar share & external subscribe
(Blackboard parity rows #6–7).

Produces an RFC 5545-compliant VCALENDAR document from CalendarEvent
rows (the model already exposes to_ical_dict with uid/summary/description/
start/end/all_day/rrule). Feeds are token-authenticated: the URL
/api/calendar-feed.ics?token=<CalendarFeedToken.token> works from any
external calendar client without a session cookie.
"""
import secrets
from datetime import timedelta, timezone as dt_timezone
from urllib.parse import quote

from django.utils import timezone


def generate_token() -> str:
    return secrets.token_urlsafe(24)


def _ics_escape(text: str) -> str:
    return (
        (text or "")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\n", "\\n")
    )


def _ics_dt(dt) -> str:
    """UTC basic-format timestamp (RFC 5545 DATE-TIME)."""
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt)
    return timezone.localtime(dt, dt_timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def build_ics(events: list, calendar_name: str = "AviatoLMS Calendar") -> str:
    """
    Render a VCALENDAR string for the given events (dicts from
    CalendarEvent.to_ical_dict()).
    """
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//AviatoLMS//Calendar Feed//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_ics_escape(calendar_name)}",
    ]
    now = _ics_dt(timezone.now())
    for ev in events:
        start = ev.get("start")
        end = ev.get("end") or (start + timedelta(hours=1) if start else None)
        if start is None:
            continue
        lines += [
            "BEGIN:VEVENT",
            f"UID:{_ics_escape(str(ev.get('uid', '')))}",
            f"DTSTAMP:{now}",
            f"DTSTART:{_ics_dt(start)}",
        ]
        if end:
            lines.append(f"DTEND:{_ics_dt(end)}")
        lines.append(f"SUMMARY:{_ics_escape(str(ev.get('summary', '')))}")
        if ev.get("description"):
            lines.append(
                f"DESCRIPTION:{_ics_escape(str(ev['description']))}"
            )
        rrule = ev.get("rrule")
        if rrule:
            lines.append(f"RRULE:{_ics_escape(str(rrule))}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def feed_url(request, token: str) -> str:
    """Absolute feed URL for a token, derived from the current request."""
    scheme = "https" if request.is_secure() else "http"
    host = request.get_host()
    return f"{scheme}://{host}/api/calendar-feed.ics?token={quote(token)}"
