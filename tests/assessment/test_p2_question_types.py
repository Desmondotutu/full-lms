"""P2 item 1: calculated formula/numeric, hotspot, jumbled sentence.

Pins, per type: authoring validation, sanitized delivery (no key
leakage), grading (correct / incorrect / tolerance boundary / partial
where the type supports it), and a full attempt through the API.
Calculated-formula values must be deterministic per attempt+question:
the values rendered in the layout are the values grading expects.
"""
import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from academic.models import (
    AcademicSession,
    Course,
    CourseOffering,
    Enrollment,
    Institution,
    Term,
)
from assessment.models import (
    Assessment,
    AssessmentSlot,
    ObjectiveAnswerKey,
    Question,
    QuestionCategory,
    QuestionMedia,
)
from assessment.services.auto_grader import score_answer
from assessment.services.question_engine import evaluate_answer, render_question
from assessment.services.question_types import (
    FormulaError,
    evaluate_formula,
    generate_variable_values,
)

User = get_user_model()
pytestmark = pytest.mark.django_db

def _png_bytes():
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), "white").save(buffer, format="PNG")
    return buffer.getvalue()


PNG_BYTES = _png_bytes()

FORMULA_CONTENT = {
    "stem": "An aircraft flies [distance] km in [time] hours. "
            "What is its average speed in km/h?",
    "variables": [
        {"name": "distance", "min": 200, "max": 900, "decimals": 0},
        {"name": "time", "min": 1, "max": 5, "decimals": 1},
    ],
    "formula": "distance / time",
    "unit": "km/h",
}
FORMULA_KEY = {
    "formula": "distance / time",
    "variables": FORMULA_CONTENT["variables"],
    "tolerance": 1, "tolerance_type": "absolute",
}
NUMERIC_CONTENT = {"stem": "What is the standard pressure at sea level?",
                   "unit": "hPa"}
NUMERIC_KEY = {"value": 1013.25, "tolerance": 2, "tolerance_type": "absolute"}
HOTSPOT_CONTENT = {
    "stem": "Click the altimeter.",
    "image_url": "/media/question_media/panel.png",
    "image_alt": "Instrument panel",
    "regions": [
        {"id": "r1", "x": 10, "y": 10, "width": 20, "height": 20,
         "is_correct": True, "label": "Altimeter"},
        {"id": "r2", "x": 60, "y": 10, "width": 20, "height": 20,
         "is_correct": False, "label": "Airspeed"},
        {"id": "r3", "x": 10, "y": 60, "width": 20, "height": 20,
         "is_correct": True, "label": "Standby altimeter"},
    ],
}
HOTSPOT_KEY = {"regions": HOTSPOT_CONTENT["regions"]}
JUMBLED_CONTENT = {
    "stem": "The [animal] sat on the [place].",
    "blanks": [
        {"name": "animal", "options": [
            {"id": "a1", "text": "cat", "is_correct": True},
            {"id": "a2", "text": "dog", "is_correct": False},
        ]},
        {"name": "place", "options": [
            {"id": "p1", "text": "mat", "is_correct": True},
            {"id": "p2", "text": "roof", "is_correct": False},
        ]},
    ],
}
JUMBLED_KEY = {"selections": {"animal": "a1", "place": "p1"}}


@pytest.fixture
def instructor(db):
    return User.objects.create_user(
        email="p2-inst@test.local", password="x", role="instructor",
        first_name="P2", last_name="Instructor")


@pytest.fixture
def student(db):
    return User.objects.create_user(
        email="p2-stud@test.local", password="x", role="student",
        first_name="P2", last_name="Student")


@pytest.fixture
def bank(db):
    return QuestionCategory.objects.create(name="P2 Bank", code="p2-bank")


def _client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _author(client, bank, qtype, content, key, title=None, points="5.00"):
    return client.post("/api/questions/", {
        "title": title or f"{qtype} question",
        "question_type": qtype,
        "categories_ids": [bank.id],
        "content": content,
        "points": points,
        "correct_answer": key,
        "publish_question": True,
    }, format="json")


def _version(question_id):
    return Question.objects.get(pk=question_id).versions.get()


# ── Calculated numeric grading ────────────────────────────────────────

def test_numeric_grading_absolute_and_percent_tolerance():
    key = {"value": 100, "tolerance": 5, "tolerance_type": "absolute"}
    assert score_answer("calculated_numeric", {"value": 100}, key) == (1, True)
    # Boundary is inclusive.
    assert score_answer("calculated_numeric", {"value": 105}, key)[1] is True
    assert score_answer("calculated_numeric", {"value": 94.9}, key) == (0, False)
    # Typed answers arrive as strings from the number input.
    assert score_answer("calculated_numeric", {"value": "97.5"}, key)[1] is True
    assert score_answer("calculated_numeric", {"value": "abc"}, key) == (0, False)
    assert score_answer("calculated_numeric", {}, key) == (0, False)
    assert score_answer("calculated_numeric", None, key) == (0, False)

    pct = {"value": 200, "tolerance": 10, "tolerance_type": "percent"}
    assert score_answer("calculated_numeric", {"value": 220}, pct)[1] is True
    assert score_answer("calculated_numeric", {"value": 221}, pct)[1] is False
    # Percent of zero allows only the exact answer.
    zero = {"value": 0, "tolerance": 10, "tolerance_type": "percent"}
    assert score_answer("calculated_numeric", {"value": 0}, zero)[1] is True
    assert score_answer("calculated_numeric", {"value": 0.1}, zero)[1] is False


# ── Calculated formula: evaluation, safety, generation, grading ──────

def test_formula_evaluation_whitelist():
    assert evaluate_formula("a / b + sqrt(c)", {"a": 10, "b": 4, "c": 9}) == 5.5
    assert evaluate_formula("-x ** 2", {"x": 3}) == -9
    assert evaluate_formula("max(a, b) * pi", {"a": 1, "b": 2}) > 6
    for unsafe in (
        "__import__('os').system('x')",
        "a.__class__",
        "a[0]",
        "[x for x in a]",
        "(lambda: 1)()",
        "open('f')",
        "a if a else b",
        "True",
    ):
        with pytest.raises(FormulaError):
            evaluate_formula(unsafe, {"a": 1})
    with pytest.raises(FormulaError):
        evaluate_formula("a / b", {"a": 1, "b": 0})
    with pytest.raises(FormulaError):
        evaluate_formula("a + missing", {"a": 1})
    with pytest.raises(FormulaError):
        evaluate_formula("9 ** 9 ** 9", {})


def test_variable_generation_is_deterministic_and_in_range():
    variables = FORMULA_CONTENT["variables"]
    first = generate_variable_values(variables, "seed-a:7")
    assert first == generate_variable_values(variables, "seed-a:7")
    assert 200 <= first["distance"] <= 900
    assert first["distance"] == round(first["distance"], 0)
    assert 1 <= first["time"] <= 5
    assert first["time"] == round(first["time"], 1)
    others = {
        generate_variable_values(variables, f"seed-{i}:7")["distance"]
        for i in range(10)
    }
    assert len(others) > 1  # different attempts, different values


def test_formula_grading_with_generated_values():
    values = {"distance": 600, "time": 2.0}
    assert score_answer(
        "calculated_formula", {"value": 300}, FORMULA_KEY,
        variable_values=values) == (1, True)
    # Within the 1 km/h tolerance, boundary inclusive.
    assert score_answer(
        "calculated_formula", {"value": 301}, FORMULA_KEY,
        variable_values=values)[1] is True
    assert score_answer(
        "calculated_formula", {"value": 310}, FORMULA_KEY,
        variable_values=values) == (0, False)
    # No generated values -> no expected answer -> zero, never a guess.
    assert score_answer(
        "calculated_formula", {"value": 300}, FORMULA_KEY) == (0, False)


# ── Hotspot / jumbled grading ─────────────────────────────────────────

def test_hotspot_grading_multiple_correct_regions():
    # Inside the first correct region.
    assert score_answer("hotspot", {"x": 20, "y": 20}, HOTSPOT_KEY) == (1, True)
    # Inside the second correct region (alternatives, not partial).
    assert score_answer("hotspot", {"x": 15, "y": 70}, HOTSPOT_KEY) == (1, True)
    # Boundary inclusive.
    assert score_answer("hotspot", {"x": 30, "y": 30}, HOTSPOT_KEY)[1] is True
    # Inside an incorrect region / outside everything / malformed.
    assert score_answer("hotspot", {"x": 70, "y": 20}, HOTSPOT_KEY) == (0, False)
    assert score_answer("hotspot", {"x": 50, "y": 50}, HOTSPOT_KEY) == (0, False)
    assert score_answer("hotspot", {}, HOTSPOT_KEY) == (0, False)
    assert score_answer("hotspot", {"x": "left", "y": 1}, HOTSPOT_KEY) == (0, False)


def test_jumbled_grading_partial_per_blank():
    ratio, correct = score_answer(
        "jumbled_sentence", {"selections": {"animal": "a1", "place": "p1"}},
        JUMBLED_KEY)
    assert (float(ratio), correct) == (1.0, True)
    ratio, correct = score_answer(
        "jumbled_sentence", {"selections": {"animal": "a1", "place": "p2"}},
        JUMBLED_KEY)
    assert (float(ratio), correct) == (0.5, False)
    ratio, correct = score_answer(
        "jumbled_sentence", {"selections": {}}, JUMBLED_KEY)
    assert (float(ratio), correct) == (0.0, False)
    ratio, _ = score_answer("jumbled_sentence", None, JUMBLED_KEY)
    assert float(ratio) == 0.0


# ── Authoring + sanitized delivery ────────────────────────────────────

@pytest.mark.parametrize("qtype,content,key,leaks", [
    ("calculated_formula", FORMULA_CONTENT, FORMULA_KEY,
     ["distance / time", "tolerance", "[distance]", "'formula':"]),
    ("calculated_numeric", NUMERIC_CONTENT, NUMERIC_KEY,
     ["1013", "tolerance"]),
    ("hotspot", HOTSPOT_CONTENT, HOTSPOT_KEY,
     ["regions", "is_correct", "Altimeter"]),
    ("jumbled_sentence", JUMBLED_CONTENT, JUMBLED_KEY,
     ["is_correct", "selections"]),
])
def test_authoring_and_render_strips_keys(
        instructor, bank, qtype, content, key, leaks):
    res = _author(_client(instructor), bank, qtype, content, key)
    assert res.status_code == 201, res.content
    version = _version(res.data["id"])
    assert ObjectiveAnswerKey.objects.get(
        question_version=version).correct_answer == key
    rendered = render_question(version, seed="attempt-seed")
    blob = str(rendered)
    for leak in leaks:
        assert leak not in blob, (qtype, leak)
    if qtype == "calculated_formula":
        # Stem carries this attempt's substituted values, stably.
        values = rendered["content"]["variable_values"]
        assert str(int(values["distance"])) in rendered["stem"]
        again = render_question(version, seed="attempt-seed")
        assert again["content"]["variable_values"] == values
        assert again["stem"] == rendered["stem"]
    if qtype == "hotspot":
        assert rendered["content"]["image_url"].endswith("panel.png")
    if qtype == "jumbled_sentence":
        blanks = rendered["content"]["blanks"]
        assert [b["name"] for b in blanks] == ["animal", "place"]
        assert {o["text"] for o in blanks[0]["options"]} == {"cat", "dog"}


def test_formula_render_and_grade_use_same_values(instructor, bank):
    res = _author(_client(instructor), bank,
                  "calculated_formula", FORMULA_CONTENT, FORMULA_KEY)
    version = _version(res.data["id"])
    rendered = render_question(version, seed="seed-42")
    values = rendered["content"]["variable_values"]
    expected = values["distance"] / values["time"]
    ratio, correct, _ = evaluate_answer(
        version, {"value": expected}, seed="seed-42")
    assert (float(ratio), correct) == (1.0, True)
    ratio, correct, _ = evaluate_answer(
        version, {"value": expected + 50}, seed="seed-42")
    assert (float(ratio), correct) == (0.0, False)


@pytest.mark.parametrize("qtype,content,key", [
    # Unsafe / undefined formula, variable missing from stem.
    ("calculated_formula", {**FORMULA_CONTENT, "formula": "__import__('os')"},
     {**FORMULA_KEY, "formula": "__import__('os')"}),
    ("calculated_formula", {**FORMULA_CONTENT, "formula": "distance / speed"},
     {**FORMULA_KEY, "formula": "distance / speed"}),
    ("calculated_formula", {**FORMULA_CONTENT, "stem": "Fly [distance] km."},
     FORMULA_KEY),
    ("calculated_formula", {**FORMULA_CONTENT, "formula": "distance / (time - time)"},
     {**FORMULA_KEY, "formula": "distance / (time - time)"}),
    # Numeric without a value / negative tolerance.
    ("calculated_numeric", NUMERIC_CONTENT,
     {"tolerance": 1, "tolerance_type": "absolute"}),
    ("calculated_numeric", NUMERIC_CONTENT,
     {"value": 5, "tolerance": -1, "tolerance_type": "absolute"}),
    # Hotspot without image / without a correct region / region off-image.
    ("hotspot", {**HOTSPOT_CONTENT, "image_url": ""}, HOTSPOT_KEY),
    ("hotspot", {**HOTSPOT_CONTENT, "regions": [
        {**r, "is_correct": False} for r in HOTSPOT_CONTENT["regions"]]},
     HOTSPOT_KEY),
    ("hotspot", {**HOTSPOT_CONTENT, "regions": [
        {"id": "r", "x": 90, "y": 0, "width": 20, "height": 10,
         "is_correct": True}]}, HOTSPOT_KEY),
    # Jumbled blank with one option / two correct / undefined blank.
    ("jumbled_sentence", {**JUMBLED_CONTENT, "blanks": [
        {"name": "animal", "options": [
            {"id": "a1", "text": "cat", "is_correct": True}]},
        JUMBLED_CONTENT["blanks"][1]]}, JUMBLED_KEY),
    ("jumbled_sentence", {**JUMBLED_CONTENT, "blanks": [
        {"name": "animal", "options": [
            {"id": "a1", "text": "cat", "is_correct": True},
            {"id": "a2", "text": "dog", "is_correct": True}]},
        JUMBLED_CONTENT["blanks"][1]]}, JUMBLED_KEY),
    ("jumbled_sentence", {**JUMBLED_CONTENT, "stem": "The [animal] sat."},
     JUMBLED_KEY),
])
def test_authoring_validation_rejects_broken_questions(
        instructor, bank, qtype, content, key):
    res = _author(_client(instructor), bank, qtype, content, key)
    assert res.status_code == 400, res.content
    assert not Question.objects.filter(question_type=qtype).exists()


# ── Hotspot image upload ──────────────────────────────────────────────

def test_hotspot_image_upload(instructor, student, bank, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    client = _client(instructor)
    res = client.post("/api/question-media/upload/", {
        "file": SimpleUploadedFile("panel.png", PNG_BYTES,
                                   content_type="image/png"),
    }, format="multipart")
    assert res.status_code == 201, res.content
    assert res.data["file_key"].startswith("question_media/")
    assert res.data["url"].endswith("panel.png")

    # Saving a hotspot question with that key links the media row.
    content = {**HOTSPOT_CONTENT,
               "image_url": res.data["url"],
               "image_file_key": res.data["file_key"]}
    res = _author(client, bank, "hotspot", content, HOTSPOT_KEY)
    assert res.status_code == 201, res.content
    media = QuestionMedia.objects.get(question_id=res.data["id"])
    assert media.media_type == "image"
    assert media.file_key == content["image_file_key"]

    # Students cannot upload; non-images are refused.
    res = _client(student).post("/api/question-media/upload/", {
        "file": SimpleUploadedFile("panel.png", PNG_BYTES,
                                   content_type="image/png"),
    }, format="multipart")
    assert res.status_code == 403
    res = client.post("/api/question-media/upload/", {
        "file": SimpleUploadedFile("notes.txt", b"hello",
                                   content_type="text/plain"),
    }, format="multipart")
    assert res.status_code == 400
    res = client.post("/api/question-media/upload/", {
        "file": SimpleUploadedFile("fake.png", b"not a png",
                                   content_type="image/png"),
    }, format="multipart")
    assert res.status_code == 400


# ── Import / export mapping ───────────────────────────────────────────

def test_numeric_gift_and_xml_round_trip(instructor, bank):
    from assessment.services.question_import_export import (
        export_questions,
        import_questions,
    )

    res = _author(_client(instructor), bank,
                  "calculated_numeric", NUMERIC_CONTENT, NUMERIC_KEY)
    assert res.status_code == 201, res.content

    gift = export_questions("gift", category=bank)
    assert "{#1013.25:2}" in gift
    created = import_questions(
        "Sea level pressure? {#1013.25:2}", "gift",
        category=bank, owner=instructor)
    assert created[0].question_type == "calculated_numeric"
    key = created[0].versions.get().answer_key.correct_answer
    assert key == {"value": 1013.25, "tolerance": 2.0,
                   "tolerance_type": "absolute"}

    xml = export_questions("xml", category=bank)
    assert 'type="numerical"' in xml
    assert "<tolerance>2</tolerance>" in xml
    created = import_questions(
        """<quiz><question type="numerical"><name><text>P</text></name>
        <questiontext format="html"><text>Pressure?</text></questiontext>
        <answer fraction="100"><text>1013.25</text>
        <tolerance>2</tolerance></answer></question></quiz>""",
        "xml", category=bank, owner=instructor)
    assert created[0].question_type == "calculated_numeric"
    assert created[0].versions.get().answer_key.correct_answer["value"] == 1013.25


def test_jumbled_exports_as_moodle_cloze(instructor, bank):
    from assessment.services.question_import_export import export_questions

    res = _author(_client(instructor), bank,
                  "jumbled_sentence", JUMBLED_CONTENT, JUMBLED_KEY)
    assert res.status_code == 201, res.content
    xml = export_questions("xml", category=bank)
    assert 'type="cloze"' in xml
    assert "{1:MULTICHOICE:=cat~dog}" in xml
    assert "{1:MULTICHOICE:=mat~roof}" in xml


# ── Full attempt through the API ──────────────────────────────────────

@pytest.fixture
def offering(instructor, student):
    inst = Institution.objects.create(name="P2 Inst", short_name="P2")
    session = AcademicSession.objects.create(
        institution=inst, name="2026", start_date="2026-01-01",
        end_date="2026-12-31", is_current=True)
    term = Term.objects.create(
        session=session, name="Fall 2026", code="P2",
        start_date="2026-09-01", end_date="2026-12-20",
        registration_open="2026-08-01", registration_close="2026-09-15",
        add_deadline="2026-09-10", drop_deadline="2026-09-20",
        grade_submission_deadline="2026-12-20")
    course = Course.objects.create(
        institution=inst, code="P2101", title="P2 Course", credits=3)
    off = CourseOffering.objects.create(
        course=course, term=term, section="01",
        instructor=instructor, status="open")
    Enrollment.objects.create(
        student=student, course_offering=off, status="active")
    return off


def _build_test(instructor, bank, offering):
    client = _client(instructor)
    versions = []
    for qtype, content, key in (
        ("calculated_formula", FORMULA_CONTENT, FORMULA_KEY),
        ("calculated_numeric", NUMERIC_CONTENT, NUMERIC_KEY),
        ("hotspot", HOTSPOT_CONTENT, HOTSPOT_KEY),
        ("jumbled_sentence", JUMBLED_CONTENT, JUMBLED_KEY),
    ):
        res = _author(client, bank, qtype, content, key)
        assert res.status_code == 201, res.content
        versions.append(_version(res.data["id"]))
    assessment = Assessment.objects.create(
        course_offering=offering, title="P2 Test", status="published",
        created_by=instructor, max_attempts=3)
    for index, version in enumerate(versions, start=1):
        AssessmentSlot.objects.create(
            assessment=assessment, slot_number=index, sort_order=index,
            reference_mode="specific", question_version=version,
            max_mark="5.00")
    return assessment


def test_full_attempt_all_four_types(instructor, student, bank, offering):
    assessment = _build_test(instructor, bank, offering)
    sclient = _client(student)
    res = sclient.post("/api/attempts/start/",
                       {"assessment_id": assessment.id}, format="json")
    assert res.status_code == 201, res.content
    attempt_id = res.data["id"]

    layout = sclient.get(f"/api/attempts/{attempt_id}/layout/")
    assert layout.status_code == 200
    slots = layout.data["pages"][0]["slots"]
    assert [s["question"]["question_type"] for s in slots] == [
        "calculated_formula", "calculated_numeric",
        "hotspot", "jumbled_sentence"]
    blob = str(slots)
    for leak in ("distance / time", "is_correct", "1013", "regions"):
        assert leak not in blob
    values = slots[0]["question"]["content"]["variable_values"]
    expected_speed = values["distance"] / values["time"]

    # Resume shows identical generated values.
    layout2 = sclient.get(f"/api/attempts/{attempt_id}/layout/")
    assert layout2.data["pages"][0]["slots"][0]["question"]["content"][
        "variable_values"] == values

    res = sclient.post(f"/api/attempts/{attempt_id}/page/1/save/", {
        "idempotency_key": "p2-save-1",
        "answers": [
            {"slot_number": 1, "answer_data": {"value": expected_speed}},
            {"slot_number": 2, "answer_data": {"value": 1014}},
            {"slot_number": 3, "answer_data": {"x": 20, "y": 20}},
            # One of two blanks right -> half of 5 points.
            {"slot_number": 4, "answer_data": {
                "selections": {"animal": "a1", "place": "p2"}}},
        ],
    }, format="json")
    assert res.status_code == 200, res.content
    res = sclient.post(f"/api/attempts/{attempt_id}/submit/",
                       {"idempotency_key": "p2-submit-1"}, format="json")
    assert res.status_code == 200, res.content
    assert res.data["grading"]["pending_manual"] == 0
    assert res.data["total_score"] == "17.50"
    assert res.data["percentage"] == "87.50"

    # Second attempt, everything wrong -> zero, still fully auto-graded.
    res = sclient.post("/api/attempts/start/",
                       {"assessment_id": assessment.id}, format="json")
    assert res.status_code == 201, res.content
    attempt_id = res.data["id"]
    res = sclient.post(f"/api/attempts/{attempt_id}/page/1/save/", {
        "idempotency_key": "p2-save-2",
        "answers": [
            {"slot_number": 1, "answer_data": {"value": 1}},
            {"slot_number": 2, "answer_data": {"value": 900}},
            {"slot_number": 3, "answer_data": {"x": 70, "y": 20}},
            {"slot_number": 4, "answer_data": {
                "selections": {"animal": "a2", "place": "p2"}}},
        ],
    }, format="json")
    assert res.status_code == 200, res.content
    res = sclient.post(f"/api/attempts/{attempt_id}/submit/",
                       {"idempotency_key": "p2-submit-2"}, format="json")
    assert res.status_code == 200, res.content
    assert res.data["total_score"] == "0.00"
    assert res.data["percentage"] == "0.00"
