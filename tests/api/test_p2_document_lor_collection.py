"""P2 items 3/4/5 — Ultra Document + Knowledge Check (C1/C2/C14),
folder depth + item move (B9/B10/B12), LOR (B14), Content Collection (B13).
"""
import uuid
from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
PASSWORD = "test-pass-12345"


def _user(prefix, role):
    return CustomUser.objects.create_user(
        email=f"{prefix}_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password=PASSWORD,
        first_name=prefix.title(),
        last_name="Tester",
        role=role,
        is_active=True,
    )


@pytest.fixture
def spine(db):
    from academic.models import (
        AcademicSession, Course, CourseModule, CourseOffering, Enrollment,
        Institution, Term,
    )

    suffix = uuid.uuid4().hex[:6]
    institution = Institution.objects.create(
        name=f"P2 Inst {suffix}", short_name=f"P2{suffix}")
    session = AcademicSession.objects.create(
        institution=institution, name="2026",
        start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))
    term = Term.objects.create(
        session=session, name="Spring", code=f"P2{suffix}",
        start_date=date(2026, 1, 10), end_date=date(2026, 5, 20),
        registration_open=date(2025, 12, 1), registration_close=date(2026, 1, 5),
        add_deadline=date(2026, 1, 20), drop_deadline=date(2026, 2, 1),
        grade_submission_deadline=date(2026, 6, 1))
    course = Course.objects.create(
        institution=institution, code=f"P2{suffix}", title="Ground School",
        credits=3)
    instructor = _user("p2instructor", "instructor")
    student = _user("p2student", "student")
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01",
        instructor=instructor, status="open")
    Enrollment.objects.create(
        student=student, course_offering=offering, status="active")
    module = CourseModule.objects.create(
        course=course, title="Week 1", order=1, is_published=True,
        container_type="learning_module")
    return {
        "institution": institution, "course": course, "offering": offering,
        "instructor": instructor, "student": student, "module": module,
    }


def _client(user):
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user)
    return client


KC_BLOCK = {
    "block_type": "knowledge-check",
    "content_json": {"questions": [
        {"id": "q1", "type": "mcq", "prompt": "2+2?",
         "options": ["3", "4"], "correct_index": 1,
         "explanation": "Basic addition."},
        {"id": "q2", "type": "true_false", "prompt": "Sky is blue.",
         "options": ["True", "False"], "correct_index": 0},
    ]},
}


def _make_document(spine):
    client = _client(spine["instructor"])
    response = client.post("/api/documents/", {
        "module_id": spine["module"].id,
        "title": "Safety Briefing",
        "blocks": [
            {"block_type": "text",
             "content_json": {"html": "<p>Hello <script>alert(1)</script>"
                                      "<strong>crew</strong></p>"}},
            KC_BLOCK,
            {"block_type": "divider", "content_json": {}},
        ],
    }, format="json")
    assert response.status_code == 201, response.content
    return response.data


class TestDocumentAndKnowledgeCheck:
    def test_create_document_sanitises_html(self, spine):
        data = _make_document(spine)
        assert data["content_type"] == "ultra_document"
        text_block = data["blocks"][0]
        assert "<script>" not in text_block["content_json"]["html"]
        assert "<strong>crew</strong>" in text_block["content_json"]["html"]

    def test_student_never_sees_answers_before_answering(self, spine):
        data = _make_document(spine)
        response = _client(spine["student"]).get(
            f"/api/content-items/{data['id']}/")
        assert response.status_code == 200, response.content
        kc = [b for b in response.data["blocks"]
              if b["block_type"] == "knowledge-check"][0]
        for question in kc["content_json"]["questions"]:
            assert "correct_index" not in question
            assert "explanation" not in question
        assert response.data["knowledge_check_stats"] is None

    def test_wrong_then_right_records_attempts_and_completion(self, spine):
        data = _make_document(spine)
        kc_id = [b for b in data["blocks"]
                 if b["block_type"] == "knowledge-check"][0]["id"]
        student = _client(spine["student"])

        wrong = student.post(f"/api/knowledge-checks/{kc_id}/answer/",
                             {"answers": {"q1": 0, "q2": 0}}, format="json")
        assert wrong.status_code == 200, wrong.content
        assert wrong.data["score"] == 1 and wrong.data["completed"] is False
        results = {r["question_id"]: r for r in wrong.data["results"]}
        assert results["q1"]["correct"] is False
        assert results["q1"]["correct_index"] == 1  # feedback after answering
        assert results["q2"]["correct"] is True

        right = student.post(f"/api/knowledge-checks/{kc_id}/answer/",
                             {"answers": {"q1": 1, "q2": 0}}, format="json")
        assert right.data["score"] == 2 and right.data["completed"] is True
        assert right.data["attempts"] == 2

        status = student.get(
            f"/api/knowledge-checks/item/{data['id']}/status/")
        block_status = status.data["blocks"][str(kc_id)]
        assert block_status == {"attempts": 2, "completed": True,
                                "last_score": 2, "last_total": 2}

        # Instructor sees completion counts on the item and via stats.
        item = _client(spine["instructor"]).get(
            f"/api/content-items/{data['id']}/")
        stats = item.data["knowledge_check_stats"][str(kc_id)]
        assert stats == {"attempts": 2, "students_attempted": 1,
                         "students_completed": 1}
        stats_response = _client(spine["instructor"]).get(
            f"/api/knowledge-checks/{kc_id}/stats/")
        assert stats_response.data["students_completed"] == 1

    def test_kc_block_requires_valid_question(self, spine):
        response = _client(spine["instructor"]).post("/api/documents/", {
            "module_id": spine["module"].id, "title": "Bad KC",
            "blocks": [{"block_type": "knowledge-check",
                        "content_json": {"questions": [
                            {"id": "q1", "type": "mcq", "prompt": "?",
                             "options": ["only"], "correct_index": 0}]}}],
        }, format="json")
        assert response.status_code == 400

    def test_student_cannot_author_document(self, spine):
        response = _client(spine["student"]).post("/api/documents/", {
            "module_id": spine["module"].id, "title": "Nope", "blocks": [],
        }, format="json")
        assert response.status_code == 403


class TestStructure:
    def test_folder_depth_cap(self, spine):
        from academic.models.course import CourseModule

        current = spine["module"]  # depth 0
        for level in range(1, 5):  # depths 1..4 legal (Module > Folder x4)
            current = CourseModule.objects.create(
                course=spine["course"], title=f"Folder {level}",
                parent=current, order=1, container_type="folder")
        assert current.depth() == CourseModule.MAX_DEPTH
        with pytest.raises(ValidationError):
            CourseModule.objects.create(
                course=spine["course"], title="Too deep", parent=current,
                order=1, container_type="folder")

    def test_folder_depth_cap_via_api(self, spine):
        from academic.models.course import CourseModule

        current = spine["module"]
        for level in range(1, 5):
            current = CourseModule.objects.create(
                course=spine["course"], title=f"F{level}", parent=current,
                order=1, container_type="folder")
        response = _client(spine["instructor"]).post("/api/modules/", {
            "course": spine["course"].id, "title": "Too deep", "order": 1,
            "parent": current.id, "container_type": "folder",
        }, format="json")
        assert response.status_code == 400, response.content

    def test_move_item_between_module_and_folder(self, spine):
        from academic.models.course import ContentItem, CourseModule

        folder = CourseModule.objects.create(
            course=spine["course"], title="Readings",
            parent=spine["module"], order=1, container_type="folder")
        item = ContentItem.objects.create(
            module=spine["module"], title="SOP", content_type="rich_text",
            order=1, is_published=True)
        other = ContentItem.objects.create(
            module=folder, title="Checklist", content_type="rich_text",
            order=1, is_published=True)
        response = _client(spine["instructor"]).post(
            f"/api/content-items/{item.id}/move/",
            {"module_id": folder.id, "order": 1}, format="json")
        assert response.status_code == 200, response.content
        item.refresh_from_db(); other.refresh_from_db()
        assert item.module_id == folder.id and item.order == 1
        assert other.order == 2  # renumbered around the insert

    def test_course_progress_switch_round_trips(self, spine):
        client = _client(spine["instructor"])
        course_id = spine["course"].id
        assert client.get(f"/api/courses/{course_id}/").data[
            "progress_tracking_enabled"] is True
        response = client.patch(
            f"/api/courses/{course_id}/",
            {"progress_tracking_enabled": False}, format="json")
        assert response.status_code == 200, response.content
        assert response.data["progress_tracking_enabled"] is False
        mine = _client(spine["student"]).get("/api/student/my_courses/")
        assert mine.status_code == 200, mine.content
        enrolled = mine.data["enrolled_courses"][0]
        assert enrolled["progress_tracking_enabled"] is False
        module_row = enrolled["modules"][0]
        assert module_row["parent"] is None
        assert module_row["container_type"] == "learning_module"


class TestLearningObjectRepository:
    def _make_object(self, spine):
        response = _client(spine["instructor"]).post("/api/learning-objects/", {
            "title": "Radio Phraseology",
            "description": "Standard calls",
            "tags": ["comms"],
            "visibility": "institution",
            "blocks": [
                {"block_type": "text",
                 "content_json": {"html": "<p>Mayday x3</p>"}},
            ],
        }, format="json")
        assert response.status_code == 201, response.content
        return response.data

    def test_search_and_insert_copy_is_independent(self, spine):
        obj = self._make_object(spine)
        found = _client(spine["instructor"]).get(
            "/api/learning-objects/", {"search": "phraseology"})
        rows = found.data["results"] if isinstance(found.data, dict) \
            else found.data
        assert [r["id"] for r in rows] == [obj["id"]]

        inserted = _client(spine["instructor"]).post(
            f"/api/learning-objects/{obj['id']}/insert/",
            {"module_id": spine["module"].id, "mode": "copy"}, format="json")
        assert inserted.status_code == 201, inserted.content
        assert inserted.data["learning_object"] is None
        assert inserted.data["blocks"][0]["content_json"]["html"] == \
            "<p>Mayday x3</p>"

        # Editing the repository object does not touch the copy.
        _client(spine["instructor"]).patch(
            f"/api/learning-objects/{obj['id']}/",
            {"blocks": [{"block_type": "text",
                         "content_json": {"html": "<p>Updated</p>"}}]},
            format="json")
        copy_item = _client(spine["instructor"]).get(
            f"/api/content-items/{inserted.data['id']}/")
        assert "Mayday" in copy_item.data["blocks"][0]["content_json"]["html"]

    def test_insert_link_reflects_updates_and_bumps_version(self, spine):
        obj = self._make_object(spine)
        inserted = _client(spine["instructor"]).post(
            f"/api/learning-objects/{obj['id']}/insert/",
            {"module_id": spine["module"].id, "mode": "link"}, format="json")
        assert inserted.status_code == 201, inserted.content
        assert inserted.data["learning_object"] == obj["id"]
        assert inserted.data["learning_object_version"] == 1

        updated = _client(spine["instructor"]).patch(
            f"/api/learning-objects/{obj['id']}/",
            {"blocks": [{"block_type": "text",
                         "content_json": {"html": "<p>Pan-pan x3</p>"}}]},
            format="json")
        assert updated.data["version"] == 2

        linked = _client(spine["student"]).get(
            f"/api/content-items/{inserted.data['id']}/")
        assert linked.data["learning_object_version"] == 2
        assert "Pan-pan" in linked.data["blocks"][0]["content_json"]["html"]

    def test_private_object_hidden_from_others(self, spine):
        response = _client(spine["instructor"]).post("/api/learning-objects/", {
            "title": "Secret draft", "visibility": "private",
            "body": "<p>draft</p>",
        }, format="json")
        assert response.status_code == 201
        other = _client(spine["student"]).get(
            "/api/learning-objects/", {"search": "Secret"})
        rows = other.data["results"] if isinstance(other.data, dict) \
            else other.data
        assert rows == []


class TestContentCollection:
    def test_upload_list_and_insert(self, spine, settings, tmp_path):
        settings.MEDIA_ROOT = str(tmp_path)
        client = _client(spine["instructor"])
        upload = SimpleUploadedFile(
            "sop.pdf", b"%PDF-1.4 fake", content_type="application/pdf")
        created = client.post("/api/content-collection/", {
            "course": spine["course"].id, "file": upload,
            "folder": "Week 1/Slides", "tags": "sop, safety",
        }, format="multipart")
        assert created.status_code == 201, created.content
        assert created.data["folder"] == "Week 1/Slides"
        assert created.data["tags"] == ["sop", "safety"]
        assert created.data["size_bytes"] == len(b"%PDF-1.4 fake")

        folders = client.get("/api/content-collection/folders/",
                             {"course_id": spine["course"].id})
        assert folders.data["folders"] == ["Week 1/Slides"]

        inserted = client.post(
            f"/api/content-collection/{created.data['id']}/insert/",
            {"module_id": spine["module"].id}, format="json")
        assert inserted.status_code == 201, inserted.content
        assert inserted.data["content_type"] == "document"
        assert inserted.data["source_collection_file"] == created.data["id"]
        assert inserted.data["content_url"].endswith(".pdf")

    def test_student_cannot_upload(self, spine):
        upload = SimpleUploadedFile("x.txt", b"hi")
        response = _client(spine["student"]).post("/api/content-collection/", {
            "course": spine["course"].id, "file": upload,
        }, format="multipart")
        assert response.status_code == 403


class TestForcedSequence:
    def test_later_items_lock_until_earlier_complete(self, spine):
        from academic.models import ContentProgress
        from academic.models.course import ContentItem
        from academic.services.content_delivery_service import (
            visible_content_for_user,
        )

        module = spine["module"]
        module.forced_sequence = True
        module.save(update_fields=["forced_sequence"])
        first = ContentItem.objects.create(
            module=module, title="First", content_type="rich_text",
            order=1, is_published=True)
        second = ContentItem.objects.create(
            module=module, title="Second", content_type="rich_text",
            order=2, is_published=True)

        def locked(item_id):
            visible = visible_content_for_user(spine["course"], spine["student"])
            rows = {i["id"]: i for m in visible["modules"]
                    for i in m["content_items"]}
            return rows[item_id]["locked"]

        assert locked(first.id) is False
        assert locked(second.id) is True

        from django.utils import timezone
        enrollment = spine["student"].enrollments.get()
        ContentProgress.objects.create(
            enrollment=enrollment, content_item=first,
            completed_at=timezone.now())
        assert locked(second.id) is False
