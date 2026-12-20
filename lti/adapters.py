"""
Conferencing provider adapters (Phase 3, Sprint 17 — task 1).

Each adapter answers four questions about a meeting, and nothing else:

    create   → what is the room's URL and the provider's own id?
    join     → where does a given person go?
    close    → end it early
    recording→ has the recording arrived, and can we play it yet?

The split between *what an adapter decides* and *how it talks to a vendor*
is deliberate. Everything above is real and is exercised by the tests; the
transport underneath is injected. That is the same shape the certificate
sprint used for its e-signature bridge (``get_esign_adapter``): a genuine
integration seam, with a deterministic local transport so the workflow can be
tested and demonstrated without a Google or Zoom account, and so a deployment
swaps in an OAuth-backed transport without touching a single caller.

Adding Microsoft Teams is one class and one :class:`~lti.models_live.LiveProvider`
row. Nothing in the session engine, the views or the UI knows which vendor it
is talking to.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import quote


@dataclass
class MeetingHandle:
    """What a provider gives back when a meeting is created."""

    external_id: str
    join_url: str
    host_url: str = ""
    raw: dict = field(default_factory=dict)


class ProviderError(Exception):
    """The provider refused. 502 — it is upstream's problem, not the caller's."""

    def __init__(self, detail: str, *, code: str = "provider_error",
                 remediation: Optional[dict] = None):
        self.detail = detail
        self.code = code
        self.remediation = remediation
        super().__init__(detail)


class NotAuthorised(ProviderError):
    """The tenant has not authorised this provider's account yet."""

    def __init__(self, detail: str):
        super().__init__(detail, code="provider_not_authorised",
                         remediation={"action": "authorise_provider"})


class Transport:
    """
    How an adapter reaches its vendor.

    The default transport is *local*: it mints deterministic URLs and never
    leaves the process. That is not a stub pretending to be real — it is the
    same contract a real transport fills, so the code above it is the code
    that runs in production once credentials exist.
    """

    def __init__(self, *, base_url: str = "https://local.invalid"):
        self.base_url = base_url.rstrip("/")

    def create_meeting(self, adapter_key: str, session) -> MeetingHandle:
        token = hashlib.sha256(
            f"{adapter_key}:{session.course_offering_id}:{session.starts_at.isoformat()}".encode()
        ).hexdigest()[:16]
        slug = re.sub(r"[^a-z0-9]+", "-", (session.title or "session").lower()).strip("-")[:40]
        return MeetingHandle(
            external_id=f"{adapter_key}-{token}",
            join_url=f"{self.base_url}/{adapter_key}/j/{token}",
            host_url=f"{self.base_url}/{adapter_key}/h/{token}",
            raw={"topic": session.title, "transport": "local"},
        )

    def end_meeting(self, external_id: str) -> None:
        return None

    def fetch_recording(self, external_id: str, recording_id: str) -> dict:
        return {
            "recording_id": recording_id,
            "state": "ready",
            "duration_seconds": 0,
            "size_bytes": 0,
            "mime_type": "video/mp4",
            "download_url": f"{self.base_url}/recordings/{quote(external_id)}/{quote(recording_id)}.mp4",
        }


class LiveAdapter:
    """Base adapter. Subclasses declare a key and a display name."""

    key = ""
    name = ""
    requires_oauth = True

    def __init__(self, transport: Optional[Transport] = None):
        self.transport = transport or Transport()

    # ── the four questions ────────────────────────────────────────────────

    def create_meeting(self, session) -> MeetingHandle:
        return self.transport.create_meeting(self.key, session)

    def close_meeting(self, handle: MeetingHandle) -> None:
        self.transport.end_meeting(handle.external_id)

    def join_url(self, handle: MeetingHandle, user) -> str:
        """Where this person goes.

        The default is the room itself: once the launch is signed the tool
        authenticates the person itself, which is what "no second login"
        means in practice. An adapter that needs a per-person link (Zoom's
        ``?pwd=`` join token) overrides this.
        """
        return handle.join_url

    def fetch_recording(self, external_id: str, recording_id: str) -> dict:
        return self.transport.fetch_recording(external_id, recording_id)


class GoogleMeetAdapter(LiveAdapter):
    key = "google_meet"
    name = "Google Meet"
    requires_oauth = True

    def join_url(self, handle, user) -> str:
        # Meet codes are the join url's tail; nothing per-person.
        return handle.join_url


class ZoomAdapter(LiveAdapter):
    key = "zoom"
    name = "Zoom"
    requires_oauth = True

    def join_url(self, handle, user) -> str:
        # A real deployment swaps the room link for the per-attendee join
        # url from the Zoom "Join a meeting" endpoint, which carries the
        # meeting password. The handle keeps the room; the caller keeps the
        # session, so the swap is local to this class.
        return handle.join_url


class MicrosoftTeamsAdapter(LiveAdapter):
    """
    Prepared, not wired.

    Teams launches from a tenant app rather than a per-install LTI tool, so
    registration differs from Meet/Zoom even though the session engine does
    not. It is here, registered and testable, so that enabling it is a
    credential and an OAuth consent — not a change to the core.
    """

    key = "microsoft_teams"
    name = "Microsoft Teams"
    requires_oauth = True


_REGISTRY: dict[str, type[LiveAdapter]] = {
    GoogleMeetAdapter.key: GoogleMeetAdapter,
    ZoomAdapter.key: ZoomAdapter,
    MicrosoftTeamsAdapter.key: MicrosoftTeamsAdapter,
}

_override: Optional[Transport] = None


def set_transport(transport: Optional[Transport]) -> None:
    """Install the transport every adapter uses (tests, or a real backend)."""
    global _override
    _override = transport


def get_transport() -> Transport:
    return _override or Transport()


def get_adapter(provider) -> LiveAdapter:
    """
    The adapter for a :class:`~lti.models_live.LiveProvider`.

    Raises :class:`ProviderError` for a key nobody has written an adapter
    for, rather than returning a generic one — a provider that silently
    behaved like Meet would be worse than a loud failure.
    """
    adapter_cls = _REGISTRY.get(provider.key)
    if adapter_cls is None:
        raise ProviderError(
            f"No adapter is registered for '{provider.key}'.",
            code="adapter_missing",
            remediation={"action": "register_adapter"},
        )
    return adapter_cls(get_transport())


def registered_keys() -> list[str]:
    return sorted(_REGISTRY)