"""
SCORM service — zip manifest parsing, runtime session updates, and rollup
analytics (Blackboard parity row #18: SCORM packages + analytics).
"""
from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
import zipfile
from io import BytesIO

from django.core.exceptions import ValidationError
from django.db.models import Avg, Count, Q

from academic.models.integrations import SCORMAttempt, SCORMPackage

logger = logging.getLogger(__name__)

_MANIFEST_NS = {
    "cp": "http://www.imsproject.org/xsd/imscp_rootv1p1p2",
    "adlcp": "http://www.adlnet.org/xsd/adlcp_rootv1p2",
    "imsss": "http://www.imsglobal.org/xsd/imsss",
}


def parse_manifest(package: SCORMPackage, zipfile_obj: zipfile.ZipFile) -> None:
    """
    Read imsmanifest.xml from an open zip and enrich the SCORMPackage:
    schema version (1.2 / 2004), manifest identifier and launch file.

    Raises ValidationError when the archive lacks a manifest or the
    manifest has no launchable resource.
    """
    names = zipfile_obj.namelist()
    manifest_name = next(
        (n for n in names if n.lower().endswith("imsmanifest.xml")), None
    )
    if not manifest_name:
        raise ValidationError(
            "Package archive does not contain an imsmanifest.xml — "
            "not a valid SCORM package."
        )

    try:
        tree = ET.fromstring(zipfile_obj.read(manifest_name))
    except ET.ParseError as exc:
        raise ValidationError(f"imsmanifest.xml is not valid XML: {exc}") from exc

    # Schema version: <metadata><schemaversion>1.2</schemaversion>
    version = "1.2"
    for el in tree.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "schemaversion" and (el.text or "").strip():
            raw = el.text.strip()
            version = "2004" if "2004" in raw else ("1.2" if "1.2" in raw else raw[:10])

    # Manifest identifier
    identifier = tree.get("identifier") or ""

    # First launchable resource under <resources>: an adlcp:scormtype
    # attribute of 'sco', falling back to the first resource with an href.
    launch_file = ""
    resources_el = None
    for el in tree.iter():
        if el.tag.rsplit("}", 1)[-1] == "resources":
            resources_el = el
            break

    if resources_el is not None:
        sco = None
        fallback = None
        for res in list(resources_el):
            if res.tag.rsplit("}", 1)[-1] != "resource":
                continue
            href = res.get("href") or ""
            scorm_type = ""
            for key, value in res.attrib.items():
                if key.rsplit("}", 1)[-1] in ("scormtype", "scormType"):
                    scorm_type = value.lower()
            if scorm_type == "sco" and href:
                sco = res
                break
            if href and fallback is None:
                fallback = res
        chosen = sco if sco is not None else fallback
        if chosen is not None:
            launch_file = chosen.get("href") or ""

    if not launch_file:
        raise ValidationError(
            "Manifest declares no launchable resource (resource with href)."
        )

    package.version = version
    package.manifest_identifier = identifier
    package.launch_file = launch_file


def import_package_zip(package: SCORMPackage, uploaded_file) -> SCORMPackage:
    """
    Validate and enrich a SCORM package from an uploaded zip file.
    Persists manifest-derived metadata on the package.
    """
    data = uploaded_file.read()
    if not data:
        raise ValidationError("Uploaded package file is empty.")
    try:
        zf = zipfile.ZipFile(BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValidationError("Uploaded file is not a valid zip archive.") from exc

    with zf:
        parse_manifest(package, zf)
    package.save(update_fields=[
        "version", "manifest_identifier", "launch_file", "updated_at",
    ])
    return package


def record_runtime(
    *, package: SCORMPackage, student, completion_status: str | None = None,
    success_status: str | None = None, score_raw=None, session_seconds: int | None = None,
) -> SCORMAttempt:
    """
    Update the learner's SCORMAttempt for a package (player -> LMS commit).
    Values outside the choice sets are rejected; scores are clamped 0–100.
    """
    attempt, _ = SCORMAttempt.objects.get_or_create(
        package=package, student=student,
    )
    if completion_status is not None:
        if completion_status not in SCORMAttempt.Completion.values:
            raise ValidationError("Invalid completion_status.")
        attempt.completion_status = completion_status
    if success_status is not None:
        if success_status not in SCORMAttempt.Success.values:
            raise ValidationError("Invalid success_status.")
        attempt.success_status = success_status
    if score_raw is not None:
        try:
            score = min(100.0, max(0.0, float(score_raw)))
        except (TypeError, ValueError) as exc:
            raise ValidationError("score_raw must be numeric.") from exc
        attempt.score_raw = score
    if session_seconds is not None:
        try:
            attempt.session_seconds = max(0, int(session_seconds))
        except (TypeError, ValueError) as exc:
            raise ValidationError("session_seconds must be an integer.") from exc
    attempt.save()
    # C6: same gradebook sync as the standards runtime commit.
    from academic.services.scorm_gradebook_service import (
        sync_attempt_to_gradebook,
    )
    sync_attempt_to_gradebook(attempt)
    return attempt


def rollup_for_offering(offering) -> list[dict]:
    """
    Aggregate SCORM outcomes for every package attached to the offering's
    course. Powers the instructor analytics view (row #18).
    """
    course = offering.course
    packages = SCORMPackage.objects.filter(course=course)
    out = []
    for pkg in packages:
        agg = pkg.attempts.aggregate(
            learners=Count("id"),
            completed=Count("id", filter=Q(completion_status="completed")),
            passed=Count("id", filter=Q(success_status="passed")),
            avg_score=Avg("score_raw"),
        )
        enrolled = offering.enrollments.filter(status="active").count()
        out.append({
            "package_id": pkg.id,
            "title": pkg.title,
            "version": pkg.version,
            "enrolled": enrolled,
            "attempted": agg["learners"] or 0,
            "completed": agg["completed"] or 0,
            "passed": agg["passed"] or 0,
            "avg_score": (
                round(float(agg["avg_score"]), 1) if agg["avg_score"] is not None else None
            ),
        })
    return out
