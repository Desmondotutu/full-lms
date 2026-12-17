"""
Unified calendar — CalDAV (RFC 4791) subset (Phase 4 Sprint 19, task 1).

Apple Calendar, Thunderbird and Outlook subscribe to a CalDAV collection
rather than an ``.ics`` attachment. The difference matters: an ``.ics`` file
is a snapshot the user re-imports, while CalDAV is a *sync* surface the
client queries with PROPFIND/REPORT and re-fetches by ETag. Without it, "add
external calendar" is a download step and the unified schedule goes stale the
moment it is fetched.

Implemented: the collection and object resources, OPTIONS with the
``calendar-access`` DAV header, PROPFIND (Depth 0/1), REPORT
``calendar-query``, GET on an object, and conditional GET via ``If-None-Match``.
Not implemented, deliberately: scheduling (POST/PUT/FREEBUSY/attendees) —
this is a read-only calendar, and advertising ``calendar-auto-schedule``
would invite clients to write into tables this sprint does not own.

XML is built by hand rather than with a serialiser because these are small,
fixed documents and a full DOM layer would be more code than the payloads.
Values are escaped through :func:`xml_escape`.
"""

from __future__ import annotations

from xml.sax.saxutils import escape as xml_escape  # noqa: F401  (re-exported)

DAV_NS = "DAV:"
CALDAV_NS = "urn:ietf:params:xml:ns:caldav"
ICAL_NS = "http://apple.com/ns/ical/"

#: What this server supports. Advertising more than it implements is how a
#: client ends up erroring on a method it was told was fine.
DAV_COMPLIANCE = "1, 3, calendar-access, extended-mkcol"

MULTISTATUS_CONTENT_TYPE = 'application/xml; charset="utf-8"'


def _etag_quote(value: str) -> str:
    return xml_escape(value or "", {'"': "&quot;"})


def href_for(uid: str) -> str:
    """Collection-relative href for an event uid (``flight:12`` → ``flight-12.ics``)."""
    safe = uid.replace("/", "-").replace(":", "-")
    return f"{safe}.ics"


def is_object_href(href: str) -> bool:
    """
    True when ``href`` names an event rather than the collection itself.

    There is deliberately no ``uid_from_href``: recovering the uid by
    un-munging the leaf is lossy (a recurring event's uid already contains
    colons and dashes), and a wrong answer here is a 404 on a perfectly valid
    client GET. Callers match ``href_for(ev.uid)`` against the leaf instead,
    which needs no reverse transform and cannot disagree.
    """
    leaf = (href or "").rstrip("/").rsplit("/", 1)[-1]
    return leaf.endswith(".ics")


def collection_response(request_url: str, etag: str, display_name: str) -> str:
    """207 body for ``PROPFIND`` with ``Depth: 0`` on the collection."""
    return f"""<?xml version="1.0" encoding="utf-8"?>
<D:multistatus xmlns:D="DAV:">
  <D:response>
    <D:href>{xml_escape(request_url)}</D:href>
    <D:propstat>
      <D:prop>
        <D:resourcetype><D:collection/><C:calendar xmlns:C="{CALDAV_NS}"/></D:resourcetype>
        <D:displayname>{xml_escape(display_name)}</D:displayname>
        <D:getetag>{_etag_quote(etag)}</D:getetag>
        <C:supported-calendar-component-set xmlns:C="{CALDAV_NS}">
          <C:comp name="VEVENT"/>
        </C:supported-calendar-component-set>
      </D:prop>
      <D:status>HTTP/1.1 200 OK</D:status>
    </D:propstat>
  </D:response>
</D:multistatus>
"""


def members_response(
    collection_url: str,
    members,
    *,
    get_etag,
    get_body,
    depth: str = "1",
) -> str:
    """
    207 body listing the collection's events.

    ``depth='1'` includes the collection's own properties (what every real
    client asks for); ``'0'`` returns only the collection.
    """
    parts = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<D:multistatus xmlns:D="DAV:" xmlns:C="{}" xmlns:CS="{}" ' 'xmlns:I="{}">'.format(
            CALDAV_NS, "http://calendarserver.org/ns/", ICAL_NS
        ),
    ]

    if depth == "0":
        parts.append(
            "  <D:response>\n"
            f"    <D:href>{xml_escape(collection_url)}</D:href>\n"
            "    <D:propstat><D:prop><D:resourcetype><D:collection/>"
            f'<C:calendar xmlns:C="{CALDAV_NS}"/></D:resourcetype>'
            "<D:displayname>Unified schedule</D:displayname>"
            "</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat>\n"
            "  </D:response>"
        )
        parts.append("</D:multistatus>")
        return "\n".join(parts) + "\n"

    for ev in members:
        href = collection_url.rstrip("/") + "/" + href_for(ev.uid)
        parts.append(
            "  <D:response>\n"
            f"    <D:href>{xml_escape(href)}</D:href>\n"
            "    <D:propstat><D:prop>\n"
            "      <D:resourcetype/>\n"
            "      <D:getetag>" + _etag_quote(get_etag(ev)) + "</D:getetag>\n"
            "      <C:calendar-data>" + xml_escape(get_body(ev)) + "</C:calendar-data>\n"
            "    </D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat>\n"
            "  </D:response>"
        )
    parts.append("</D:multistatus>")
    return "\n".join(parts) + "\n"


def object_response(request_url: str, body: str, etag: str) -> str:
    """207 body for ``PROPFIND`` on a single event resource."""
    return f"""<?xml version="1.0" encoding="utf-8"?>
<D:multistatus xmlns:D="DAV:" xmlns:C="{CALDAV_NS}">
  <D:response>
    <D:href>{xml_escape(request_url)}</D:href>
    <D:propstat>
      <D:prop>
        <D:resourcetype/>
        <D:getetag>{_etag_quote(etag)}</D:getetag>
        <C:calendar-data>{xml_escape(body)}</C:calendar-data>
      </D:prop>
      <D:status>HTTP/1.1 200 OK</D:status>
    </D:propstat>
  </D:response>
</D:multistatus>
"""


def not_found_multistatus(href: str) -> str:
    """404 in the multistatus envelope, which is what CalDAV clients parse."""
    return f"""<?xml version="1.0" encoding="utf-8"?>
<D:multistatus xmlns:D="DAV:">
  <D:response>
    <D:href>{xml_escape(href)}</D:href>
    <D:status>HTTP/1.1 404 Not Found</D:status>
  </D:response>
</D:multistatus>
"""
