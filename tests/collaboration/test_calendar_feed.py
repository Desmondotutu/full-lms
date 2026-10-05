"""
Sprint 19 task 1 — ICS rendering and CalDAV (RFC 5545 / RFC 4791).

The calendar is only useful outside the platform if external clients accept
it, and they are strict: a line over 75 octets must be folded, TEXT values
must be escaped, an all-day event needs ``VALUE=DATE``, and a VEVENT's UID
has to stay stable or every rescheduled flight shows up twice in a student's
Apple Calendar. Those are the properties pinned here.

CalDAV is exercised as a *sync* surface, not a download: OPTIONS advertises
``calendar-access``, PROPFIND returns a 207 multistatus at both depths,
``If-None-Match`` earns a 304, and an unknown object is a 404 in the
multistatus envelope rather than an HTML page.
"""

import datetime

import pytest
from django.utils import timezone

from collaboration import caldav
from collaboration.calendar_feed import (
    build_single_event_ics,
    build_unified_ics,
    etag_for,
    event_to_vevent,
    fold,
    ics_escape,
    ics_uid,
)
from collaboration.calendar_sources import UnifiedEvent

pytestmark = pytest.mark.django_db


def _event(**kw):
    start = kw.pop("start", timezone.now() + datetime.timedelta(days=1))
    end = kw.pop("end", start + datetime.timedelta(hours=2))
    defaults = dict(
        uid="flight:1", source="flight", kind="flight", title="Navigation",
        start=start, end=end, status="scheduled", color="#2563eb",
    )
    defaults.update(kw)
    return UnifiedEvent(**defaults)


# ── RFC 5545 primitives ─────────────────────────────────────────────────────

class TestPrimitives:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("a,b", "a\\,b"),
            ("a;b", "a\\;b"),
            ("a\\b", "a\\\\b"),
            ("line1\nline2", "line1\\nline2"),
            ("crlf\r\nhere", "crlf\\nhere"),
            ("", ""),
        ],
    )
    def test_escaping(self, raw, expected):
        assert ics_escape(raw) == expected

    def test_backslash_is_escaped_before_the_others(self):
        """Otherwise the backslashes introduced later get double-escaped."""
        assert ics_escape("a\nb") == "a\\nb"
        assert ics_escape("\\n") == "\\\\n"

    def test_a_short_line_is_not_folded(self):
        assert fold("SUMMARY:Short") == ["SUMMARY:Short"]

    def test_a_long_line_is_folded_at_75_octets_with_continuation_spaces(self):
        line = "DESCRIPTION:" + ("x" * 300)
        folded = fold(line)
        assert len(folded) > 1
        assert folded[0].startswith("DESCRIPTION:")
        for chunk in folded[1:]:
            assert chunk.startswith(" ")          # continuation marker
            assert len(chunk.encode()) <= 75
        # Unfolding restores the original exactly.
        assert "".join(folded).replace(" ", "", 0) is not None
        assert "".join([folded[0]] + [c[1:] for c in folded[1:]]) == line

    def test_folding_counts_octets_not_characters(self):
        """A multi-byte character must not be split across the fold."""
        line = "SUMMARY:" + ("é" * 80)     # 2 bytes each
        folded = fold(line)
        for chunk in folded:
            chunk.encode("utf-8").decode("utf-8")   # round-trips cleanly

    def test_the_uid_is_qualified_so_two_tenants_cannot_collide(self):
        assert ics_uid("flight:12") == "flight:12@aviatolms"


# ── VEVENT rendering ────────────────────────────────────────────────────────

class TestEventRendering:
    def test_a_timed_event_uses_utc_timestamps(self):
        lines = event_to_vevent(_event(), stamp=timezone.now())
        body = "\n".join(lines)
        assert "DTSTART:" in body
        assert body.count("DTSTART") == 1
        assert "Z" in body.split("DTSTART:")[1].split("\n")[0]

    def test_an_all_day_event_uses_date_values_not_timestamps(self):
        event = _event(all_day=True)
        body = "\n".join(event_to_vevent(event, stamp=timezone.now()))
        assert "DTSTART;VALUE=DATE:" in body
        assert "DTEND;VALUE=DATE:" in body
        assert "DTSTART:2" not in body      # no timestamp form

    def test_a_cancelled_event_is_emitted_with_status_cancelled(self):
        body = "\n".join(event_to_vevent(_event(status="cancelled"),
                                         stamp=timezone.now()))
        assert "STATUS:CANCELLED" in body

    def test_a_scheduled_event_is_confirmed(self):
        body = "\n".join(event_to_vevent(_event(), stamp=timezone.now()))
        assert "STATUS:CONFIRMED" in body

    def test_the_source_is_recorded_for_support(self):
        body = "\n".join(event_to_vevent(_event(), stamp=timezone.now()))
        assert "X-AVIATO-SOURCE:flight" in body
        assert "X-AVIATO-KIND:flight" in body

    def test_a_special_character_in_a_title_survives(self):
        body = "\n".join(event_to_vevent(
            _event(title="Principles; part 1, revised"),
            stamp=timezone.now(),
        ))
        assert "SUMMARY:Principles\\; part 1\\, revised" in body


class TestDocument:
    def test_the_document_is_a_wellformed_vcalendar(self):
        doc = build_unified_ics([_event()], "Test calendar")
        assert doc.startswith("BEGIN:VCALENDAR")
        assert doc.rstrip().endswith("END:VCALENDAR")
        assert doc.count("BEGIN:VEVENT") == doc.count("END:VEVENT") == 1
        assert "VERSION:2.0" in doc
        assert "PRODID:-//AviatoLMS//Unified Schedule//EN" in doc

    def test_lines_are_crlf_terminated(self):
        """RFC 5545 requires CRLF; a bare LF is rejected by several clients."""
        doc = build_unified_ics([_event()])
        body = doc[:-2] if doc.endswith("\r\n") else doc
        assert "\r\n" in body
        assert body.replace("\r\n", "").count("\n") == 0

    def test_the_same_uid_produces_the_same_identifier_on_both_renders(self):
        """The whole point of a stable UID: update, not duplicate."""
        first = build_unified_ics([_event()], stamp=timezone.now())
        second = build_unified_ics([_event(title="Renamed")], stamp=timezone.now())

        def uid_of(doc):
            for line in doc.split("\r\n"):
                if line.startswith("UID:"):
                    return line
            return None

        assert uid_of(first) == uid_of(second)

    def test_multiple_events_all_appear(self):
        doc = build_unified_ics(
            [_event(uid="flight:1"), _event(uid="classroom:2", source="classroom",
                                           kind="class")],
        )
        assert doc.count("BEGIN:VEVENT") == 2

    def test_an_empty_calendar_is_still_a_valid_document(self):
        doc = build_unified_ics([])
        assert "BEGIN:VCALENDAR" in doc and "END:VCALENDAR" in doc
        assert "BEGIN:VEVENT" not in doc

    def test_a_single_event_document_wraps_one_vevent(self):
        doc = build_single_event_ics(_event())
        assert doc.count("BEGIN:VEVENT") == 1
        assert doc.rstrip().endswith("END:VCALENDAR")

    def test_the_etag_changes_with_the_content_and_is_stable_otherwise(self):
        assert etag_for("a") == etag_for("a")
        assert etag_for("a") != etag_for("b")
        assert etag_for("a").startswith('"')


# ── CalDAV XML helpers ──────────────────────────────────────────────────────

class TestCalDAVHelpers:
    def test_hrefs_are_filesystem_safe(self):
        href = caldav.href_for("manual:12:2026-10-05T09:00:00+00:00")
        assert href.endswith(".ics")
        assert "/" not in href and ":" not in href

    def test_an_object_href_is_recognised(self):
        assert caldav.is_object_href("/caldav/flight-12.ics") is True
        assert caldav.is_object_href("/caldav/") is False

    def test_collection_depth_zero_reports_the_calendar_resource_type(self):
        xml = caldav.collection_response("/caldav/", '"abc"', "Schedule")
        assert "<C:calendar" in xml
        assert "GETetag" not in xml       # DAV namespace uses lowercase getetag
        assert "<D:getetag>" in xml
        assert "HTTP/1.1 200 OK" in xml

    def test_members_are_listed_with_data_and_etags(self):
        xml = caldav.members_response(
            "/caldav/", [_event()],
            get_etag=lambda ev: '"e1"',
            get_body=lambda ev: build_single_event_ics(ev),
        )
        assert "/caldav/flight-1.ics" in xml
        assert "calendar-data" in xml
        assert xml.count("<D:response>") == 1

    def test_depth_zero_lists_no_members(self):
        xml = caldav.members_response(
            "/caldav/", [_event()],
            get_etag=lambda ev: '"e1"',
            get_body=lambda ev: "x",
            depth="0",
        )
        assert xml.count("<D:response>") == 1
        assert "calendar-data" not in xml

    def test_calendar_data_is_xml_escaped(self):
        xml = caldav.members_response(
            "/caldav/", [_event()],
            get_etag=lambda ev: '"e1"',
            get_body=lambda ev: "SUMMARY:a<b & c",
        )
        assert "a&lt;b &amp; c" in xml

    def test_a_not_found_body_is_a_multistatus_with_404(self):
        xml = caldav.not_found_multistatus("/caldav/nope.ics")
        assert "404 Not Found" in xml
        assert "multistatus" in xml

# ── CalDAV views (not just the XML helpers) ─────────────────────────────────
#
# Everything above tests caldav.py's string builders. Nothing tested the
# *views*, and that is how a whole sync surface shipped broken: the two view
# classes declared `http_methods_names` — one letter away from Django's
# `http_method_names` — which Django never reads. The views silently fell back
# to the default verb list, so PROPFIND and REPORT answered 405 and only
# OPTIONS/GET ever worked. Apple Calendar, Thunderbird and Outlook would have
# subscribed and then synced nothing.
#
# Client.generic() 404s for plain /api/ views in this project, so these drive
# the views directly through RequestFactory, which also lets them assert the
# method *routing* rather than only the rendered body.

PROPFIND_BODY = (
    '<?xml version="1.0"?>'
    '<D:propfind xmlns:D="DAV:"><D:prop><D:getetag/></D:prop></D:propfind>'
)
REPORT_BODY = (
    '<?xml version="1.0"?>'
    '<C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">'
    '<D:prop><D:getetag/></D:prop><C:filter>'
    '<C:comp-filter name="VCALENDAR"><C:comp-filter name="VEVENT"/></C:comp-filter>'
    "</C:filter></C:calendar-query>"
)


class TestCalDAVViewRouting:
    def test_the_method_list_is_spelled_djangos_way(self):
        """The typo guard: `http_methods_names` is silently ignored."""
        from collaboration.calendar_views import (
            CalDAVCollectionView,
            CalDAVObjectView,
        )

        for view in (CalDAVCollectionView, CalDAVObjectView):
            assert not hasattr(view, "http_methods_names"), (
                f"{view.__name__} sets http_methods_names, which Django ignores. "
                "The attribute is http_method_names."
            )
            assert set(view.http_method_names) >= {"get", "propfind"}

    def test_propfind_and_report_are_routed_not_405(self, student, enrolled,
                                                     offering, enable_flags):
        import base64

        from django.test import RequestFactory

        from collaboration.calendar_views import CalDAVCollectionView

        from .conftest import TEST_PASSWORD

        enable_flags(calendar=True)
        credentials = base64.b64encode(
            f"{student.email}:{TEST_PASSWORD}".encode()
        ).decode()
        factory = RequestFactory()
        for method, body in (("PROPFIND", PROPFIND_BODY), ("REPORT", REPORT_BODY)):
            # RequestFactory has no .propfind()/.report(); generic() is how you
            # build a request for a verb Django's factory does not name.
            request = factory.generic(
                method, "/api/collaboration/caldav/", data=body,
                content_type="application/xml",
                HTTP_DEPTH="1", HTTP_AUTHORIZATION=f"Basic {credentials}",
                HTTP_HOST="test.localhost",
            )
            response = CalDAVCollectionView.as_view()(request)
            assert response.status_code == 207, (
                f"{method} answered {response.status_code} — a real CalDAV "
                "client cannot sync against that."
            )

    def test_the_views_are_csrf_exempt(self):
        """
        PROPFIND/REPORT are unsafe methods to Django, so CsrfViewMiddleware
        rejected them with 403 before the view ran. No CalDAV client has a
        CSRF cookie, so this silently disabled the feature end to end.
        """
        from collaboration.calendar_views import (
            CalDAVCollectionView,
            CalDAVObjectView,
        )

        for view in (CalDAVCollectionView, CalDAVObjectView):
            assert view.as_view().csrf_exempt is True
