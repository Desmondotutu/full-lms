"""
Phase F tests — the "what is left" bundle.

Roadmap items covered (TEST_FINDINGS.md §7):
- Page breaks (gap-analysis row #28): section pages endpoint + snapshot hint
- SCORM runtime + rollup analytics (row #18): commit, rollup, zip manifest parse
- Offering 'complete' freeze: PUT/PATCH/DELETE → 409
- Content-item auto-linked chat channels: auto-create + item-chat API
- Notification channel preferences + digest endpoint
"""

import io
import uuid
import zipfile
from datetime import date

import pytest
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"


def _user(prefix, role, **extra):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=extra.pop("first_name", prefix.title()),
        last_name=extra.pop("last_name", "Tester"),
        role=role,
        is_active=True,
        **extra,
    )


@pytest.fixture
def instructor(db):
    return _user("pfinstructor", "instructor")


@pytest.fixture
def student(db):
    return _user("pfstudent", "student")


@pytest.fixture
def setup(db, instructor, student):
    from academic.models import Course, CourseOffering, Enrollment
    from academic.models.institution import AcademicSession, Institution, Term

    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(
        name=f"PF Inst {suffix}",
        short_name=f"PF{suffix}",
    )
    session = AcademicSession.objects.create(
        institution=inst,
        name="2026",
        start_date=date(2026, 1, 1),
        end_date=date(2027, 12, 31),
        is_current=True,
    )
    term = Term.objects.create(
        session=session,
        name="Fall 2026",
        code=f"PF{suffix}",
        start_date=date(2026, 9, 1),
        end_date=date(2027, 12, 20),
        registration_open=date(2026, 8, 1),
        registration_close=date(2027, 1, 15),
        add_deadline=date(2027, 1, 15),
        drop_deadline=date(2027, 2, 1),
        grade_submission_deadline=date(2027, 12, 20),
    )
    course = Course.objects.create(
        code=f"PF{suffix}",
        title="Phase F 101",
        institution=inst,
        credits=3,
    )
    offering = CourseOffering.objects.create(
        course=course,
        term=term,
        section="01",
        instructor=instructor,
        status="open",
        capacity=30,
    )
    enrollment = Enrollment.objects.create(
        student=student,
        course_offering=offering,
        status="active",
        enrollment_source="test",
    )
    return {
        "inst": inst,
        "term": term,
        "course": course,
        "offering": offering,
        "enrollment": enrollment,
    }


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


def _make_module_item(setup, *, content_type="activity", title="Activity One"):
    from academic.models import ContentItem, CourseModule

    module = CourseModule.objects.create(
        course=setup["course"],
        title=f"Module {uuid.uuid4().hex[:8]}",
        order=1,
    )
    item = ContentItem.objects.create(
        module=module,
        title=title,
        content_type=content_type,
        order=1,
    )
    return module, item


def _scorm_zip(*, version="1.2", with_launch=True) -> bytes:
    """Build a minimal in-memory SCORM package zip."""
    launch = "index_lms.html" if with_launch else ""
    manifest = f"""<?xml version="1.0"?>
<manifest identifier="MAN-{uuid.uuid4().hex[:8]}"
    xmlns="http://www.imsproject.org/xsd/imscp_rootv1p1p2"
    xmlns:adlcp="http://www.adlnet.org/xsd/adlcp_rootv1p2">
  <metadata>
    <schema>ADL SCORM</schema>
    <schemaversion>{version}</schemaversion>
  </metadata>
  <organizations default="ORG-1">
    <organization identifier="ORG-1"><title>Demo</title></organization>
  </organizations>
  <resources>
    <resource identifier="RES-1" type="webcontent" adlcp:scormtype="sco" href="{launch}">
      <file href="{launch}"/>
    </resource>
  </resources>
</manifest>
"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("imsmanifest.xml", manifest)
        if with_launch:
            zf.writestr("index_lms.html", "<html><body>SCO</body></html>")
    return buf.getvalue()


# ── Offering freeze ('complete' read-only) ───────────────────────────────────


class TestOfferingFreeze:
    def test_complete_offering_rejects_patch(self, setup, instructor):
        setup["offering"].status = "complete"
        setup["offering"].save()
        c = _client(instructor)
        r = c.patch(f"/api/offerings/{setup['offering'].id}/", {"capacity": 10}, format="json")
        assert r.status_code == 409, r.data
        assert "read-only" in r.data["detail"]

    def test_complete_offering_rejects_delete(self, setup):
        admin = _user("pfadmin", "institution_admin")
        setup["offering"].status = "complete"
        setup["offering"].save()
        c = _client(admin)
        r = c.delete(f"/api/offerings/{setup['offering'].id}/")
        assert r.status_code == 409

    def test_open_offering_still_editable(self, setup, instructor):
        c = _client(instructor)
        r = c.patch(f"/api/offerings/{setup['offering'].id}/", {"capacity": 25}, format="json")
        assert r.status_code == 200, r.data
        assert r.data["capacity"] == 25


# ── SCORM runtime + rollup (row #18) ─────────────────────────────────────────


class TestSCORMRuntime:
    def test_student_commit_and_recommit(self, setup, instructor, student):
        from academic.models import SCORMPackage

        pkg = SCORMPackage.objects.create(
            course=setup["course"],
            title="SCO 1",
            uploaded_by=instructor,
        )
        c = _client(student)
        r = c.put(
            f"/api/scorm-runtime/{pkg.id}/commit/",
            {
                "completion_status": "completed",
                "success_status": "passed",
                "score_raw": 87.5,
                "session_seconds": 900,
            },
            format="json",
        )
        assert r.status_code == 200, r.data
        assert r.data["completion_status"] == "completed"
        assert float(r.data["score_raw"]) == 87.5

        # Second commit updates the same attempt row (one per student/package)
        r2 = c.put(
            f"/api/scorm-runtime/{pkg.id}/commit/",
            {
                "score_raw": 91,
            },
            format="json",
        )
        assert r2.status_code == 200
        assert float(r2.data["score_raw"]) == 91.0

    def test_commit_rejects_bad_status(self, setup, instructor, student):
        from academic.models import SCORMPackage

        pkg = SCORMPackage.objects.create(
            course=setup["course"],
            title="SCO 2",
            uploaded_by=instructor,
        )
        c = _client(student)
        r = c.put(
            f"/api/scorm-runtime/{pkg.id}/commit/",
            {
                "completion_status": "banana",
            },
            format="json",
        )
        assert r.status_code == 400

    def test_commit_clamps_score(self, setup, instructor, student):
        from academic.models import SCORMAttempt, SCORMPackage

        pkg = SCORMPackage.objects.create(
            course=setup["course"],
            title="SCO 3",
            uploaded_by=instructor,
        )
        c = _client(student)
        r = c.put(f"/api/scorm-runtime/{pkg.id}/commit/", {"score_raw": 250}, format="json")
        assert r.status_code == 200
        attempt = SCORMAttempt.objects.get(package=pkg, student=student)
        assert float(attempt.score_raw) == 100.0

    def test_rollup_requires_staff(self, setup, student, instructor):
        from academic.models import SCORMPackage

        pkg = SCORMPackage.objects.create(
            course=setup["course"],
            title="SCO 4",
            uploaded_by=instructor,
        )
        _client(student).put(
            f"/api/scorm-runtime/{pkg.id}/commit/",
            {"completion_status": "completed", "score_raw": 80},
            format="json",
        )
        r_student = _client(student).get(f"/api/scorm-runtime/{pkg.id}/rollup/")
        assert r_student.status_code == 403
        r = _client(instructor).get(f"/api/scorm-runtime/{pkg.id}/rollup/")
        assert r.status_code == 200, r.data
        assert r.data["attempts"][0]["completion_status"] == "completed"

    def test_offering_rollup_aggregates(self, setup, instructor, student):
        from academic.models import SCORMPackage

        SCORMPackage.objects.create(
            course=setup["course"],
            title="SCO A",
            uploaded_by=instructor,
        )
        SCORMPackage.objects.create(
            course=setup["course"],
            title="SCO B",
            uploaded_by=instructor,
        )
        _client(student).put(
            f"/api/scorm-runtime/{SCORMPackage.objects.get(title='SCO A').id}/commit/",
            {"completion_status": "completed", "success_status": "passed", "score_raw": 90},
            format="json",
        )
        r = _client(instructor).get(
            "/api/scorm-runtime/offering-rollup/",
            {"offering_id": str(setup["offering"].id)},
        )
        assert r.status_code == 200, r.data
        packages = {p["title"]: p for p in r.data["packages"]}
        assert packages["SCO A"]["completed"] == 1
        assert packages["SCO A"]["passed"] == 1
        assert packages["SCO A"]["avg_score"] == 90.0
        assert packages["SCO B"]["attempted"] == 0

    def test_import_zip_parses_manifest(self, setup, instructor):
        from django.core.files.uploadedfile import SimpleUploadedFile

        c = _client(instructor)
        upload = SimpleUploadedFile(
            "package.zip",
            _scorm_zip(version="1.2"),
            content_type="application/zip",
        )
        r = c.post(
            "/api/scorm-packages/",
            {
                "course": setup["course"].id,
                "title": "Zip Import",
                "package_file": upload,
            },
            format="multipart",
        )
        assert r.status_code == 201, r.data
        assert r.data["version"] == "1.2"
        assert r.data["manifest_identifier"].startswith("MAN-")
        assert r.data["launch_file"] == "index_lms.html"

    def test_import_2004_version_and_bad_zip(self, setup, instructor):
        from django.core.files.uploadedfile import SimpleUploadedFile

        c = _client(instructor)
        r = c.post(
            "/api/scorm-packages/",
            {
                "course": setup["course"].id,
                "title": "Zip 2004",
                "package_file": SimpleUploadedFile(
                    "package.zip",
                    _scorm_zip(version="2004 3rd Edition"),
                    content_type="application/zip",
                ),
            },
            format="multipart",
        )
        assert r.status_code == 201 and r.data["version"] == "2004"

        # Non-zip payload → 400
        r2 = c.post(
            "/api/scorm-packages/",
            {
                "course": setup["course"].id,
                "title": "Bad",
                "package_file": SimpleUploadedFile(
                    "package.zip",
                    b"not a zip at all",
                    content_type="application/zip",
                ),
            },
            format="multipart",
        )
        assert r2.status_code == 400, r2.data
        assert "package_file" in r2.data


# ── Page breaks (row #28) ────────────────────────────────────────────────────


def _make_assessment_with_section(setup, *, n_questions=4, page_breaks=1):
    from assessment.models import Assessment, AssessmentSection, AssessmentSectionQuestion
    from assessment.models.question_bank import Question, QuestionVersion

    assessment = Assessment.objects.create(
        course_offering=setup["offering"],
        title="PB Quiz",
        created_by=setup["offering"].instructor,
    )
    section = AssessmentSection.objects.create(
        assessment=assessment,
        title="Part A",
        order=1,
        page_breaks=page_breaks,
    )
    for i in range(n_questions):
        q = Question.objects.create(
            title=f"Q{i + 1}",
            question_type="multiple_choice",
        )
        qv = QuestionVersion.objects.create(
            question=q,
            version_number=1,
            content={"stem": f"Stem {i + 1}", "options": ["a", "b"]},
        )
        AssessmentSectionQuestion.objects.create(
            section=section,
            question_version=qv,
            order=i,
        )
    return assessment, section


class TestPageBreaks:
    def test_pages_endpoint_splits_section(self, setup, instructor):
        assessment, section = _make_assessment_with_section(
            setup,
            n_questions=4,
            page_breaks=1,
        )
        r = _client(instructor).get(f"/api/assessment-sections/{section.id}/pages/")
        assert r.status_code == 200, r.data
        assert r.data["page_breaks"] == 1
        assert len(r.data["pages"]) == 2
        assert sum(len(p) for p in r.data["pages"]) == 4

    def test_no_breaks_single_page(self, setup, instructor):
        assessment, section = _make_assessment_with_section(
            setup,
            n_questions=3,
            page_breaks=0,
        )
        r = _client(instructor).get(f"/api/assessment-sections/{section.id}/pages/")
        assert r.status_code == 200
        assert len(r.data["pages"]) == 1

    def test_more_breaks_than_questions_caps(self, setup, instructor):
        assessment, section = _make_assessment_with_section(
            setup,
            n_questions=2,
            page_breaks=5,
        )
        r = _client(instructor).get(f"/api/assessment-sections/{section.id}/pages/")
        assert r.status_code == 200
        assert len(r.data["pages"]) == 2  # capped at question count
        assert all(len(p) == 1 for p in r.data["pages"])

    def test_snapshot_records_page_breaks(self, setup, instructor, student):
        assessment, section = _make_assessment_with_section(
            setup,
            n_questions=4,
            page_breaks=1,
        )
        assessment.status = "published"
        assessment.save()
        c = _client(student)
        r = c.post(
            "/api/attempts/start/",
            {
                "assessment_id": assessment.id,
            },
            format="json",
        )
        assert r.status_code == 201, r.data
        snapshot = r.data["snapshot"]["assessment_data"]
        assert snapshot["sections"][0]["page_breaks"] == 1


# ── Auto-linked item chat channels ───────────────────────────────────────────


class TestItemChatLink:
    def test_service_ensure_is_idempotent(self, setup, instructor):
        from academic.models import ChatChannel
        from academic.services.chat_link_service import (
            ensure_item_channel,
            find_item_channel,
        )

        _module, item = _make_module_item(setup, content_type="activity")
        channel = ensure_item_channel(item, actor=instructor)
        assert channel.name == f"Discussion: {item.title}"
        again = ensure_item_channel(item, actor=instructor)
        assert again.id == channel.id  # reused, not duplicated
        assert find_item_channel(item).id == channel.id
        assert ChatChannel.objects.filter(
            offering=setup["offering"],
            name=f"Discussion: {item.title}",
        ).exists()

    def test_non_activity_item_no_channel(self, setup, instructor):
        from academic.services.chat_link_service import find_item_channel

        _module, item = _make_module_item(setup, content_type="rich_text")
        assert find_item_channel(item) is None

    def test_item_chat_retrieve_and_create(self, setup, instructor, student):
        _module, item = _make_module_item(setup, content_type="activity")
        c = _client(instructor)

        # Initially unlinked
        r0 = c.get(f"/api/item-chat/{item.id}/")
        assert r0.status_code == 200 and r0.data["linked"] is False

        # Staff creates the link
        r_post = c.post("/api/item-chat/", {"item_id": item.id}, format="json")
        assert r_post.status_code == 201, r_post.data
        assert r_post.data["channel"]["name"] == f"Discussion: {item.title}"

        # Now linked
        r_get = c.get(f"/api/item-chat/{item.id}/")
        assert r_get.data["linked"] is True
        assert r_get.data["channel"]["id"] == r_post.data["channel"]["id"]

        # Student cannot create new links
        _module2, item2 = _make_module_item(
            setup,
            content_type="activity",
            title="Activity Two",
        )
        r_student = _client(student).post(
            "/api/item-chat/",
            {"item_id": item2.id},
            format="json",
        )
        assert r_student.status_code == 403

        # Non-activity items rejected
        r_type = c.post(
            "/api/item-chat/",
            {
                "item_id": _make_module_item(
                    setup,
                    content_type="rich_text",
                    title="Doc",
                )[1].id
            },
            format="json",
        )
        assert r_type.status_code == 400


# ── Notification preferences + digest ────────────────────────────────────────


class TestNotificationPreferences:
    def test_defaults_listed(self, setup, student):
        r = _client(student).get("/api/notification-preferences/")
        assert r.status_code == 200, r.data
        events = {row["event"] for row in r.data}
        assert {"grade_posted", "announcement", "deadline"} <= events
        first = r.data[0]
        assert first["in_app"] is True and first["email"] is False

    def test_update_upserts_row(self, setup, student):
        c = _client(student)
        r = c.put(
            "/api/notification-preferences/grade_posted/",
            {
                "email": True,
                "digest": True,
            },
            format="json",
        )
        assert r.status_code == 200, r.data
        assert r.data["email"] is True and r.data["digest"] is True
        assert r.data["in_app"] is True  # default preserved

        student.refresh_from_db()
        stored = student.notification_preferences["grade_posted"]
        assert stored == {"in_app": True, "email": True, "digest": True}

    def test_unknown_event_404(self, setup, student):
        r = _client(student).put(
            "/api/notification-preferences/bogus/",
            {
                "email": True,
            },
            format="json",
        )
        assert r.status_code == 404

    def test_digest_groups_unread(self, setup, student):
        from communications.models import InAppNotification

        InAppNotification.objects.create(
            recipient=student,
            title="Grade posted: Quiz 1",
            body="You scored 90.",
            notification_type="grade_posted",
        )
        InAppNotification.objects.create(
            recipient=student,
            title="New announcement",
            body="Lab moved.",
            notification_type="announcement",
        )
        r = _client(student).get("/api/notification-preferences/digest/")
        assert r.status_code == 200, r.data
        assert r.data["total_unread"] == 2
        types = {g["type"] for g in r.data["groups"]}
        assert {"grade_posted", "announcement"} <= types
        assert "unread notification" in r.data["text"]
