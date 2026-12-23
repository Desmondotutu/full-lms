"""Phase 4 tests: page, label, folder, book and subsection content types."""
import uuid
from datetime import date

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "Phase4Content123!"


def _user(prefix, role):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=prefix.title(),
        last_name="Tester",
        role=role,
        is_active=True,
    )


def _client(user):
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user)
    return client


def _pdf(name="handout.pdf", body=b"%PDF-1.4 content"):
    return SimpleUploadedFile(name, body, content_type="application/pdf")


@pytest.fixture(autouse=True)
def media_root(tmp_path, settings):
    settings.MEDIA_ROOT = str(tmp_path)
    return tmp_path


@pytest.fixture
def student(db):
    return _user("p4student", "student")


@pytest.fixture
def other_student(db):
    return _user("p4other", "student")


@pytest.fixture
def instructor(db):
    return _user("p4instructor", "instructor")


@pytest.fixture
def setup(db, instructor, student):
    from academic.models import (
        AcademicSession,
        Course,
        CourseOffering,
        Enrollment,
        Institution,
        Term,
    )
    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(name=f"P4C Inst {suffix}", short_name=f"P4{suffix}")
    session = AcademicSession.objects.create(
        institution=inst, name="2026", start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31), is_current=True,
    )
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"P4{suffix}",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 20),
        registration_open=date(2026, 8, 1), registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 10), drop_deadline=date(2026, 9, 20),
        grade_submission_deadline=date(2026, 12, 20),
    )
    course = Course.objects.create(
        institution=inst, code=f"P4C{suffix}", title="Phase 4 Course", credits=3,
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01",
        instructor=instructor, status="open",
    )
    Enrollment.objects.create(
        student=student, course_offering=offering, status="active",
    )
    return {
        "course": course, "offering": offering,
        "student": student, "instructor": instructor,
    }


class TestContentResources:
    def test_page_label_folder_book_create_activity_placement(self, setup):
        from academic.models import Activity
        c = _client(setup["instructor"])
        course = setup["course"]
        page = c.post("/api/course-pages/", {
            "course": course.id, "title": "Week 1 Notes", "content": "<p>Hi</p>",
        }, format="json")
        assert page.status_code == 201, page.content
        label = c.post("/api/course-labels/", {
            "course": course.id, "content": "Read this first.",
        }, format="json")
        assert label.status_code == 201, label.content
        folder = c.post("/api/course-folders/", {
            "course": course.id, "title": "Handouts",
            "show_download_button": True,
        }, format="json")
        assert folder.status_code == 201, folder.content
        book = c.post("/api/course-books/", {
            "course": course.id, "title": "Flight Manual",
            "numbering": "numbers", "nav_style": "both",
        }, format="json")
        assert book.status_code == 201, book.content

        for field, resource_id in (
            ("page", page.data["id"]),
            ("label", label.data["id"]),
            ("folder", folder.data["id"]),
            ("book", book.data["id"]),
        ):
            activity = Activity.objects.get(**{field: resource_id})
            assert activity.course_id == course.id
            assert activity.activity_type == field
            assert activity.section.course_id == course.id

        course_page = _client(setup["student"]).get(
            f"/api/offerings/{setup['offering'].id}/course-page/",
        )
        assert course_page.status_code == 200, course_page.content
        rows = {
            row["title"]: row
            for row in course_page.data["sections"][0]["activities"]
        }
        assert rows["Week 1 Notes"]["page_id"] == page.data["id"]
        assert rows["Handouts"]["folder_id"] == folder.data["id"]
        assert rows["Flight Manual"]["book_id"] == book.data["id"]

    def test_book_chapters_nested_and_ordered(self, setup):
        c = _client(setup["instructor"])
        book = c.post("/api/course-books/", {
            "course": setup["course"].id, "title": "Book",
        }, format="json")
        assert book.status_code == 201, book.content
        second = c.post("/api/book-chapters/", {
            "book": book.data["id"], "title": "Chapter 2",
            "content": "Two", "order": 2,
        }, format="json")
        assert second.status_code == 201, second.content
        first = c.post("/api/book-chapters/", {
            "book": book.data["id"], "title": "Chapter 1",
            "content": "One", "order": 1, "is_visible": False,
        }, format="json")
        assert first.status_code == 201, first.content
        detail = c.get(f"/api/course-books/{book.data['id']}/")
        assert detail.status_code == 200
        chapters = detail.data["chapters"]
        assert [ch["title"] for ch in chapters] == ["Chapter 1", "Chapter 2"]
        assert chapters[0]["is_visible"] is False

    def test_folder_file_upload_and_validation(self, setup, other_student):
        c = _client(setup["instructor"])
        folder = c.post("/api/course-folders/", {
            "course": setup["course"].id, "title": "Files",
        }, format="json")
        assert folder.status_code == 201, folder.content
        upload = c.post("/api/folder-files/", {
            "folder": folder.data["id"], "file": _pdf(),
        }, format="multipart")
        assert upload.status_code == 201, upload.content
        assert upload.data["name"] == "handout.pdf"
        assert "course_folders/" in upload.data["file"]
        assert upload.data["file"].endswith(".pdf")

        bad = c.post("/api/folder-files/", {
            "folder": folder.data["id"], "file": _pdf("script.exe", b"MZ"),
        }, format="multipart")
        assert bad.status_code == 400
        empty = c.post("/api/folder-files/", {
            "folder": folder.data["id"], "file": _pdf("empty.pdf", b""),
        }, format="multipart")
        assert empty.status_code == 400
        student = _client(setup["student"])
        denied = student.post("/api/folder-files/", {
            "folder": folder.data["id"], "file": _pdf("mine.pdf"),
        }, format="multipart")
        assert denied.status_code == 403
        listing = student.get(f"/api/folder-files/?folder_id={folder.data['id']}")
        assert listing.status_code == 200
        assert len(listing.data["results"]) == 1
        outsider = _client(other_student)
        assert outsider.get(
            f"/api/folder-files/?folder_id={folder.data['id']}",
        ).status_code == 403

    def test_subsection_activity_targets_section(self, setup, student):
        from academic.models import Activity
        c = _client(setup["instructor"])
        course = setup["course"]
        r1 = c.post("/api/course-sections/", {
            "course": course.id, "title": "Part A", "order": 1,
        }, format="json")
        assert r1.status_code == 201, r1.content
        r2 = c.post("/api/course-sections/", {
            "course": course.id, "title": "Part B", "order": 2,
        }, format="json")
        assert r2.status_code == 201, r2.content
        created = c.post("/api/activities/", {
            "course": course.id, "section": r1.data["id"],
            "activity_type": "subsection", "title": "Part B",
            "subsection_section": r2.data["id"],
        }, format="json")
        assert created.status_code == 201, created.content
        activity = Activity.objects.get(pk=created.data["id"])
        assert activity.subsection_section_id == r2.data["id"]

        self_link = c.post("/api/activities/", {
            "course": course.id, "section": r1.data["id"],
            "activity_type": "subsection", "title": "Bad",
            "subsection_section": r1.data["id"],
        }, format="json")
        assert self_link.status_code == 400
        missing = c.post("/api/activities/", {
            "course": course.id, "section": r1.data["id"],
            "activity_type": "subsection", "title": "Missing",
        }, format="json")
        assert missing.status_code == 400
        assert _client(student).post("/api/activities/", {
            "course": course.id, "section": r1.data["id"],
            "activity_type": "subsection", "title": "No",
            "subsection_section": r2.data["id"],
        }, format="json").status_code == 403

    def test_student_cannot_write_and_outsider_cannot_read(self, setup, other_student):
        c = _client(setup["instructor"])
        page = c.post("/api/course-pages/", {
            "course": setup["course"].id, "title": "Staff Page",
        }, format="json")
        assert page.status_code == 201
        student = _client(setup["student"])
        assert student.post("/api/course-pages/", {
            "course": setup["course"].id, "title": "Student Page",
        }, format="json").status_code == 403
        assert student.patch(f"/api/course-pages/{page.data['id']}/", {
            "title": "Changed",
        }, format="json").status_code == 403
        assert student.get(f"/api/course-pages/{page.data['id']}/").status_code == 200
        outsider = _client(other_student)
        assert outsider.get(f"/api/course-pages/{page.data['id']}/").status_code in (403, 404)
        assert outsider.get(
            f"/api/course-pages/?course_id={setup['course'].id}",
        ).status_code == 403
