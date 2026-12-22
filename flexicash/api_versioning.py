"""API versioning helpers (P3 item 3 / ADR-012).

The canonical API mount is ``/api/v1/``; ``/api/`` is a deprecated alias
serving the identical URL patterns (see ``flexicash/urls.py``). Two pieces
of plumbing have to know about both mounts:

* the MFA-enforcement middleware, whose allowlist is written against the
  unversioned ``/api/auth/...`` paths — without the ``/api/v1/...``
  equivalents an MFA-pending session could never reach the verify
  endpoint through the versioned mount the SPA now uses;
* the OpenAPI schema, which must publish the canonical ``/api/v1/``
  paths only, not every operation twice.
"""
from accounts.api.mfa_views import MFAEnforcementMiddleware


class VersionedMFAEnforcementMiddleware(MFAEnforcementMiddleware):
    """MFA gate that allows the auth basics under both API mounts.

    The base class allowlist stays the single source of truth; each
    ``/api/...`` entry gains its ``/api/v1/...`` twin here rather than
    duplicating the list in ``accounts`` (which this change does not own).
    """

    ALLOWED_PREFIXES = MFAEnforcementMiddleware.ALLOWED_PREFIXES + tuple(
        "/api/v1" + prefix[len("/api"):]
        for prefix in MFAEnforcementMiddleware.ALLOWED_PREFIXES
        if prefix.startswith("/api/")
    )


def exclude_deprecated_api_alias(endpoints, **kwargs):
    """drf-spectacular preprocessing hook: publish ``/api/v1/`` only.

    The same patterns are mounted at ``/api/`` (deprecated alias) and
    ``/api/v1/`` (canonical). Without this filter every operation would
    appear twice in the schema, once per mount.
    """
    return [
        (path, path_regex, method, callback)
        for path, path_regex, method, callback in endpoints
        if not (path.startswith("/api/") and not path.startswith("/api/v1/"))
    ]
