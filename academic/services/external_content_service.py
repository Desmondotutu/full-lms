"""External content: cloud-storage picker config + mashups (P2 C4/C10).

Blackboard parity: cloud storage (Google Drive / OneDrive / Dropbox file
picker) and mashups (YouTube search-and-embed, generic oEmbed embeds).

Configuration is env-only; nothing here fabricates provider data. When a
provider is unconfigured the API says so explicitly (``configured: false``
plus the missing env var names) and the UI shows that state instead of
fake files/results. Only *public* browser identifiers (OAuth client id,
picker API key, Dropbox app key) are ever returned to the client — those
are designed to ship in browser code; no secret is read here.

oEmbed fetching is SSRF-safe by construction: the target URL's host must
match an allowlisted provider, and the request goes only to that
provider's fixed oEmbed endpoint with the target URL as a query
parameter. Provider-supplied ``html`` is never returned (XSS); embed URLs
are derived deterministically for YouTube/Vimeo.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from django.core.cache import cache

# ---------------------------------------------------------------------------
# Cloud storage providers (C4)
# ---------------------------------------------------------------------------

#: provider id -> (display name, {env var: public config key}, host suffixes)
CLOUD_PROVIDERS = {
    "google_drive": {
        "name": "Google Drive",
        "env": {
            "GOOGLE_DRIVE_CLIENT_ID": "client_id",
            "GOOGLE_DRIVE_API_KEY": "api_key",
        },
        "hosts": ("drive.google.com", "docs.google.com"),
    },
    "onedrive": {
        "name": "OneDrive",
        "env": {"ONEDRIVE_CLIENT_ID": "client_id"},
        # Personal + business (SharePoint) sharing links.
        "hosts": ("onedrive.live.com", "1drv.ms", ".sharepoint.com"),
    },
    "dropbox": {
        "name": "Dropbox",
        "env": {"DROPBOX_APP_KEY": "app_key"},
        "hosts": ("dropbox.com", "www.dropbox.com",
                  "dl.dropboxusercontent.com"),
    },
}


def cloud_provider_status() -> list[dict]:
    """Configured state per provider; public picker config only."""
    rows = []
    for provider_id, spec in CLOUD_PROVIDERS.items():
        config, missing = {}, []
        for env_var, key in spec["env"].items():
            value = os.environ.get(env_var, "").strip()
            if value:
                config[key] = value
            else:
                missing.append(env_var)
        rows.append({
            "id": provider_id,
            "name": spec["name"],
            "configured": not missing,
            "missing_env": missing,
            # Public browser identifiers for the picker SDK; empty when
            # unconfigured so the client cannot half-initialise a picker.
            "config": config if not missing else {},
        })
    return rows


def _host_matches(host: str, suffixes) -> bool:
    host = (host or "").lower()
    return any(
        host == suffix or (suffix.startswith(".") and host.endswith(suffix))
        for suffix in suffixes
    )


def detect_cloud_provider(url: str):
    """Provider id whose host allowlist matches ``url``, else None."""
    host = urllib.parse.urlparse(url or "").hostname or ""
    for provider_id, spec in CLOUD_PROVIDERS.items():
        if _host_matches(host, spec["hosts"]):
            return provider_id
    return None


def validate_cloud_link(provider: str, url: str) -> str:
    """Return the cleaned URL or raise ValueError.

    The link must be https and its host must belong to the named
    provider, so a "Drive" attachment cannot point anywhere else.
    """
    if provider not in CLOUD_PROVIDERS:
        raise ValueError(
            f"Unknown cloud provider: {provider!r}. "
            f"Expected one of {sorted(CLOUD_PROVIDERS)}.")
    url = (url or "").strip()
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("Cloud file link must be an https URL.")
    if not _host_matches(parsed.hostname, CLOUD_PROVIDERS[provider]["hosts"]):
        raise ValueError(
            f"That URL is not a {CLOUD_PROVIDERS[provider]['name']} link.")
    return url


# ---------------------------------------------------------------------------
# Mashups: YouTube search (C10)
# ---------------------------------------------------------------------------

class NotConfiguredError(Exception):
    """Provider env config missing; carries the missing var names."""

    def __init__(self, provider, missing_env):
        self.provider = provider
        self.missing_env = list(missing_env)
        super().__init__(
            f"{provider} is not configured; set "
            + ", ".join(self.missing_env) + ".")


def youtube_configured() -> bool:
    return bool(os.environ.get("YOUTUBE_API_KEY", "").strip())


def _fetch_json(url: str, timeout=8):
    request = urllib.request.Request(
        url, headers={"Accept": "application/json",
                      "User-Agent": "UTOP-LMS/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


def youtube_search(query: str, max_results: int = 10) -> list[dict]:
    """Search YouTube via Data API v3. Raises NotConfiguredError with no key."""
    api_key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    if not api_key:
        raise NotConfiguredError("youtube", ["YOUTUBE_API_KEY"])
    query = (query or "").strip()
    if not query:
        raise ValueError("A search query is required.")
    params = urllib.parse.urlencode({
        "part": "snippet", "type": "video", "q": query,
        "maxResults": max(1, min(int(max_results or 10), 25)),
        "safeSearch": "moderate", "key": api_key,
    })
    try:
        payload = _fetch_json(
            f"https://www.googleapis.com/youtube/v3/search?{params}")
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise ValueError(f"YouTube search failed: {exc}") from exc
    results = []
    for item in payload.get("items", []):
        video_id = (item.get("id") or {}).get("videoId")
        snippet = item.get("snippet") or {}
        if not video_id:
            continue
        thumbs = snippet.get("thumbnails") or {}
        thumb = (thumbs.get("medium") or thumbs.get("default") or {})
        results.append({
            "video_id": video_id,
            "title": snippet.get("title", ""),
            "description": snippet.get("description", ""),
            "channel_title": snippet.get("channelTitle", ""),
            "published_at": snippet.get("publishedAt"),
            "thumbnail_url": thumb.get("url", ""),
            "url": f"https://www.youtube.com/watch?v={video_id}",
            "embed_url": f"https://www.youtube-nocookie.com/embed/{video_id}",
        })
    return results


# ---------------------------------------------------------------------------
# Mashups: generic oEmbed preview (C10), allowlist-only
# ---------------------------------------------------------------------------

_YOUTUBE_ID_RE = re.compile(
    r"(?:youtube\.com/(?:watch\?[^#]*v=|embed/|shorts/|live/)|youtu\.be/)"
    r"([A-Za-z0-9_-]{6,20})")
_VIMEO_ID_RE = re.compile(r"vimeo\.com/(?:video/)?(\d+)")

#: provider id -> (host suffixes, fixed oEmbed endpoint)
OEMBED_PROVIDERS = {
    "youtube": (
        ("youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be",
         "youtube-nocookie.com", "www.youtube-nocookie.com"),
        "https://www.youtube.com/oembed",
    ),
    "vimeo": (
        ("vimeo.com", "www.vimeo.com", "player.vimeo.com"),
        "https://vimeo.com/api/oembed.json",
    ),
    "slideshare": (
        ("slideshare.net", "www.slideshare.net"),
        "https://www.slideshare.net/api/oembed/2",
    ),
    "soundcloud": (
        ("soundcloud.com", "www.soundcloud.com"),
        "https://soundcloud.com/oembed",
    ),
    "spotify": (
        ("open.spotify.com",),
        "https://open.spotify.com/oembed",
    ),
    "flickr": (
        ("flickr.com", "www.flickr.com", "flic.kr"),
        "https://www.flickr.com/services/oembed/",
    ),
}


def detect_oembed_provider(url: str):
    host = urllib.parse.urlparse(url or "").hostname or ""
    for provider_id, (hosts, _endpoint) in OEMBED_PROVIDERS.items():
        if _host_matches(host, hosts):
            return provider_id
    return None


def embed_url_for(url: str):
    """Deterministic, provider-hosted embed URL (never provider HTML)."""
    provider = detect_oembed_provider(url)
    if provider == "youtube":
        match = _YOUTUBE_ID_RE.search(url or "")
        if match:
            return (f"https://www.youtube-nocookie.com/embed/"
                    f"{match.group(1)}")
    if provider == "vimeo":
        match = _VIMEO_ID_RE.search(url or "")
        if match:
            return f"https://player.vimeo.com/video/{match.group(1)}"
    return None


def oembed_preview(url: str) -> dict:
    """oEmbed metadata for an allowlisted URL, cached for an hour.

    Raises ValueError for non-allowlisted hosts (SSRF guard) and for
    upstream failures. The provider's ``html`` field is dropped.
    """
    url = (url or "").strip()
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("Embed URL must be an https URL.")
    provider = detect_oembed_provider(url)
    if provider is None:
        raise ValueError(
            "That site is not an allowed embed provider. Allowed: "
            + ", ".join(sorted(OEMBED_PROVIDERS)) + ".")
    cache_key = "oembed:" + hashlib.sha256(url.encode()).hexdigest()
    cached = cache.get(cache_key)
    if cached is not None:
        return cached
    endpoint = OEMBED_PROVIDERS[provider][1]
    query = urllib.parse.urlencode({"url": url, "format": "json"})
    try:
        payload = _fetch_json(f"{endpoint}?{query}", timeout=6)
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise ValueError(f"Could not fetch embed preview: {exc}") from exc
    preview = {
        "provider": provider,
        "url": url,
        "title": payload.get("title", ""),
        "author_name": payload.get("author_name", ""),
        "type": payload.get("type", ""),
        "thumbnail_url": payload.get("thumbnail_url", ""),
        "embed_url": embed_url_for(url),
    }
    cache.set(cache_key, preview, timeout=3600)
    return preview
