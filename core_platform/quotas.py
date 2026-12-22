"""Configurable upload / course-storage quotas (P3 H10).

Blackboard lets an admin set the maximum upload file size (2560 MB there);
UTOP previously hard-coded 10 MB in the assignment/folder upload paths.
The limits now live in ``AdminSetting`` under ``upload_quotas`` so an admin
can change them from the console without a deployment:

- ``max_upload_file_size_mb`` — largest single file any upload endpoint
  accepts. Default 256 MB; settable up to 10240 MB (2560 included).
- ``per_course_storage_quota_mb`` — total stored bytes per course.
  ``0`` means unlimited (the default, so existing courses are never
  retroactively over quota); set a positive value to enforce.

Enforcement is at the application level: every course upload path calls
:func:`validate_upload_size` and, where a course is known,
``academic.services.storage_quota.check_course_quota`` before storing.

Deploy-time caveat: Django's ``DATA_UPLOAD_MAX_MEMORY_SIZE`` /
``FILE_UPLOAD_MAX_MEMORY_SIZE`` and any reverse-proxy body-size limit
(nginx ``client_max_body_size`` etc.) are deployment settings, not admin
settings. ``FILE_UPLOAD_MAX_MEMORY_SIZE`` only decides when an upload
spills to a temp file, but a proxy limit below the configured quota will
reject large uploads before Django sees them — raise it at deploy time
when raising the quota above it.
"""
from __future__ import annotations

MB = 1024 * 1024

QUOTA_SETTING_KEY = "upload_quotas"

DEFAULT_MAX_UPLOAD_FILE_SIZE_MB = 256
DEFAULT_PER_COURSE_STORAGE_QUOTA_MB = 0  # 0 = unlimited

#: Bounds an admin may set. The ceiling is generous (10 GB) — the binding
#: constraint in practice is the deploy-time proxy limit documented above.
MAX_UPLOAD_FILE_SIZE_MB_CEILING = 10240
PER_COURSE_STORAGE_QUOTA_MB_CEILING = 1024 * 1024  # 1 TB


class QuotaExceeded(ValueError):
    """An upload would breach a configured quota (message is user-facing)."""


def _clean_int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def get_quota_settings() -> dict:
    """Effective quotas, with defaults for anything unset/invalid."""
    from core_platform.models import get_setting

    raw = {}
    try:
        raw = get_setting(QUOTA_SETTING_KEY, {}) or {}
    except Exception:
        # Table not migrated yet — defaults keep uploads working.
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    max_mb = _clean_int(
        raw.get("max_upload_file_size_mb"), DEFAULT_MAX_UPLOAD_FILE_SIZE_MB,
    )
    course_mb = _clean_int(
        raw.get("per_course_storage_quota_mb"),
        DEFAULT_PER_COURSE_STORAGE_QUOTA_MB,
    )
    # Clamp rather than trust the stored row: a hand-edited value must not
    # disable the size check (<=0) or overflow byte arithmetic.
    max_mb = min(max(max_mb, 1), MAX_UPLOAD_FILE_SIZE_MB_CEILING)
    course_mb = min(max(course_mb, 0), PER_COURSE_STORAGE_QUOTA_MB_CEILING)
    return {
        "max_upload_file_size_mb": max_mb,
        "per_course_storage_quota_mb": course_mb,
    }


def set_quota_settings(*, max_upload_file_size_mb=None,
                       per_course_storage_quota_mb=None, user=None) -> dict:
    """Validate and persist quota changes; returns the effective settings.

    Raises ``ValueError`` with a field-keyed dict on out-of-range input.
    """
    from core_platform.models import set_setting

    current = get_quota_settings()
    errors: dict[str, list[str]] = {}
    if max_upload_file_size_mb is not None:
        value = _clean_int(max_upload_file_size_mb, -1)
        if not 1 <= value <= MAX_UPLOAD_FILE_SIZE_MB_CEILING:
            errors["max_upload_file_size_mb"] = [
                f"Must be between 1 and {MAX_UPLOAD_FILE_SIZE_MB_CEILING} MB."
            ]
        else:
            current["max_upload_file_size_mb"] = value
    if per_course_storage_quota_mb is not None:
        value = _clean_int(per_course_storage_quota_mb, -1)
        if not 0 <= value <= PER_COURSE_STORAGE_QUOTA_MB_CEILING:
            errors["per_course_storage_quota_mb"] = [
                "Must be 0 (unlimited) or a positive size in MB "
                f"(max {PER_COURSE_STORAGE_QUOTA_MB_CEILING})."
            ]
        else:
            current["per_course_storage_quota_mb"] = value
    if errors:
        raise ValueError(errors)
    set_setting(QUOTA_SETTING_KEY, current, user=user)
    return current


def max_upload_bytes() -> int:
    return get_quota_settings()["max_upload_file_size_mb"] * MB


def validate_upload_size(upload) -> int:
    """Reject an upload larger than the configured per-file maximum.

    Returns the upload size in bytes. Raises :class:`QuotaExceeded` with a
    clear, user-facing message naming the limit.
    """
    size = getattr(upload, "size", 0) or 0
    limit_mb = get_quota_settings()["max_upload_file_size_mb"]
    if size > limit_mb * MB:
        raise QuotaExceeded(
            f"File is too large. Maximum size is {limit_mb} MB "
            f"(this file is {size / MB:.1f} MB). "
            "An administrator can raise the limit under Admin → Quotas."
        )
    return size
