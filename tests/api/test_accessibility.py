"""
Accessibility checker tests — Ally-style scoring (WCAG 2.2 AA).

Blackboard parity row #23 (docs/compare/blackboard-gap-analysis.md;
docs/lms-upgrade/PHASE-1-FOUNDATION.md Sprint 6 task 3).

Covers:
  * Service unit checks — HTML rich text, uploaded documents,
    alternative-format inventories, scoring/dedup helpers
  * API behavior — staff POST (201 + audit trail), student 403,
    latest-report retrieval, alternative-format inventory,
    validation errors, authentication
"""
import datetime
import io
import zipfile
import uuid

import pytest
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser
from academic.models import ContentAccessibilityReport
from academic.services import accessibility_service

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

CHECK_URL = "/api/content/accessibility-check/"
FORMATS_URL = "/api/content/{pk}/alternative-formats/"


# ── Fixtures & helpers ───────────────────────────────────────────────

def _user(email_prefix, role, **extra):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{email_prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=extra.pop("first_name", email_prefix.title()),
        last_name=extra.pop("last_name", "Tester"),
        role=role,
        is_active=True,
        **extra,
    )


@pytest.fixture
def instructor(db):
    return _user("alinstructor", "instructor")


@pytest.fixture
def institution_admin(db):
    return _user("aladmin", "institution_admin", is_staff=True)


@pytest.fixture
def student(db):
    return _user("alstudent", "student")


@pytest.fixture
def other_student(db):
    return _user("alother", "student")


@pytest.fixture
def env(db, instructor, student, other_student):
    """Offering + enrollment + module with three content items."""
    from academic.models.course import Course, CourseOffering, CourseModule, ContentItem
    from academic.models.enrollment import Enrollment
    from academic.models.institution import Institution, AcademicSession, Term

    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(
        name=f"AL Inst {suffix}", short_name=f"AL{suffix}"
    )
    session = AcademicSession.objects.create(
        institution=inst, name="2026",
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 12, 31), is_current=True,
    )
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"FA{suffix}",
        start_date=datetime.date(2026, 9, 1),
        end_date=datetime.date(2026, 12, 20),
        registration_open=datetime.date(2026, 8, 1),
        registration_close=datetime.date(2026, 9, 15),
        add_deadline=datetime.date(2026, 9, 10),
        drop_deadline=datetime.date(2026, 9, 20),
        grade_submission_deadline=datetime.date(2026, 12, 20),
    )
    course = Course.objects.create(
        code=f"AL{suffix}", title="Accessibility 101",
        institution=inst, credits=3,
    )
    off = CourseOffering.objects.create(
        course=course, term=term, section="01", instructor=instructor,
        status="open", capacity=30,
    )
    Enrollment.objects.create(
        student=student, course_offering=off, status="active",
        enrollment_source="test",
    )
    mod = CourseModule.objects.create(
        course=course, title="Module 1", order=1, is_published=True,
    )
    # One missing alt text on purpose — gives the HTML check work to do.
    rich = ContentItem.objects.create(
        module=mod, title="Intro Reading", content_type="rich_text",
        order=1, is_published=True,
        body="<h1>Welcome</h1><p>See <img src=\"pic.png\"> below</p>",
        duration_minutes=10,
    )
    doc = ContentItem.objects.create(
        module=mod, title="Handout", content_type="document",
        order=2, is_published=True,
    )
    video = ContentItem.objects.create(
        module=mod, title="Lecture video", content_type="video_link",
        order=3, is_published=True,
        video_url="https://example.com/lecture.mp4",
        duration_minutes=45,
    )
    return {
        "institution": inst, "term": term, "course": course,
        "offering": off, "module": mod,
        "rich": rich, "doc": doc, "video": video,
    }


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


class _FakeStorage:
    """In-memory stand-in for Django's default file storage."""

    def __init__(self, data):
        self._data = data

    def open(self, name, mode="rb"):
        return io.BytesIO(self._data)


class _FakeFieldFile:
    """Minimal stand-in for a FileField's FieldFile value."""

    def __init__(self, name, data):
        self.name = name
        self.storage = _FakeStorage(data)


def _minimal_docx(with_table=False):
    """Build the smallest valid .docx package in memory."""
    body = '<w:p><w:r><w:t>Hello</w:t></w:r></w:p>'
    if with_table:
        body += (
            '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>cell</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
            '<w:p><w:r><w:t>after</w:t></w:r></w:p>'
        )
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f'<w:body>{body}</w:body></w:document>'
    )
    content_types = (
        '<?xml version="1.0"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '</Types>'
    )
    rels = (
        '<?xml version="1.0"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '</Relationships>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", document)
    return buf.getvalue()


# ── Service: HTML checks ───────────────────────────────────────────────

class TestHTMLChecks:
    def test_missing_alt_text_is_error(self, env):
        result = accessibility_service.check_content_item(env["rich"])
        assert result["check_type"] == "html"
        codes = {i["code"]: i for i in result["issues"]}
        assert codes["missing-alt-text"]["severity"] == "error"
        assert "selector" in codes["missing-alt-text"]

    def test_clean_body_scores_100(self, env):
        env["rich"].body = (
            "<h1>Title</h1><p>Clean <a href=\"/x\">descriptive link</a></p>"
        )
        env["rich"].save()
        result = accessibility_service.check_content_item(env["rich"])
        assert result["issues"] == []
        assert result["score"] == 100
        assert result["suggestions"] == []

    def test_empty_body_info(self):
        issues = accessibility_service.check_html("")
        assert issues[0]["code"] == "empty-body"
        assert issues[0]["severity"] == "info"

    def test_heading_skip_and_missing_h1(self):
        issues = accessibility_service.check_html("<h2>Sub</h2><h4>Deeper</h4>")
        codes = [i["code"] for i in issues]
        assert "missing-h1" in codes
        assert "heading-level-skipped" in codes

    def test_empty_heading_warning(self):
        issues = accessibility_service.check_html("<h1></h1>")
        assert any(i["code"] == "empty-heading" for i in issues)

    def test_table_without_th_is_error(self):
        issues = accessibility_service.check_html(
            "<table><tr><td>1</td></tr></table>"
        )
        codes = [i["code"] for i in issues]
        assert "table-missing-headers" in codes
        assert "table-missing-caption" in codes

    def test_table_with_scoped_th_and_caption_is_clean(self):
        html = (
            "<table><caption>Scores</caption>"
            "<tr><th scope=\"col\">A</th></tr>"
            "<tr><td>1</td></tr></table>"
        )
        issues = accessibility_service.check_html(html)
        assert [i for i in issues if i["code"].startswith("table")] == []

    def test_vague_link_text_warning(self):
        issues = accessibility_service.check_html(
            "<p><a href=\"/x\">click here</a></p>"
        )
        assert any(i["code"] == "vague-link-text" for i in issues)

    def test_empty_link_text_error(self):
        issues = accessibility_service.check_html("<p><a href=\"/x\"></a></p>")
        assert any(i["code"] == "empty-link-text" for i in issues)

    def test_iframe_missing_title(self):
        issues = accessibility_service.check_html(
            "<iframe src=\"https://example.com\"></iframe>"
        )
        assert any(i["code"] == "iframe-missing-title" for i in issues)

    def test_media_without_captions(self):
        issues = accessibility_service.check_html(
            "<video src=\"v.mp4\"></video>"
        )
        assert any(i["code"] == "media-missing-captions" for i in issues)

    def test_duration_warnings(self):
        issues = accessibility_service.check_html(
            "<p>hi</p>", content_type="video_link"
        )
        assert any(i["code"] == "duration-missing" for i in issues)
        issues = accessibility_service.check_html(
            "<p>hi</p>", duration_minutes=45, content_type="video_link"
        )
        assert any(i["code"] == "duration-too-long" for i in issues)

    def test_low_contrast_warning(self):
        # #777 on #eee ≈ 3.86:1 — below AA for normal text.
        issues = accessibility_service.check_html(
            '<p style="color:#777777;background-color:#eeeeee">txt</p>'
        )
        low = [i for i in issues if i["code"] == "low-contrast"]
        assert low and low[0]["severity"] == "warning"

    def test_low_contrast_error_below_3(self):
        # #999 on white ≈ 2.85:1.
        issues = accessibility_service.check_html(
            '<p style="color:#999999;background:#ffffff">txt</p>'
        )
        low = [i for i in issues if i["code"] == "low-contrast"]
        assert low and low[0]["severity"] == "error"

    def test_good_contrast_not_flagged(self):
        issues = accessibility_service.check_html(
            '<p style="color:#000000;background-color:#ffffff">txt</p>'
        )
        assert [i for i in issues if i["code"] == "low-contrast"] == []

    def test_malformed_html_does_not_crash(self):
        issues = accessibility_service.check_html(
            "<p>unclosed <b>bold <img src=x.png>"
        )
        assert isinstance(issues, list)


# ── Service: document checks ─────────────────────────────────────────

class TestDocumentChecks:
    def test_document_item_without_file_reports_error(self, env):
        result = accessibility_service.check_content_item(env["doc"])
        assert result["check_type"] == "document"
        assert any(i["code"] == "document-missing" for i in result["issues"])

    def test_docx_table_without_header_row(self):
        field = _FakeFieldFile("notes.docx", _minimal_docx(with_table=True))
        issues = accessibility_service.check_document(field)
        assert any(
            i["code"] == "table-missing-headers" for i in issues
        )

    def test_docx_with_header_row_is_clean(self):
        data = _minimal_docx(with_table=True).replace(
            b"<w:tr>",
            b'<w:tr><w:trPr><w:tblHeader/></w:trPr>',
            1,
        )
        field = _FakeFieldFile("notes.docx", data)
        issues = accessibility_service.check_document(field)
        assert [i for i in issues if i["code"] == "table-missing-headers"] == []

    def test_invalid_docx_package(self):
        field = _FakeFieldFile("bad.docx", b"not a zip at all")
        issues = accessibility_service.check_document(field)
        assert any(i["code"] == "docx-invalid" for i in issues)

    def test_empty_upload(self):
        field = _FakeFieldFile("empty.txt", b"")
        issues = accessibility_service.check_document(field)
        assert any(i["code"] == "document-empty" for i in issues)

    def test_plain_text_clean(self):
        field = _FakeFieldFile("notes.txt", b"Some notes")
        assert accessibility_service.check_document(field) == []

    def test_unsupported_extension(self):
        field = _FakeFieldFile("image.png", b"\x89PNG\r\n\x1a\n")
        issues = accessibility_service.check_document(field)
        assert any(i["code"] == "unsupported-format" for i in issues)

    def test_pdf_without_text_is_scanned_warning(self):
        field = _FakeFieldFile("scan.pdf", b"%PDF-1.4\n%%EOF")
        issues = accessibility_service.check_document(field)
        assert any(i["code"] == "pdf-no-extractable-text" for i in issues)

    def test_pdf_not_a_pdf(self):
        field = _FakeFieldFile("fake.pdf", b"%DOC")
        issues = accessibility_service.check_document(field)
        assert any(i["code"] == "pdf-invalid" for i in issues)


# ── Service: scoring helpers ─────────────────────────────────────────

class TestScoring:
    def test_score_deductions(self):
        from academic.services.accessibility_service import (
            _compute_score, _issue,
        )
        issues = [
            _issue("error", "a", "m"),
            _issue("warning", "b", "m"),
            _issue("info", "c", "m"),
        ]
        assert _compute_score(issues) == 100 - 15 - 5 - 2

    def test_score_floor_is_zero(self):
        from academic.services.accessibility_service import (
            _compute_score, _issue,
        )
        assert _compute_score([_issue("error", "a", "m")] * 20) == 0

    def test_dedupe(self):
        from academic.services.accessibility_service import (
            _dedupe, _issue,
        )
        i = _issue("error", "c", "m", selector="img", line=1)
        assert len(_dedupe([i, dict(i)])) == 1


# ── Service: alternative formats ─────────────────────────────────────

class TestAlternativeFormats:
    def test_rich_text_formats(self, env):
        by = {f["format"]: f for f in accessibility_service.alternative_formats(env["rich"])}
        assert by["semantic_html"]["available"] is True
        assert by["plain_text"]["available"] is True
        assert by["epub"]["available"] is False
        assert "reason" in by["epub"]

    def test_video_formats_include_transcript(self, env):
        by = {f["format"]: f for f in accessibility_service.alternative_formats(env["video"])}
        assert by["transcript"]["available"] is False
        # 45-minute media → chapter markers recommended
        assert "chapter_markers" in by

    def test_document_formats(self, env):
        by = {f["format"]: f for f in accessibility_service.alternative_formats(env["doc"])}
        assert by["original_download"]["available"] is False

    def test_link_formats(self, env):
        env["rich"].content_type = "link"
        env["rich"].external_url = "https://example.com"
        env["rich"].save()
        fmts = accessibility_service.alternative_formats(env["rich"])
        assert fmts[0]["format"] == "original_link"
        assert fmts[0]["available"] is True


# ── API: POST /api/content/accessibility-check/ ─────────────────────

class TestAccessibilityCheckAPI:
    def test_staff_post_creates_report(self, env, instructor):
        c = _client(instructor)
        resp = c.post(CHECK_URL, {"content_item_id": env["rich"].id}, format="json")
        assert resp.status_code == 201
        data = resp.data
        assert data["content_item"] == env["rich"].id
        assert data["check_type"] == "html"
        assert 0 <= data["score"] <= 100
        assert data["has_errors"] is True
        assert data["error_count"] >= 1
        assert ContentAccessibilityReport.objects.filter(
            content_item=env["rich"]
        ).exists()

    def test_institution_admin_can_post(self, env, institution_admin):
        c = _client(institution_admin)
        resp = c.post(CHECK_URL, {"content_item_id": env["rich"].id}, format="json")
        assert resp.status_code == 201

    def test_check_is_audited(self, env, instructor):
        from communications.models import AuditEvent

        c = _client(instructor)
        resp = c.post(CHECK_URL, {"content_item_id": env["rich"].id}, format="json")
        assert resp.status_code == 201
        assert AuditEvent.objects.filter(
            action="content.accessibility_checked",
            target_id=str(env["rich"].id),
        ).exists()

    def test_report_includes_checker_name(self, env, instructor):
        c = _client(instructor)
        resp = c.post(CHECK_URL, {"content_item_id": env["rich"].id}, format="json")
        assert resp.status_code == 201
        assert resp.data["checked_by"] == instructor.id
        assert resp.data["checked_by_name"]

    def test_document_item_auto_detects_document_check(self, env, instructor):
        c = _client(instructor)
        resp = c.post(CHECK_URL, {"content_item_id": env["doc"].id}, format="json")
        assert resp.status_code == 201
        assert resp.data["check_type"] == "document"

    def test_student_cannot_post(self, env, student):
        c = _client(student)
        resp = c.post(CHECK_URL, {"content_item_id": env["rich"].id}, format="json")
        assert resp.status_code == 403

    def test_post_missing_content_item_id(self, instructor):
        resp = _client(instructor).post(CHECK_URL, {}, format="json")
        assert resp.status_code == 400

    def test_post_non_integer_content_item_id(self, instructor):
        resp = _client(instructor).post(
            CHECK_URL, {"content_item_id": "abc"}, format="json"
        )
        assert resp.status_code == 400

    def test_post_unknown_content_item(self, instructor):
        resp = _client(instructor).post(
            CHECK_URL, {"content_item_id": 999999}, format="json"
        )
        assert resp.status_code == 404

    def test_document_check_on_rich_text_rejected(self, env, instructor):
        resp = _client(instructor).post(
            CHECK_URL,
            {"content_item_id": env["rich"].id, "check_type": "document"},
            format="json",
        )
        assert resp.status_code == 400

    def test_invalid_check_type_rejected(self, env, instructor):
        resp = _client(instructor).post(
            CHECK_URL,
            {"content_item_id": env["rich"].id, "check_type": "bogus"},
            format="json",
        )
        assert resp.status_code == 400

    def test_unauthenticated_rejected(self, env):
        # require_perm fires at the method level, so an anonymous
        # request may be denied with 403 before DRF's 401 —
        # both are valid denials (see tests/api/test_viewsets.py).
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        resp = c.get(CHECK_URL, {"content_item_id": 1})
        assert resp.status_code in (401, 403)
        resp = c.post(CHECK_URL, {"content_item_id": 1}, format="json")
        assert resp.status_code in (401, 403)


# ── API: GET latest report ───────────────────────────────────────────

class TestLatestReportAPI:
    def test_student_get_latest_report(self, env, instructor, student):
        _client(instructor).post(
            CHECK_URL, {"content_item_id": env["rich"].id}, format="json"
        )
        resp = _client(student).get(
            CHECK_URL, {"content_item_id": env["rich"].id}
        )
        assert resp.status_code == 200
        assert resp.data["content_item"] == env["rich"].id
        assert "issues" in resp.data

    def test_latest_returns_most_recent(self, env, instructor):
        c = _client(instructor)
        first = c.post(CHECK_URL, {"content_item_id": env["rich"].id}, format="json")
        # Re-check creates a new immutable row, not an update.
        second = c.post(CHECK_URL, {"content_item_id": env["rich"].id}, format="json")
        assert ContentAccessibilityReport.objects.filter(
            content_item=env["rich"]
        ).count() == 2
        resp = c.get(CHECK_URL, {"content_item_id": env["rich"].id})
        assert resp.data["id"] == second.data["id"]
        assert resp.data["id"] != first.data["id"]

    def test_no_report_yet_404(self, env, student):
        resp = _client(student).get(
            CHECK_URL, {"content_item_id": env["rich"].id}
        )
        assert resp.status_code == 404

    def test_requires_content_item_id(self, student):
        resp = _client(student).get(CHECK_URL)
        assert resp.status_code == 400

    def test_unknown_content_item_404(self, student):
        resp = _client(student).get(CHECK_URL, {"content_item_id": 999999})
        assert resp.status_code == 404

    def test_non_enrolled_student_denied(self, env, other_student):
        resp = _client(other_student).get(
            CHECK_URL, {"content_item_id": env["rich"].id}
        )
        assert resp.status_code == 403

    def test_staff_sees_report_for_any_item(self, env, instructor):
        _client(instructor).post(
            CHECK_URL, {"content_item_id": env["rich"].id}, format="json"
        )
        resp = _client(instructor).get(
            CHECK_URL, {"content_item_id": env["rich"].id}
        )
        assert resp.status_code == 200


# ── API: GET /api/content/{id}/alternative-formats/ ─────────────────

class TestAlternativeFormatsAPI:
    def test_student_get_formats(self, env, student):
        resp = _client(student).get(FORMATS_URL.format(pk=env["rich"].id))
        assert resp.status_code == 200
        data = resp.data
        assert data["content_item"] == env["rich"].id
        assert data["content_type"] == "rich_text"
        assert data["title"] == "Intro Reading"
        assert len(data["formats"]) > 0
        assert all("format" in f and "label" in f for f in data["formats"])

    def test_document_formats_endpoint(self, env, student):
        resp = _client(student).get(FORMATS_URL.format(pk=env["doc"].id))
        assert resp.status_code == 200
        assert resp.data["content_type"] == "document"

    def test_non_enrolled_student_denied(self, env, other_student):
        resp = _client(other_student).get(FORMATS_URL.format(pk=env["rich"].id))
        assert resp.status_code == 403

    def test_unknown_content_item_404(self, student):
        resp = _client(student).get(FORMATS_URL.format(pk=999999))
        assert resp.status_code == 404

    def test_unauthenticated_rejected(self, env):
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        resp = c.get(FORMATS_URL.format(pk=env["rich"].id))
        assert resp.status_code in (401, 403)
