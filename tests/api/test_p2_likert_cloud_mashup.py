"""P2 items 2/6/10: Likert feedback (E7), cloud picker (C4), mashups (C10)."""
import uuid
from datetime import date

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from academic.services import external_content_service as svc
from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
PASSWORD = "testpass123"  # noqa: S105 - test fixture credential


def _user(prefix, role):
    return CustomUser.objects.create_user(
        email=f"{prefix}_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password=PASSWORD, first_name=prefix.title(), last_name="Tester",
        role=role, is_active=True,
    )


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


@pytest.fixture
def instructor(db):
    return _user("p2instructor", "instructor")


@pytest.fixture
def student(db):
    return _user("p2student", "student")


@pytest.fixture
def setup(db, instructor, student):
    from academic.models import (
        AcademicSession, Course, CourseModule, CourseOffering, Enrollment,
        Institution, Term,
    )
    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(
        name=f"P2 Inst {suffix}", short_name=f"P2{suffix}")
    session = AcademicSession.objects.create(
        institution=inst, name="2026", start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31), is_current=True)
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"P2{suffix}",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 20),
        registration_open=date(2026, 8, 1), registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 10), drop_deadline=date(2026, 9, 20),
        grade_submission_deadline=date(2026, 12, 20))
    course = Course.objects.create(
        institution=inst, code=f"P2C{suffix}", title="P2 Course", credits=3)
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01",
        instructor=instructor, status="open")
    Enrollment.objects.create(
        student=student, course_offering=offering, status="active")
    module = CourseModule.objects.create(course=course, title="Week 1")
    return {"course": course, "offering": offering, "module": module}


# ---------------------------------------------------------------------------
# Likert (E7)
# ---------------------------------------------------------------------------

class TestLikert:
    def _feedback_with_likert(self, instructor, setup, **question_extra):
        c = _client(instructor)
        r = c.post("/api/feedbacks/", {
            "offering": setup["offering"].id, "title": "Course survey",
        }, format="json")
        assert r.status_code == 201, r.content
        feedback_id = r.data["id"]
        payload = {
            "feedback": feedback_id,
            "text": "The course pace was right.",
            "question_type": "likert",
            "required": True,
            **question_extra,
        }
        r = c.post("/api/feedback-questions/", payload, format="json")
        assert r.status_code == 201, r.content
        return feedback_id, r.data

    def test_defaults_and_custom_labels(self, instructor, setup):
        _fid, q = self._feedback_with_likert(instructor, setup)
        assert q["likert_points"] == 5
        assert q["likert_min_label"] == "Strongly disagree"
        assert q["likert_max_label"] == "Strongly agree"

        _fid, q = self._feedback_with_likert(
            instructor, setup, likert_points=7,
            likert_min_label="Never", likert_max_label="Always")
        assert q["likert_points"] == 7
        assert q["likert_min_label"] == "Never"
        assert q["likert_max_label"] == "Always"

    def test_invalid_points_rejected(self, instructor, setup):
        c = _client(instructor)
        r = c.post("/api/feedbacks/", {
            "offering": setup["offering"].id, "title": "Bad scale",
        }, format="json")
        feedback_id = r.data["id"]
        for points in (1, 11):
            r = c.post("/api/feedback-questions/", {
                "feedback": feedback_id, "text": "Q?",
                "question_type": "likert", "likert_points": points,
            }, format="json")
            assert r.status_code == 400, r.content

    def test_answer_validation_and_aggregation(
            self, instructor, student, setup):
        feedback_id, q = self._feedback_with_likert(instructor, setup)
        sc = _client(student)
        # Out-of-range and non-integer points are rejected.
        for bad in (0, 6, 2.5, "high"):
            r = sc.post(f"/api/feedbacks/{feedback_id}/submit/", {
                "answers": [{"question": q["id"], "number": bad}],
            }, format="json")
            assert r.status_code == 400, (bad, r.content)
        r = sc.post(f"/api/feedbacks/{feedback_id}/submit/", {
            "answers": [{"question": q["id"], "number": 4}],
        }, format="json")
        assert r.status_code == 200, r.content

        # A second respondent via the service-level model path.
        from academic.models import Feedback, FeedbackAnswer, FeedbackResponse
        other = _user("p2other", "student")
        from academic.models import Enrollment
        Enrollment.objects.create(
            student=other, course_offering=setup["offering"], status="active")
        r = _client(other).post(f"/api/feedbacks/{feedback_id}/submit/", {
            "answers": [{"question": q["id"], "value": "2"}],
        }, format="json")
        assert r.status_code == 200, r.content
        assert FeedbackAnswer.objects.filter(question_id=q["id"]).count() == 2
        assert FeedbackResponse.objects.filter(
            feedback=Feedback.objects.get(id=feedback_id)).count() == 2

        r = _client(instructor).get(f"/api/feedbacks/{feedback_id}/results/")
        assert r.status_code == 200, r.content
        row = r.data["questions"][0]
        assert row["likert"]["points"] == 5
        assert row["likert"]["mean"] == 3.0
        dist = {d["point"]: d for d in row["likert"]["distribution"]}
        assert dist[2]["count"] == 1 and dist[2]["percent"] == 50.0
        assert dist[4]["count"] == 1
        assert dist[1]["count"] == 0
        assert row["average"] == 3.0


# ---------------------------------------------------------------------------
# Cloud storage (C4)
# ---------------------------------------------------------------------------

CLOUD_ENV = [
    "GOOGLE_DRIVE_CLIENT_ID", "GOOGLE_DRIVE_API_KEY",
    "ONEDRIVE_CLIENT_ID", "DROPBOX_APP_KEY",
]


@pytest.fixture
def no_cloud_env(monkeypatch):
    for var in CLOUD_ENV + ["YOUTUBE_API_KEY"]:
        monkeypatch.delenv(var, raising=False)


class TestCloudProviders:
    def test_unconfigured_state(self, instructor, no_cloud_env):
        r = _client(instructor).get("/api/cloud-storage/providers/")
        assert r.status_code == 200, r.content
        providers = {p["id"]: p for p in r.data["providers"]}
        assert set(providers) == {"google_drive", "onedrive", "dropbox"}
        for provider in providers.values():
            assert provider["configured"] is False
            assert provider["missing_env"]
            assert provider["config"] == {}

    def test_configured_state_exposes_public_ids_only(
            self, instructor, no_cloud_env, monkeypatch):
        monkeypatch.setenv("DROPBOX_APP_KEY", "app-key-123")
        monkeypatch.setenv("GOOGLE_DRIVE_CLIENT_ID", "client-123")
        # API key still missing -> Drive stays unconfigured, no partial config.
        r = _client(instructor).get("/api/cloud-storage/providers/")
        providers = {p["id"]: p for p in r.data["providers"]}
        assert providers["dropbox"]["configured"] is True
        assert providers["dropbox"]["config"] == {"app_key": "app-key-123"}
        assert providers["google_drive"]["configured"] is False
        assert providers["google_drive"]["missing_env"] == [
            "GOOGLE_DRIVE_API_KEY"]
        assert providers["google_drive"]["config"] == {}


class TestCloudAttach:
    def test_attach_to_module_creates_link_item(
            self, instructor, setup, no_cloud_env):
        r = _client(instructor).post("/api/cloud-storage/attach/", {
            "provider": "google_drive",
            "url": "https://drive.google.com/file/d/abc123/view",
            "name": "Syllabus.pdf",
            "mime_type": "application/pdf",
            "module_id": setup["module"].id,
        }, format="json")
        assert r.status_code == 201, r.content
        assert r.data["content_type"] == "link"
        assert r.data["external_url"].startswith("https://drive.google.com/")
        assert r.data["source_provider"] == "google_drive"
        assert r.data["source_mime_type"] == "application/pdf"
        assert r.data["title"] == "Syllabus.pdf"

    def test_provider_detected_from_url(self, instructor, setup):
        r = _client(instructor).post("/api/cloud-storage/attach/", {
            "url": "https://www.dropbox.com/s/xyz/notes.docx?dl=0",
            "module_id": setup["module"].id,
        }, format="json")
        assert r.status_code == 201, r.content
        assert r.data["source_provider"] == "dropbox"

    def test_host_mismatch_and_http_rejected(self, instructor, setup):
        c = _client(instructor)
        for payload in (
            {"provider": "google_drive",
             "url": "https://evil.example.com/file",
             "module_id": setup["module"].id},
            {"provider": "dropbox",
             "url": "http://www.dropbox.com/s/xyz",
             "module_id": setup["module"].id},
            {"provider": "box",
             "url": "https://app.box.com/s/xyz",
             "module_id": setup["module"].id},
        ):
            r = c.post("/api/cloud-storage/attach/", payload, format="json")
            assert r.status_code == 400, (payload, r.content)

    def test_student_cannot_attach_to_module(self, student, setup):
        r = _client(student).post("/api/cloud-storage/attach/", {
            "provider": "onedrive",
            "url": "https://onedrive.live.com/view.aspx?id=1",
            "name": "Slides",
            "module_id": setup["module"].id,
        }, format="json")
        assert r.status_code == 403, r.content

    def test_attach_to_own_submission(self, instructor, student, setup):
        from academic.models import Assignment, AssignmentSubmission
        assignment = Assignment.objects.create(
            offering=setup["offering"], title="Essay")
        submission = AssignmentSubmission.objects.create(
            assignment=assignment, student=student, status="draft")
        r = _client(student).post("/api/cloud-storage/attach/", {
            "provider": "onedrive",
            "url": "https://1drv.ms/w/s!abc",
            "name": "Essay.docx",
            "mime_type": "application/vnd.openxmlformats-officedocument"
                         ".wordprocessingml.document",
            "submission_id": submission.id,
        }, format="json")
        assert r.status_code == 201, r.content
        assert r.data["attachment"]["provider"] == "onedrive"
        submission.refresh_from_db()
        assert submission.files[0]["name"] == "Essay.docx"
        assert submission.files[0]["source"] == "cloud"

        # Another student cannot attach to someone else's submission.
        other = _user("p2intruder", "student")
        r = _client(other).post("/api/cloud-storage/attach/", {
            "provider": "onedrive",
            "url": "https://1drv.ms/w/s!abc",
            "submission_id": submission.id,
        }, format="json")
        assert r.status_code == 403, r.content

    def test_exactly_one_target(self, instructor, setup):
        r = _client(instructor).post("/api/cloud-storage/attach/", {
            "provider": "dropbox",
            "url": "https://www.dropbox.com/s/xyz",
        }, format="json")
        assert r.status_code == 400, r.content


# ---------------------------------------------------------------------------
# Mashups (C10)
# ---------------------------------------------------------------------------

class TestYouTubeSearch:
    def test_unconfigured_is_503_no_fake_results(
            self, instructor, no_cloud_env):
        r = _client(instructor).get(
            "/api/mashups/youtube/search/", {"q": "aviation"})
        assert r.status_code == 503, r.content
        assert r.data["configured"] is False
        assert r.data["missing_env"] == ["YOUTUBE_API_KEY"]
        assert r.data["results"] == []

    def test_search_parses_api_response(
            self, instructor, no_cloud_env, monkeypatch):
        monkeypatch.setenv("YOUTUBE_API_KEY", "key-123")
        seen = {}

        def fake_fetch(url, timeout=8):
            seen["url"] = url
            return {"items": [{
                "id": {"videoId": "dQw4w9WgXcQ"},
                "snippet": {
                    "title": "A video", "description": "desc",
                    "channelTitle": "Chan", "publishedAt": "2020-01-01",
                    "thumbnails": {"medium": {"url": "https://i.ytimg.com/x.jpg"}},
                },
            }, {"id": {}, "snippet": {}}]}

        monkeypatch.setattr(svc, "_fetch_json", fake_fetch)
        r = _client(instructor).get(
            "/api/mashups/youtube/search/", {"q": "aviation safety"})
        assert r.status_code == 200, r.content
        assert "googleapis.com/youtube/v3/search" in seen["url"]
        assert len(r.data["results"]) == 1
        result = r.data["results"][0]
        assert result["video_id"] == "dQw4w9WgXcQ"
        assert result["embed_url"].endswith("/embed/dQw4w9WgXcQ")


class TestOEmbed:
    def setup_method(self):
        cache.clear()

    def test_allowlisted_preview_drops_html_and_caches(
            self, instructor, monkeypatch):
        calls = []

        def fake_fetch(url, timeout=6):
            calls.append(url)
            return {
                "title": "Never Gonna", "author_name": "Rick",
                "type": "video",
                "thumbnail_url": "https://i.ytimg.com/vi/x/hq.jpg",
                "html": "<iframe src='https://evil.example'></iframe>",
            }

        monkeypatch.setattr(svc, "_fetch_json", fake_fetch)
        url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        c = _client(instructor)
        r = c.get("/api/mashups/oembed/", {"url": url})
        assert r.status_code == 200, r.content
        assert r.data["provider"] == "youtube"
        assert r.data["title"] == "Never Gonna"
        assert r.data["embed_url"] == (
            "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ")
        assert "html" not in r.data
        assert calls[0].startswith("https://www.youtube.com/oembed?")
        # Second call is served from cache.
        r = c.get("/api/mashups/oembed/", {"url": url})
        assert r.status_code == 200
        assert len(calls) == 1

    def test_non_allowlisted_host_rejected_ssrf(
            self, instructor, monkeypatch):
        def fail_fetch(url, timeout=6):  # pragma: no cover - must not run
            raise AssertionError("fetch attempted for disallowed host")

        monkeypatch.setattr(svc, "_fetch_json", fail_fetch)
        c = _client(instructor)
        for url in (
            "https://169.254.169.254/latest/meta-data/",
            "https://evil.example.com/watch?v=x",
            "http://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "https://youtube.com.evil.example.com/watch?v=x",
        ):
            r = c.get("/api/mashups/oembed/", {"url": url})
            assert r.status_code == 400, (url, r.content)


class TestMashupEmbed:
    def test_youtube_embed_creates_video_item(self, instructor, setup):
        r = _client(instructor).post("/api/mashups/embed/", {
            "module_id": setup["module"].id,
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "title": "Intro video",
        }, format="json")
        assert r.status_code == 201, r.content
        assert r.data["content_type"] == "video_embed"
        assert r.data["source_provider"] == "youtube"
        assert "dQw4w9WgXcQ" in r.data["video_url"]

    def test_non_allowlisted_embed_rejected(self, instructor, setup):
        r = _client(instructor).post("/api/mashups/embed/", {
            "module_id": setup["module"].id,
            "url": "https://evil.example.com/embed/1",
        }, format="json")
        assert r.status_code == 400, r.content

    def test_student_cannot_embed(self, student, setup):
        r = _client(student).post("/api/mashups/embed/", {
            "module_id": setup["module"].id,
            "url": "https://vimeo.com/123456",
        }, format="json")
        assert r.status_code == 403, r.content
