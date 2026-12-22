"""Moodle XML and GIFT import/export for the Phase 1 question bank.

Original implementation for AviatoLMS.  It reads/writes Moodle-compatible
question shapes so banks can be moved between Moodle and AviatoLMS.
"""
from __future__ import annotations

import re
from xml.etree import ElementTree as ET

from django.db import transaction

from assessment.models import (
    ObjectiveAnswerKey,
    Question,
    QuestionAnswer,
)
from assessment.models.question_bank import QuestionCategory
from assessment.models.question_engine import QuestionBankEntry

TYPE_MAP_XML_TO_AVIATO = {
    "multichoice": "mcq_multi",
    "truefalse": "true_false",
    "shortanswer": "fill_blank",
    "essay": "essay",
    "matching": "matching",
    "cloze": "fill_blank",
    # P2: Moodle numerical is our calculated_numeric (answer +
    # tolerance). Moodle "calculated" needs dataset definitions this
    # importer does not parse, so it is deliberately unmapped rather
    # than imported as a broken formula question.
    "numerical": "calculated_numeric",
}
TYPE_MAP_AVIATO_TO_GIFT = {
    "mcq_single": "multichoice",
    "flight_scenario": "multichoice",
    "simulator_scenario": "multichoice",
    "regulatory_interpretation": "multichoice",
    "mcq_multi": "multichoice",
    "true_false": "truefalse",
    "fill_blank": "shortanswer",
    "essay": "essay",
    "ordering": "ordering",
    "matching": "matching",
    "passage_based": "essay",
    # P2 types. GIFT has a numeric syntax ({#value:tolerance});
    # hotspot/formula/jumbled have no GIFT equivalent.
    "calculated_numeric": "numerical",
    "calculated_formula": "calculated",
    "hotspot": "hotspot",
    "jumbled_sentence": "cloze",
}


def _version_key(version) -> dict:
    """Extract a normalized answer key from legacy content or answer rows."""
    try:
        key = ObjectiveAnswerKey.objects.get(question_version=version)
        key_data = key.correct_answer or {}
    except ObjectiveAnswerKey.DoesNotExist:
        key_data = {}
        key = None
    content = version.content or {}
    rows = list(version.answers.all().order_by("sort_order", "id"))
    qtype = version.question.question_type
    if qtype in ("mcq_single", "flight_scenario", "simulator_scenario",
                 "regulatory_interpretation"):
        if key_data.get("selected_option_id") is not None:
            options = content.get("options", []) or []
            correct_id = str(key_data.get("selected_option_id"))
            for option in options:
                if str(option.get("id")) == correct_id:
                    return {
                        "options": [
                            {
                                "id": str(o.get("id", i)),
                                "text": o.get("text", ""),
                                "fraction": 1 if str(o.get("id", i)) == correct_id else 0,
                                "feedback": o.get("feedback", ""),
                            }
                            for i, o in enumerate(options)
                        ],
                        "single": True,
                        "feedback": key.explanation if key else content.get("explanation", ""),
                    }
    if rows:
        return {
            "options": [
                {
                    "id": str(r.id), "text": r.answer,
                    "fraction": float(r.fraction), "feedback": r.feedback,
                }
                for r in rows
            ],
            "single": qtype in ("mcq_single", "true_false"),
            "feedback": (
                version.general_feedback
                or (key.explanation if key else "")
                or content.get("explanation", "")
            ),
        }
    if qtype == "mcq_multi":
        correct = {str(v) for v in key_data.get("selected_option_ids", []) or []}
        return {
            "options": [
                {
                    "id": str(o.get("id", i)), "text": o.get("text", ""),
                    "fraction": 1 if str(o.get("id", i)) in correct else 0,
                    "feedback": o.get("feedback", ""),
                }
                for i, o in enumerate(content.get("options", []) or [])
            ],
            "single": False,
            "feedback": key.explanation if key else content.get("explanation", ""),
        }
    if qtype == "true_false":
        expected = key_data.get("answer", content.get("is_true"))
        return {
            "options": [
                {"id": "true", "text": "True",
                 "fraction": 1 if bool(expected) else 0, "feedback": ""},
                {"id": "false", "text": "False",
                 "fraction": 0 if bool(expected) else 1, "feedback": ""},
            ],
            "single": True,
            "feedback": key.explanation if key else content.get("explanation", ""),
        }
    if qtype == "fill_blank":
        answers = key_data.get("answers") or content.get("acceptable_answers") or []
        if not answers and isinstance(content.get("blank_answers"), list):
            answers = [{"text": a} for a in content["blank_answers"]]
        return {
            "options": [
                {"id": str(i), "text": a.get("text", a) if isinstance(a, dict) else str(a),
                 "fraction": 1, "feedback": ""}
                for i, a in enumerate(answers)
            ],
            "single": True, "feedback": key.explanation if key else content.get("explanation", ""),
        }
    if qtype == "essay":
        return {"options": [], "single": True, "feedback": content.get("explanation", "")}
    if qtype == "matching":
        pairs = key_data.get("pairs") or content.get("pairs") or []
        return {
            "pairs": [
                {"left": p.get("left", p.get("left_text", "")),
                 "right": p.get("right", p.get("right_text", "")),
                 "right_id": p.get("right_id", p.get("right", ""))}
                for p in pairs
            ],
            "feedback": key.explanation if key else "",
        }
    if qtype == "ordering":
        items = key_data.get("ordered_item_ids") or []
        content_items = content.get("items", []) or []
        if not items:
            items = [i.get("id") for i in sorted(content_items, key=lambda x: x.get("correct_position", 0))]
        return {"ordered": items, "feedback": key.explanation if key else ""}
    if qtype == "calculated_numeric":
        return {
            "value": key_data.get("value"),
            "tolerance": key_data.get("tolerance", 0),
            "tolerance_type": key_data.get("tolerance_type", "absolute"),
            "feedback": key.explanation if key else "",
        }
    if qtype == "jumbled_sentence":
        return {
            "blanks": content.get("blanks", []) or [],
            "feedback": key.explanation if key else "",
        }
    # calculated_formula / hotspot have no faithful Moodle XML or GIFT
    # shape in this exporter (datasets / image regions); they export
    # stem-only rather than as a silently wrong question.
    return {"options": [], "single": True, "feedback": ""}


def _jumbled_to_cloze(stem: str, blanks: list[dict]) -> str:
    """Jumbled sentence as Moodle cloze embedded multichoice.

    ``The [animal] sat`` becomes
    ``The {1:MULTICHOICE:=cat~dog} sat`` — the closest Moodle shape.
    """
    by_name = {str(b.get("name")): b for b in blanks if isinstance(b, dict)}

    def escape(text):
        return re.sub(r"([~=#{}:])", r"\\\1", str(text))

    def replace(match):
        blank = by_name.get(match.group(1))
        if blank is None:
            return match.group(0)
        parts = []
        for option in blank.get("options", []) or []:
            prefix = "=" if option.get("is_correct") else "~"
            parts.append(prefix + escape(option.get("text", "")))
        return "{1:MULTICHOICE:" + "".join(parts) + "}"

    from assessment.services.question_types import PLACEHOLDER_RE

    return PLACEHOLDER_RE.sub(replace, stem or "")


def export_moodle_xml(category: QuestionCategory | None = None,
                      question_ids: list[int] | None = None) -> str:
    qs = Question.objects.filter(status__in=["published", "review", "draft"])
    if question_ids:
        qs = qs.filter(id__in=question_ids)
    if category is not None:
        qs = qs.filter(categories=category).distinct()
    root = ET.Element("quiz")
    for question in qs.order_by("id"):
        version = question.versions.order_by("-version_number").first()
        if version is None:
            continue
        key = _version_key(version)
        qtype = question.question_type
        xml_type = {
            "mcq_single": "multichoice",
            "flight_scenario": "multichoice",
            "simulator_scenario": "multichoice",
            "regulatory_interpretation": "multichoice",
            "mcq_multi": "multichoice",
            "true_false": "truefalse",
            "fill_blank": "shortanswer",
            "essay": "essay",
            "matching": "matching",
            "ordering": "matching",
            "calculated_numeric": "numerical",
            "jumbled_sentence": "cloze",
        }.get(qtype, "shortanswer")
        q_el = ET.SubElement(root, "question", {"type": xml_type})
        name = ET.SubElement(q_el, "name")
        ET.SubElement(name, "text").text = question.title
        content = version.content or {}
        stem = content.get("stem") or content.get("prompt") or content.get("stem_with_blanks") or ""
        if xml_type == "cloze":
            stem = _jumbled_to_cloze(stem, key.get("blanks", []))
        qtext = ET.SubElement(q_el, "questiontext", {"format": "html"})
        ET.SubElement(qtext, "text").text = str(stem)
        if key.get("feedback"):
            fb = ET.SubElement(q_el, "generalfeedback", {"format": "html"})
            ET.SubElement(fb, "text").text = str(key["feedback"])
        if xml_type == "multichoice":
            single = qtype != "mcq_multi"
            for option in key.get("options", []):
                fraction = float(option.get("fraction", 0)) * 100
                ans = ET.SubElement(q_el, "answer", {
                    "fraction": f"{fraction:g}", "format": "html",
                })
                ET.SubElement(ans, "text").text = str(option.get("text", ""))
                if option.get("feedback"):
                    afb = ET.SubElement(ans, "feedback", {"format": "html"})
                    ET.SubElement(afb, "text").text = str(option["feedback"])
            single_el = ET.SubElement(q_el, "single")
            single_el.text = "true" if single else "false"
            if not single:
                shuffle = ET.SubElement(q_el, "shuffleanswers")
                shuffle.text = "true"
        elif xml_type == "truefalse":
            for option in key.get("options", []):
                fraction = float(option.get("fraction", 0)) * 100
                ans = ET.SubElement(q_el, "answer", {"fraction": f"{fraction:g}"})
                ET.SubElement(ans, "text").text = "true" if option["id"] == "true" else "false"
        elif xml_type == "shortanswer":
            for option in key.get("options", []):
                ans = ET.SubElement(q_el, "answer", {"fraction": "100"})
                ET.SubElement(ans, "text").text = str(option.get("text", ""))
            usecase = ET.SubElement(q_el, "usecase")
            usecase.text = "0"
        elif xml_type == "matching":
            for pair in key.get("pairs", []):
                ET.SubElement(q_el, "subquestion").text = str(pair.get("left", ""))
                ans = ET.SubElement(q_el, "answer")
                ET.SubElement(ans, "text").text = str(pair.get("right", ""))
        elif xml_type == "numerical":
            # Moodle tolerance is absolute; convert a percent tolerance.
            value = key.get("value")
            tolerance = key.get("tolerance", 0) or 0
            if key.get("tolerance_type") == "percent" and value is not None:
                tolerance = abs(float(value)) * float(tolerance) / 100.0
            ans = ET.SubElement(q_el, "answer", {"fraction": "100"})
            ET.SubElement(ans, "text").text = str(value)
            ET.SubElement(ans, "tolerance").text = str(tolerance)
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="unicode")


def export_gift(category: QuestionCategory | None = None,
                question_ids: list[int] | None = None) -> str:
    """Export questions as a GIFT text block."""
    qs = Question.objects.all()
    if question_ids:
        qs = qs.filter(id__in=question_ids)
    if category is not None:
        qs = qs.filter(categories=category).distinct()
    chunks = []
    for question in qs.order_by("id"):
        version = question.versions.order_by("-version_number").first()
        if version is None:
            continue
        key = _version_key(version)
        content = version.content or {}
        stem = content.get("stem") or content.get("prompt") or content.get("stem_with_blanks") or question.title
        qtype = question.question_type
        feedback = key.get("feedback") or next(
            (o.get("feedback") for o in key.get("options", []) if o.get("feedback")),
            "",
        )
        if qtype == "true_false":
            true_ok = any(o["id"] == "true" and o["fraction"] for o in key.get("options", []))
            line = f"{stem} {{ {'T' if true_ok else 'F'} }}"
        elif qtype == "essay":
            line = f"{stem} {{}}"
        elif qtype in ("mcq_single", "mcq_multi", "flight_scenario",
                       "simulator_scenario", "regulatory_interpretation"):
            parts = []
            for option in key.get("options", []):
                prefix = "=" if float(option.get("fraction", 0)) >= 0.9999 else "~"
                parts.append(f"{prefix}{option.get('text', '')}")
            line = f"{stem} {{ {' '.join(parts)} }}"
        elif qtype == "fill_blank":
            parts = [f"={o.get('text', '')}" for o in key.get("options", [])]
            line = f"{stem} {{ {' '.join(parts)} }}"
        elif qtype == "matching":
            parts = [f"={p.get('left', '')} -> {p.get('right', '')}" for p in key.get("pairs", [])]
            line = f"{stem} {{ {' '.join(parts)} }}"
        elif qtype == "calculated_numeric":
            # GIFT numeric: {#value:tolerance} (absolute tolerance).
            value = key.get("value")
            tolerance = key.get("tolerance", 0) or 0
            if key.get("tolerance_type") == "percent" and value is not None:
                tolerance = abs(float(value)) * float(tolerance) / 100.0
            line = f"{stem} {{#{value}:{tolerance}}}"
        else:
            line = f"{stem} {{}}"
        if feedback:
            line += f" ####{feedback}"
        chunks.append(line)
    return "\n\n".join(chunks)


def _parse_gift_options(block: str) -> tuple[list[dict], str]:
    feedback = ""
    if "####" in block:
        block, feedback = block.split("####", 1)
        feedback = feedback.strip()
    options = []
    # Split on unescaped = or ~ markers.
    tokens = re.split(r"(?<!\\)([=~])", block)
    current_marker = None
    for token in tokens:
        token = token.strip()
        if token in ("=", "~"):
            current_marker = token
            continue
        if current_marker and token:
            # GIFT allows partial fraction like ~%50%text.
            fraction = 1.0 if current_marker == "=" else 0.0
            m = re.match(r"%(-?\d+(?:\.\d+)?)%\s*(.*)", token)
            if m:
                fraction = float(m.group(1)) / 100.0
                token = m.group(2)
            options.append({
                "text": token.replace("\\=", "=").replace("\\~", "~"),
                "fraction": fraction,
                "feedback": "",
            })
            current_marker = None
    return options, feedback


def parse_gift(text: str) -> list[dict]:
    """Parse a small GIFT subset into normalized import records."""
    records = []
    for raw in re.split(r"\n\s*\n", (text or "").strip()):
        raw = raw.strip()
        if not raw or raw.startswith("//"):
            continue
        m = re.match(r"^::([^:]+)::\s*(.*)$", raw, re.S)
        title = None
        body = raw
        if m:
            title, body = m.group(1).strip(), m.group(2).strip()
        brace = re.search(r"\{(.*)\}\s*(?:####(.*))?$", body, re.S)
        if not brace:
            continue
        stem = body[:brace.start()].strip()
        block = brace.group(1).strip()
        feedback = (brace.group(2) or "").strip()
        numeric = re.match(
            r"#\s*(-?\d+(?:\.\d+)?)\s*(?::\s*(-?\d+(?:\.\d+)?))?\s*$", block)
        if numeric:
            # GIFT numeric answer {#value:tolerance}.
            qtype = "calculated_numeric"
            options = [{
                "text": numeric.group(1), "fraction": 1.0, "feedback": "",
                "tolerance": float(numeric.group(2) or 0),
            }]
        elif block in ("T", "TRUE", "t", "true"):
            qtype = "true_false"
            options = [
                {"text": "True", "fraction": 1.0, "feedback": ""},
                {"text": "False", "fraction": 0.0, "feedback": ""},
            ]
        elif block in ("F", "FALSE", "f", "false"):
            qtype = "true_false"
            options = [
                {"text": "True", "fraction": 0.0, "feedback": ""},
                {"text": "False", "fraction": 1.0, "feedback": ""},
            ]
        elif block == "":
            qtype = "essay"
            options = []
        else:
            options, inline_fb = _parse_gift_options(block)
            feedback = feedback or inline_fb
            if any(" -> " in o["text"] for o in options):
                qtype = "matching"
            elif any(o["fraction"] < 1.0 for o in options):
                qtype = "mcq_multi" if sum(
                    1 for o in options if o["fraction"] > 0
                ) > 1 else "mcq_single"
            else:
                qtype = "fill_blank"
        records.append({
            "title": title or stem[:80],
            "question_type": qtype,
            "stem": stem,
            "options": options,
            "feedback": feedback,
        })
    return records


def export_questions(fmt: str = "xml", **kwargs) -> str:
    fmt = (fmt or "xml").lower()
    if fmt == "gift":
        return export_gift(**kwargs)
    return export_moodle_xml(**kwargs)


def _create_from_record(record: dict, category: QuestionCategory | None, owner=None) -> Question:
    qtype = record["question_type"]
    question = Question.objects.create(
        title=record["title"][:500],
        question_type=qtype,
        status="draft",
        owner=owner,
    )
    if category is not None:
        question.categories.add(category)
    entry = QuestionBankEntry.objects.create(
        category=category, question=question, owner=owner,
        idnumber=f"imp-{question.id}",
    )
    options = record.get("options", [])
    content = {"stem": record.get("stem", "")}
    if options and qtype in ("mcq_single", "mcq_multi", "true_false"):
        content["options"] = [
            {"id": str(i), "text": o["text"], "feedback": o.get("feedback", "")}
            for i, o in enumerate(options)
        ]
    elif qtype == "fill_blank":
        content["stem_with_blanks"] = record.get("stem", "")
    version = entry.new_version(content, user=owner, change_summary="Imported")
    if record.get("feedback"):
        version.general_feedback = record["feedback"]
        version.save(update_fields=["general_feedback"])
    for index, option in enumerate(
            [] if qtype == "calculated_numeric" else options):
        QuestionAnswer.objects.create(
            question_version=version,
            answer=(
                ("true" if option["text"].lower() == "true" else "false")
                if qtype == "true_false" and option["text"].lower() in ("true", "false")
                else option["text"]
            ),
            fraction=option.get("fraction", 0),
            feedback=option.get("feedback", ""),
            sort_order=index,
        )
    if qtype == "mcq_multi":
        key_data = {
            "selected_option_ids": [
                str(i) for i, o in enumerate(options) if o.get("fraction", 0) >= 0.9999
            ],
        }
    elif qtype == "mcq_single":
        correct = next((str(i) for i, o in enumerate(options) if o.get("fraction", 0) >= 0.9999), None)
        key_data = {"selected_option_id": correct}
    elif qtype == "true_false":
        correct = next((o["text"].lower() for o in options if o.get("fraction", 0) >= 0.9999), "false")
        key_data = {"answer": correct == "true"}
    elif qtype == "fill_blank":
        key_data = {"answers": [
            {"blank_index": 0, "text": o["text"]} for o in options
        ]}
    elif qtype == "calculated_numeric":
        correct = next(
            (o for o in options if o.get("fraction", 0) >= 0.9999),
            options[0] if options else {"text": "0"})
        try:
            value = float(correct["text"])
        except (TypeError, ValueError):
            value = 0.0
        key_data = {
            "value": value,
            "tolerance": float(correct.get("tolerance", 0) or 0),
            "tolerance_type": "absolute",
        }
    else:
        key_data = {}
    ObjectiveAnswerKey.objects.create(
        question_version=version, correct_answer=key_data,
        explanation=record.get("feedback", ""),
    )
    entry.publish_version(version, user=owner)
    return question


def _parse_moodle_xml(text: str) -> list[dict]:
    root = ET.fromstring(text)
    records = []
    for q_el in root.findall(".//question"):
        xml_type = q_el.get("type", "shortanswer")
        qtype = TYPE_MAP_XML_TO_AVIATO.get(xml_type, "mcq_single")
        name_el = q_el.find("name/text")
        title = (name_el.text if name_el is not None else "") or "Imported question"
        stem_el = q_el.find("questiontext/text")
        stem = stem_el.text if stem_el is not None else ""
        options = []
        if xml_type == "multichoice":
            single_el = q_el.find("single")
            single = single_el is None or single_el.text in (None, "true", "1")
            for ans in q_el.findall("answer"):
                fraction = float(ans.get("fraction", 0)) / 100.0
                text_el = ans.find("text")
                fb_el = ans.find("feedback/text")
                options.append({
                    "text": text_el.text if text_el is not None else "",
                    "fraction": fraction,
                    "feedback": fb_el.text if fb_el is not None else "",
                })
            qtype = "mcq_single" if single else "mcq_multi"
        elif xml_type == "truefalse":
            for ans in q_el.findall("answer"):
                fraction = float(ans.get("fraction", 0)) / 100.0
                text_el = ans.find("text")
                options.append({
                    "text": text_el.text if text_el is not None else "",
                    "fraction": fraction, "feedback": "",
                })
            # Moodle true/false XML uses "true"/"false" answer text.
            qtype = "true_false"
        elif xml_type == "shortanswer":
            for ans in q_el.findall("answer"):
                fraction = float(ans.get("fraction", 0)) / 100.0
                text_el = ans.find("text")
                options.append({
                    "text": text_el.text if text_el is not None else "",
                    "fraction": fraction, "feedback": "",
                })
        elif xml_type == "numerical":
            for ans in q_el.findall("answer"):
                fraction = float(ans.get("fraction", 0)) / 100.0
                text_el = ans.find("text")
                tol_el = ans.find("tolerance")
                try:
                    tolerance = float(tol_el.text) if tol_el is not None else 0.0
                except (TypeError, ValueError):
                    tolerance = 0.0
                options.append({
                    "text": text_el.text if text_el is not None else "",
                    "fraction": fraction, "feedback": "",
                    "tolerance": tolerance,
                })
        elif xml_type == "matching":
            for sub in q_el.findall("subquestion"):
                ans = sub.find("answer/text")
                options.append({
                    "text": f"{sub.text or ''} -> {ans.text if ans is not None else ''}",
                    "fraction": 1.0, "feedback": "",
                })
        fb_el = q_el.find("generalfeedback/text")
        feedback = fb_el.text if fb_el is not None else ""
        records.append({
            "title": title, "question_type": qtype, "stem": stem,
            "options": options, "feedback": feedback,
        })
    return records


def import_questions(text: str, fmt: str, category: QuestionCategory | None = None,
                     owner=None) -> list[Question]:
    """Import Moodle XML or GIFT payload into questions ready for use."""
    fmt = (fmt or "xml").lower()
    records = _parse_moodle_xml(text) if fmt == "xml" else parse_gift(text)
    created = []
    with transaction.atomic():
        for record in records:
            created.append(_create_from_record(record, category, owner))
    return created
