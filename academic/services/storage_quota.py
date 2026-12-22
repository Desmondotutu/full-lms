"""Per-course storage usage + quota enforcement (P3 H10).

Usage is the sum of every file stored against a course:

- ``FolderFile`` rows in the course's folders;
- ``ContentItem.document`` uploads in the course's modules (excluding
  items inserted from the Content Collection, whose bytes are counted
  once on the collection row they share);
- ``ContentCollectionFile`` rows (``size_bytes`` recorded at upload);
- ``SCORMPackage.package_file`` zips;
- ``AssignmentFile`` submission/feedback attachments for the course's
  offerings (``size`` recorded at upload);
- offering banner/course images.

Rows with a recorded size column are summed in SQL. FileFields without
one are measured through storage; a missing/unreadable object counts as 0
rather than failing the upload path — usage is an admin control, not a
reason to break course delivery.
"""
from __future__ import annotations

from django.db.models import Q, Sum

from core_platform.quotas import MB, QuotaExceeded, get_quota_settings


def _stored_sizes(field_qs) -> int:
    """Sum storage sizes for an iterable of FieldFile-ish values."""
    total = 0
    for field_file in field_qs:
        if not field_file:
            continue
        try:
            total += field_file.size or 0
        except Exception:
            continue  # object missing from storage — counts as 0
    return total


def course_storage_usage_bytes(course) -> int:
    """Total bytes stored against ``course`` (a Course or its id)."""
    from academic.models import (
        AssignmentFile,
        ContentCollectionFile,
        ContentItem,
        CourseOffering,
        FolderFile,
        SCORMPackage,
    )

    course_id = getattr(course, "id", course)
    total = 0

    total += _stored_sizes(
        f.file for f in FolderFile.objects.filter(folder__course_id=course_id)
    )
    total += _stored_sizes(
        item.document
        for item in ContentItem.objects.filter(
            module__course_id=course_id, source_collection_file__isnull=True,
        ).exclude(document="")
    )
    total += (
        ContentCollectionFile.objects.filter(course_id=course_id)
        .aggregate(s=Sum("size_bytes"))["s"] or 0
    )
    total += _stored_sizes(
        p.package_file
        for p in SCORMPackage.objects.filter(course_id=course_id)
        .exclude(package_file="")
    )
    total += (
        AssignmentFile.objects.filter(
            Q(submission__assignment__offering__course_id=course_id)
            | Q(grade__assignment__offering__course_id=course_id)
        ).aggregate(s=Sum("size"))["s"] or 0
    )
    for offering in CourseOffering.objects.filter(course_id=course_id):
        total += _stored_sizes([offering.banner_image, offering.course_image])
    return total


def course_quota_status(course) -> dict:
    """Usage vs the configured per-course quota, for admin display."""
    quota_mb = get_quota_settings()["per_course_storage_quota_mb"]
    used = course_storage_usage_bytes(course)
    quota_bytes = quota_mb * MB if quota_mb else None
    return {
        "course_id": getattr(course, "id", course),
        "used_bytes": used,
        "used_mb": round(used / MB, 2),
        "quota_mb": quota_mb,
        "quota_bytes": quota_bytes,
        "remaining_bytes": (
            max(quota_bytes - used, 0) if quota_bytes is not None else None
        ),
        "over_quota": bool(quota_bytes is not None and used > quota_bytes),
    }


def check_course_quota(course, incoming_bytes: int, *,
                       replacing_bytes: int = 0) -> None:
    """Reject an upload that would push ``course`` over its storage quota.

    ``replacing_bytes`` credits the file being replaced (image/document
    swaps) so a same-size replacement is not double-counted. No-op when
    the quota is unlimited (0). Raises ``QuotaExceeded`` (a ValueError)
    with a clear message naming usage, quota and the file size.
    """
    quota_mb = get_quota_settings()["per_course_storage_quota_mb"]
    if not quota_mb or course is None:
        return
    quota_bytes = quota_mb * MB
    used = course_storage_usage_bytes(course)
    projected = used - max(replacing_bytes, 0) + max(incoming_bytes, 0)
    if projected > quota_bytes:
        code = getattr(course, "code", course)
        raise QuotaExceeded(
            f"Course storage quota exceeded for {code}: "
            f"{used / MB:.1f} MB used of {quota_mb} MB, and this "
            f"{incoming_bytes / MB:.1f} MB file would exceed it. "
            "Delete course files or ask an administrator to raise the "
            "per-course quota under Admin → Quotas."
        )
