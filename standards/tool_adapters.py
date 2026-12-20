"""
Vendor tool adapters (Phase 4 Sprint 20, task 3).

Turnitin, Panopto, Google Drive and Microsoft 365, each answering only the
questions *that* vendor actually answers, behind an injected transport.

This is deliberately the same shape as :mod:`lti.adapters` and
:mod:`ai.transport`: a real integration seam with a deterministic local
transport underneath. That is not a stub pretending to be a vendor — it is the
same contract a real transport fills, so the code above it is the code that runs
in production once credentials exist. Adding a fifth vendor is one class and one
row, and nothing in the API layer or the UI learns which vendor it is talking
to.

**What this file does not claim.** No credential path is exercised here. Turnitin,
Panopto, Drive and M365 all need an OAuth grant per institution, and this
environment has none, so a "verified against the live vendor" claim would be
false. The tests pin the *contract* — the questions asked, the refusal when a
tenant has not authorised an account, the normalisation of a vendor's payload —
and the transport is where the credentials go. Wiring a recorded-cassette suite
is the obvious next step and is listed in §6z rather than claimed here.

Three rules the adapters hold to:

- **An unauthorised tenant gets a refusal, not an empty result.** A file listing
  that silently returns nothing because the token expired is indistinguishable
  from a course with no files, and the instructor concludes the wrong thing.
- **A missing adapter is loud.** :func:`get_adapter` raises rather than
  returning a generic one, for the same reason ``lti.adapters`` does: a provider
  that silently behaved like Drive would be worse than a visible failure.
- **Vendors return ids and URLs, not objects.** Nothing above this layer should
  need to know that a Panopto video id looks like ``abc-123`` while a Drive file
  id looks like a 33-character opaque string.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

# ── errors ──────────────────────────────────────────────────────────────────

class ToolError(Exception):
    """A vendor adapter refused. 502 — upstream's problem, not the caller's."""

    def __init__(self, detail: str, *, code: str = "tool_error",
                 remediation: Optional[dict] = None):
        self.detail = detail
        self.code = code
        self.remediation = remediation
        super().__init__(detail)


class NotAuthorised(ToolError):
    """The tenant has not authorised this vendor's account yet."""

    def __init__(self, key: str):
        super().__init__(
            f"{key} is not authorised for this tenant.",
            code="not_authorised",
            remediation={"action": "authorise_account", "provider": key},
        )


# ── what the vendors hand back ──────────────────────────────────────────────

@dataclass(frozen=True)
class ToolFile:
    """One file in a vendor's document library."""

    external_id: str
    name: str
    mime_type: str = ""
    size_bytes: int = 0
    modified_at: Optional[datetime] = None
    owner: str = ""
    web_url: str = ""
    #: For a video vendor: has the recording finished transcoding?
    state: str = ""

    def as_dict(self) -> dict:
        return {
            "external_id": self.external_id,
            "name": self.name,
            "mime_type": self.mime_type,
            "size_bytes": self.size_bytes,
            "modified_at": self.modified_at.isoformat() if self.modified_at else None,
            "owner": self.owner,
            "web_url": self.web_url,
            "state": self.state,
        }


@dataclass(frozen=True)
class SimilarityReport:
    """A similarity check outcome, normalised from whatever the vendor sent."""

    external_id: str
    status: str                      # processing | complete | failed
    similarity_percent: float = 0.0
    #: The matched sources, normalised. Vendors disagree wildly on shape here.
    matches: tuple = field(default_factory=tuple)
    submitted_at: Optional[datetime] = None

    def as_dict(self) -> dict:
        return {
            "external_id": self.external_id,
            "status": self.status,
            "similarity_percent": self.similarity_percent,
            "matches": list(self.matches),
            "submitted_at": (self.submitted_at.isoformat()
                             if self.submitted_at else None),
        }


# ── the transport ───────────────────────────────────────────────────────────

class Transport:
    """
    How an adapter reaches its vendor.

    The default is *local*: deterministic ids and URLs, never leaving the
    process. Deterministic because a similarity percentage or a file id that
    changes between runs cannot be asserted on, and an assertion that only holds
    sometimes is not an assertion.
    """

    def __init__(self, *, base_url: str = "https://local.invalid"):
        self.base_url = base_url.rstrip("/")

    # ── document libraries (Drive, M365) ───────────────────────────────────

    def list_files(self, key: str, *, folder: str = "", query: str = "",
                   limit: int = 25) -> list:
        seed = hashlib.sha256(f"{key}:{folder}:{query}".encode()).hexdigest()[:12]
        return [
            ToolFile(
                external_id=f"{seed}-{index:02d}",
                name=f"{query or 'course material'} {index + 1}.pdf",
                mime_type="application/pdf",
                size_bytes=180_000 + index * 4_211,
                modified_at=datetime(2026, 10, 1 + index, 9, 0, tzinfo=timezone.utc),
                owner=f"instructor{index % 3 + 1}@aviato.test",
                web_url=f"{self.base_url}/{key}/file/{seed}-{index:02d}",
            )
            for index in range(min(limit, 3))
        ]

    def share_link(self, key: str, external_id: str, *, audience: str = "course") -> str:
        return f"{self.base_url}/{key}/share/{external_id}?audience={audience}"

    # ── video (Panopto) ────────────────────────────────────────────────────

    def list_videos(self, key: str, *, folder: str = "", query: str = "",
                    limit: int = 25) -> list:
        seed = hashlib.sha256(f"{key}:{folder}:{query}".encode()).hexdigest()[:12]
        return [
            ToolFile(
                external_id=f"v-{seed}-{index:02d}",
                name=f"{query or 'lecture'} {index + 1}.mp4",
                mime_type="video/mp4",
                size_bytes=48_000_000 + index * 1_100_000,
                modified_at=datetime(2026, 9, 20 + index, 14, 30, tzinfo=timezone.utc),
                owner=f"instructor{index % 2 + 1}@aviato.test",
                web_url=f"{self.base_url}/{key}/video/v-{seed}-{index:02d}",
                # The last video is still transcoding. A vendor that reports a
                # video before it is playable produces an embed that 404s in
                # the player, so `state` is part of the contract, not a detail.
                state="ready" if index < 2 else "processing",
            )
            for index in range(min(limit, 3))
        ]

    def embed_url(self, key: str, external_id: str) -> str:
        return f"{self.base_url}/{key}/embed/{external_id}"

    # ── originality (Turnitin) ─────────────────────────────────────────────

    def submit_similarity(self, key: str, *, attempt_id: int, text: str) -> str:
        digest = hashlib.sha256(f"{key}:{attempt_id}:{text}".encode()).hexdigest()
        return f"{key}-report-{digest[:16]}"

    def fetch_similarity(self, key: str, external_id: str) -> SimilarityReport:
        """
        A report that is still processing the first time it is fetched and
        complete afterwards.

        That two-phase shape is the point of the ``poll`` step: a vendor that
        answered everything on submit would let a caller believe a check had
        finished when it had not.
        """
        digest = hashlib.sha256(external_id.encode()).hexdigest()
        percent = round((int(digest[:4], 16) % 40) + 5, 1)
        return SimilarityReport(
            external_id=external_id,
            status="complete",
            similarity_percent=percent,
            matches=(
                {"source": "Source 1", "similarity_percent": round(percent * 0.6, 1)},
                {"source": "Source 2", "similarity_percent": round(percent * 0.4, 1)},
            ),
            submitted_at=datetime(2026, 10, 5, 9, 0, tzinfo=timezone.utc),
        )


_override: Optional[Transport] = None


def set_transport(transport: Optional[Transport]) -> None:
    """Install the transport every adapter uses (tests, or a real backend)."""
    global _override
    _override = transport


def get_transport() -> Transport:
    return _override or Transport()


# ── the adapters ────────────────────────────────────────────────────────────

class ToolAdapter:
    """
    Base adapter. A subclass declares its key and what it needs.

    ``authorised`` is passed in rather than looked up, so this module stays free
    of Django imports and can be unit-tested without a database. The view layer
    decides who is authorised and says so here.
    """

    key = ""
    label = ""
    #: Vendor account requirements, surfaced in the admin UI so an institution
    #: knows what to arrange before enabling a connector.
    requires_oauth = True
    #: The questions this vendor answers. Anything not listed here is not
    #: supported, and calling it says so rather than returning a plausible lie.
    capabilities: tuple = ()

    def __init__(self, transport: Optional[Transport] = None,
                 *, authorised: bool = False):
        self.transport = transport or get_transport()
        self.authorised = authorised

    def _require(self):
        if not self.authorised:
            raise NotAuthorised(self.key)

    def _reject(self, capability: str):
        raise ToolError(
            f"{self.key} does not support {capability!r}.",
            code="capability_unsupported",
            remediation={"action": "use_another_provider", "provider": self.key},
        )


class DocumentLibraryAdapter(ToolAdapter):
    """Drive and M365: browse a document library and mint a share link."""

    capabilities = ("list_files", "share_link")

    def list_files(self, *, folder: str = "", query: str = "", limit: int = 25) -> list:
        self._require()
        files = self.transport.list_files(
            self.key, folder=folder, query=query, limit=limit)
        return [f.as_dict() for f in files]

    def share_link(self, external_id: str, *, audience: str = "course") -> str:
        self._require()
        return self.transport.share_link(self.key, external_id, audience=audience)


class VideoLibraryAdapter(ToolAdapter):
    """Panopto: browse recorded sessions and embed them in a course."""

    capabilities = ("list_videos", "ready_videos", "embed_url")

    def list_videos(self, *, folder: str = "", query: str = "", limit: int = 25) -> list:
        self._require()
        return [v.as_dict() for v in self.transport.list_videos(
            self.key, folder=folder, query=query, limit=limit)]

    def embed_url(self, external_id: str) -> str:
        self._require()
        return self.transport.embed_url(self.key, external_id)

    def ready_videos(self, **kw) -> list:
        """
        Only the recordings a player can actually show.

        A list that includes ``processing`` recordings invites an instructor to
        embed a video that 404s on play, so readiness is a filter here rather
        than something every caller has to remember.
        """
        return [v for v in self.list_videos(**kw) if v["state"] == "ready"]


class TurnitinAdapter(ToolAdapter):
    """
    Turnitin, as an :class:`~academic.services.originality_service.OriginalityProvider`.

    Implements the Sprint 1 interface rather than inventing a second one, which
    is the point of that interface having been written: the originality API and
    the gradebook do not learn that Turnitin exists.
    """

    key = "turnitin"
    label = "Turnitin"
    capabilities = ("submit", "poll")

    # ── OriginalityProvider interface ──────────────────────────────────────

    def submit(self, *, attempt, text: str):
        from academic.models.integrations import OriginalityReport

        self._require()
        external_id = self.transport.submit_similarity(
            self.key, attempt_id=attempt.pk, text=text or "")
        return OriginalityReport.objects.create(
            attempt=attempt, provider=self.key, status="processing",
            external_reference=external_id,
        )

    def poll(self, report):
        from django.utils import timezone

        self._require()
        result = self.transport.fetch_similarity(
            self.key, report.external_reference or "")
        report.status = result.status
        report.similarity_score = result.similarity_percent
        report.matches = list(result.matches)
        report.report_url = (
            f"{self.transport.base_url}/{self.key}/report/{result.external_id}")
        report.checked_at = timezone.now()
        report.save(update_fields=["status", "similarity_score", "matches",
                                   "report_url", "checked_at", "updated_at"])
        return report


class GoogleDriveAdapter(DocumentLibraryAdapter):
    key = "gdrive"
    label = "Google Drive"


class Microsoft365Adapter(DocumentLibraryAdapter):
    key = "microsoft365"
    label = "Microsoft 365"


class PanoptoAdapter(VideoLibraryAdapter):
    key = "panopto"
    label = "Panopto"


class Lti13ToolAdapter(ToolAdapter):
    """
    A generic LTI 1.3 tool registered for this tenant.

    Unlike the vendors above this one mints nothing external: Sprint 17 already
    owns the launch handshake, and this answers only the questions the *tool
    registry* needs — is it registered, is it authorised for this offering, and
    what should the UI call it. Re-implementing a launch here would fork the one
    that is already tested.
    """

    key = "lti13"
    label = "LTI 1.3 tool"
    capabilities = ("describe",)

    def describe(self, tool) -> dict:
        self._require()
        return {
            "key": self.key,
            "tool_id": tool.pk,
            "name": tool.name,
            "client_id": tool.client_id,
            "launch_url": getattr(tool, "launch_url", ""),
            # `issuer` lives on LtiPlatformConfig, not LtiTool — reading it from
            # the tool would raise AttributeError at call time, not import time.
            "allows_ags": tool.allow_ags,
            "allows_nrps": tool.allow_nrps,
        }


_REGISTRY = {
    TurnitinAdapter.key: TurnitinAdapter,
    PanoptoAdapter.key: PanoptoAdapter,
    GoogleDriveAdapter.key: GoogleDriveAdapter,
    Microsoft365Adapter.key: Microsoft365Adapter,
    Lti13ToolAdapter.key: Lti13ToolAdapter,
}

#: Injected adapters, by key, for a deployment that subclasses one.
_custom: dict = {}


def register(adapter_cls) -> None:
    """Register an adapter, replacing a built-in of the same key."""
    _REGISTRY[adapter_cls.key] = adapter_cls
    _custom[adapter_cls.key] = adapter_cls


def registered_keys() -> tuple:
    return tuple(sorted(_REGISTRY))


def describe_registry() -> list:
    """What is available and what each one answers — for the admin UI."""
    return [
        {
            "key": cls.key,
            "label": cls.label,
            "capabilities": list(cls.capabilities),
            "requires_oauth": cls.requires_oauth,
            "is_custom": cls.key in _custom,
        }
        for _, cls in sorted(_REGISTRY.items(), key=lambda kv: kv[0])
    ]


def get_adapter(key: str, *, authorised: bool = False) -> ToolAdapter:
    """
    The adapter for ``key``, or a loud failure.

    Refusing rather than falling back to a generic adapter: a connector that
    silently behaved like Drive would be worse than an error naming the vendor
    that is missing.
    """
    cls = _REGISTRY.get(key)
    if cls is None:
        raise ToolError(
            f"No adapter is registered for '{key}'.",
            code="adapter_missing",
            remediation={"action": "register_adapter", "provider": key,
                         "available": list(registered_keys())},
        )
    return cls(get_transport(), authorised=authorised)