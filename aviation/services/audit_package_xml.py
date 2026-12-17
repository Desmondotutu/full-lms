"""
Sprint 24 — the regulatory audit package as XML.

Same document as the JSON and PDF renders, one more serialisation. Aviation
authorities and legacy inspector tooling still exchange XML, so ``?as=xml``
and the POST form produce an equivalent document. ``xml.etree`` does the
escaping: hand-rolled string XML is how a course title containing ``&``
corrupts an inspector's import.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from xml.dom import minidom


def render_audit_package_xml(package: dict) -> bytes:
    """The audit package as an XML document."""
    root = ET.Element(
        "regulatoryAuditPackage",
        {
            "document": str(package.get("document", "")),
            "generatedAt": str(package.get("generated_at", "")),
        },
    )

    authority = package.get("authority", {})
    ET.SubElement(root, "authority", {"code": str(authority.get("code", ""))}).text = str(
        authority.get("name", "")
    )

    student = package.get("student", {})
    student_el = ET.SubElement(root, "student")
    for key in ("name", "email", "licence_number"):
        ET.SubElement(student_el, key).text = str(student.get(key, ""))

    readiness = package.get("readiness", {})
    ET.SubElement(
        root,
        "readiness",
        {
            "total": str(readiness.get("total", 0)),
            "met": str(readiness.get("met", 0)),
            "percent": str(readiness.get("percent", 0)),
            "complete": "true" if readiness.get("complete") else "false",
        },
    )

    reqs = ET.SubElement(root, "requirements")
    for req in package.get("requirements", []):
        req_el = ET.SubElement(reqs, "requirement", {"key": str(req.get("key", ""))})
        ET.SubElement(req_el, "label").text = str(req.get("label", ""))
        ET.SubElement(req_el, "reference").text = str(req.get("reference", ""))
        ET.SubElement(req_el, "met").text = "true" if req.get("met") else "false"

    gaps = ET.SubElement(root, "gaps")
    for gap in package.get("gaps", []):
        ET.SubElement(
            gaps,
            "gap",
            {
                "key": str(gap.get("key", "")),
                "reference": str(gap.get("reference", "")),
            },
        ).text = str(gap.get("label", ""))

    record = package.get("record", {})
    record_el = ET.SubElement(root, "record")
    hours = ET.SubElement(record_el, "hours")
    for kind, value in (record.get("hours_by_kind") or {}).items():
        ET.SubElement(hours, "hoursByKind", {"kind": kind}).text = str(value)
    for code, value in (record.get("hours_by_aircraft") or {}).items():
        ET.SubElement(hours, "hoursByAircraft", {"aircraft": code}).text = str(value)

    stages = ET.SubElement(record_el, "stagesCompleted")
    for stage in record.get("stages_completed", []):
        ET.SubElement(stages, "stage").text = str(stage)

    endorsements = ET.SubElement(record_el, "endorsements")
    for endorsement in record.get("endorsements", []):
        el = ET.SubElement(endorsements, "endorsement", {"type": str(endorsement.get("type", ""))})
        ET.SubElement(el, "instructor").text = str(endorsement.get("instructor", ""))
        ET.SubElement(el, "signedAt").text = str(endorsement.get("signed_at", ""))

    checks = ET.SubElement(record_el, "trainingChecks")
    for check in record.get("training_checks", []):
        el = ET.SubElement(
            checks,
            "trainingCheck",
            {
                "type": str(check.get("type", "")),
                "date": str(check.get("date", "")),
                "result": str(check.get("result", "")),
            },
        )
        ET.SubElement(el, "examiner").text = str(check.get("examiner", ""))

    type_certs = ET.SubElement(record_el, "typeCertificates")
    for type_cert in record.get("type_certificates", []):
        ET.SubElement(
            type_certs,
            "typeCertificate",
            {
                "aircraft": str(type_cert.get("aircraft", "")),
                "issued": str(type_cert.get("issued", "")),
                "expires": str(type_cert.get("expires", "")),
                "reference": str(type_cert.get("reference", "")),
                "revoked": "true" if type_cert.get("revoked") else "false",
            },
        )

    licences = ET.SubElement(record_el, "licences")
    for licence in record.get("licences", []):
        ET.SubElement(
            licences,
            "licence",
            {
                "number": str(licence.get("number", "")),
                "type": str(licence.get("type", "")),
                "authority": str(licence.get("authority", "")),
                "expires": str(licence.get("expires", "")),
                "state": str(licence.get("state", "")),
            },
        )

    rough = ET.tostring(root, encoding="unicode")
    pretty = minidom.parseString(rough).toprettyxml(indent="  ")
    # minidom adds an XML declaration per parse; keep exactly one.
    if not pretty.startswith("<?xml"):
        pretty = '<?xml version="1.0" encoding="UTF-8"?>\n' + pretty
    return pretty.encode("utf-8")
