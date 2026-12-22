"""P3 items 12–14: course themes (H6b), public guest catalogue (A9),
Copy Content between courses (B2)."""
import uuid
from datetime import date

import pytest
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

pytestmark = pytest.mark.django_db

TEST_DOMAIN = "test.localhost"


def _user(prefix, role):
    return CustomUser.objects.create_user(
        email=f"{prefix}_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password="testpass123",
        first_name=prefix.title(),
        last_name="Tester",
        role=role,
        is_active=True,
    )


def _client(user=None):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    if user is not None:
        c.force_authenticate(user)
    return c


@pytest.fixture
def world(db):
    from academic.models.course import Course, CourseOffering
    from academic.models.institution import (
        AcademicSession, Institution, Program, Term,
    )

    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(
        name=f"P3 Inst {suffix}", short_name=f"P3{suffix}",
    )
    session = AcademicSession.objects.create(
        institution=inst, name="2026", start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31), is_current=True,
    )
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"F26{suffix}",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 20),
        registration_open=date(2026, 8, 1), registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 10), drop_deadline=date(2026, 9, 20),
        grade_submission_deadline=date(2026, 12, 20),
    )
    program = Program.objects.create(
        institution=inst, name="Aircraft Maintenance", code=f"AMT{suffix}",
        program_type="professional", total_credits_required=30,
    )
    instructor = _user("p3instructor", "instructor")
    other_instructor = _user("p3other", "instructor")
    student = _user("p3student", "student")

    def make_course(code, *, status="open", is_active=True, teacher=instructor,
                    program=program, **offering_kw):
        course = Course.objects.create(
            code=f"{code}{suffix}", title=f"{code} Course",
            institution=inst, credits=3, program=program,
            is_active=is_active, description=f"About {code}",
        )
        offering = CourseOffering.objects.create(
            course=course, term=term, section="01", instructor=teacher,
            status=status, capacity=25, **offering_kw,
        )
        return course, offering

    return {
        "inst": inst, "term": term, "program": program,
        "instructor": instructor, "other": other_instructor,
        "student": student, "make_course": make_course, "suffix": suffix,
    }


# ── 12. Course themes ────────────────────────────────────────────────────────

class TestCourseTheme:
    def test_staff_sets_theme_via_display_settings(self, world):
        course, offering = world["make_course"]("THEME")
        url = f"/api/offerings/{offering.id}/display-settings/"
        r = _client(world["instructor"]).patch(
            url, {"theme_color": "#7a1f2b", "banner_style": "solid"},
            format="json",
        )
        assert r.status_code == 200, r.content
        assert r.data["theme_color"] == "#7A1F2B"  # normalised
        assert r.data["banner_style"] == "solid"
        offering.refresh_from_db()
        assert offering.theme_color == "#7A1F2B"

    def test_invalid_hex_rejected(self, world):
        _, offering = world["make_course"]("BADHEX")
        url = f"/api/offerings/{offering.id}/display-settings/"
        for bad in ("red", "#12345", "#1234567", "003366", "#GGGGGG"):
            r = _client(world["instructor"]).patch(
                url, {"theme_color": bad}, format="json",
            )
            assert r.status_code == 400, (bad, r.content)
        offering.refresh_from_db()
        assert offering.theme_color == ""

    def test_blank_clears_theme_and_bad_style_rejected(self, world):
        _, offering = world["make_course"]("CLEAR", theme_color="#003366")
        url = f"/api/offerings/{offering.id}/display-settings/"
        r = _client(world["instructor"]).patch(
            url, {"theme_color": ""}, format="json",
        )
        assert r.status_code == 200, r.content
        assert r.data["theme_color"] == ""
        r = _client(world["instructor"]).patch(
            url, {"banner_style": "rainbow"}, format="json",
        )
        assert r.status_code == 400, r.content

    def test_non_staff_cannot_set_theme_student_can_read_it(self, world):
        _, offering = world["make_course"]("GUARD", theme_color="#14532D")
        url = f"/api/offerings/{offering.id}/display-settings/"
        r = _client(world["student"]).patch(
            url, {"theme_color": "#000000"}, format="json",
        )
        assert r.status_code == 403, r.content
        r = _client(world["student"]).get(url)
        assert r.status_code == 200, r.content
        assert r.data["theme_color"] == "#14532D"
        assert "access_code" not in r.data


# ── 13. Public guest catalogue ───────────────────────────────────────────────

def _all_keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from _all_keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _all_keys(v)


class TestPublicCatalog:
    def test_anonymous_lists_published_only_with_categories(self, world):
        published, _ = world["make_course"]("PUB")
        world["make_course"]("DRAFT", status="draft")
        world["make_course"]("CLOSED", status="closed")
        world["make_course"]("INACTIVE", is_active=False)

        r = _client().get("/api/public-catalog/")
        assert r.status_code == 200, r.content
        codes = [c["code"] for c in r.data["courses"]]
        assert published.code in codes
        assert not any(c.startswith(("DRAFT", "CLOSED", "INACTIVE"))
                       for c in codes)
        programmes = {p["code"]: p for p in r.data["programmes"]}
        assert world["program"].code in programmes
        assert programmes[world["program"].code]["course_count"] >= 1
        entry = next(c for c in r.data["courses"] if c["id"] == published.id)
        assert entry["program"]["code"] == world["program"].code

    def test_program_filter_and_search(self, world):
        course, _ = world["make_course"]("FILT")
        r = _client().get(
            "/api/public-catalog/", {"program": world["program"].code.lower()},
        )
        assert r.status_code == 200
        assert course.id in [c["id"] for c in r.data["courses"]]
        r = _client().get("/api/public-catalog/", {"program": "NOPE"})
        assert r.data["courses"] == []
        r = _client().get("/api/public-catalog/", {"search": "filt course"})
        assert course.id in [c["id"] for c in r.data["courses"]]

    def test_detail_open_sections_no_sensitive_fields(self, world):
        course, offering = world["make_course"](
            "DETAIL", access_code="SECRET42", self_enrollment_enabled=True,
            theme_color="#003366",
        )
        r = _client().get(f"/api/public-catalog/{course.id}/")
        assert r.status_code == 200, r.content
        assert r.data["theme_color"] == "#003366"
        assert len(r.data["offerings"]) == 1
        section = r.data["offerings"][0]
        assert section["requires_access_code"] is True
        assert section["self_enrollment_enabled"] is True
        keys = set(_all_keys(r.data))
        for forbidden in ("access_code", "enrollment_count", "capacity",
                          "waitlist_capacity", "viewer", "email"):
            assert forbidden not in keys
        assert "SECRET42" not in str(r.data)

    def test_unpublished_detail_is_404_not_403(self, world):
        draft, _ = world["make_course"]("HIDDEN", status="draft")
        r = _client().get(f"/api/public-catalog/{draft.id}/")
        assert r.status_code == 404, r.content

    def test_no_anonymous_write(self, world):
        course, _ = world["make_course"]("NOWRITE")
        assert _client().post("/api/public-catalog/", {}).status_code in (401, 403, 405)
        assert _client().patch(
            f"/api/public-catalog/{course.id}/", {},
        ).status_code in (401, 403, 405)


# ── 14. Copy Content ─────────────────────────────────────────────────────────

COPY_URL = "/api/content-copy/copy/"


def _module_with_items(course, title="Week 1", order=1, published=True):
    from academic.models import ContentBlock, ContentItem, CourseModule

    module = CourseModule.objects.create(
        course=course, title=title, order=order, is_published=published,
    )
    item = ContentItem.objects.create(
        module=module, title="Reading", content_type="ultra_document",
        body="<p>hello</p>", order=1, is_published=published,
    )
    block = ContentBlock.objects.create(
        content_item=item, block_type="text", order=1,
        content_json={"text": "original"},
    )
    return module, item, block


class TestContentCopy:
    def test_module_copy_is_deep_and_independent(self, world):
        from academic.models import ContentItem, CourseModule

        source, _ = world["make_course"]("SRC")
        target, _ = world["make_course"]("TGT")
        module, item, block = _module_with_items(source)
        # Target already has a same-titled module + one root module.
        CourseModule.objects.create(course=target, title="Week 1", order=1)
        CourseModule.objects.create(course=target, title="Existing", order=2)

        r = _client(world["instructor"]).post(
            COPY_URL,
            {"source_course": source.id, "target_course": target.id,
             "module_ids": [module.id]},
            format="json",
        )
        assert r.status_code == 201, r.content
        assert r.data["modules_copied"] == 1
        assert r.data["content_items_copied"] == 1
        assert r.data["blocks_copied"] == 1

        copied = CourseModule.objects.get(pk=r.data["module_id_map"][module.id])
        assert copied.course_id == target.id
        assert copied.title == "Week 1 (copy)"  # collision suffix
        assert copied.order == 3  # appended after existing roots
        assert copied.is_published is True  # visibility preserved
        copied_item = copied.content_items.get()
        assert copied_item.id != item.id
        assert copied_item.is_published is True

        # Independence: editing the copy leaves the source untouched.
        copied_item.body = "<p>changed</p>"
        copied_item.save()
        copied_block = copied_item.blocks.get()
        copied_block.content_json = {"text": "changed"}
        copied_block.save()
        item.refresh_from_db()
        block.refresh_from_db()
        assert item.body == "<p>hello</p>"
        assert block.content_json == {"text": "original"}
        assert ContentItem.objects.filter(module=module).count() == 1

    def test_loose_item_lands_in_same_titled_module(self, world):
        from academic.models import CourseModule

        source, _ = world["make_course"]("LOOSE")
        target, _ = world["make_course"]("LOOSET")
        module, item, _ = _module_with_items(source, title="Safety")
        r = _client(world["instructor"]).post(
            COPY_URL,
            {"source_course": source.id, "target_course": target.id,
             "content_item_ids": [item.id]},
            format="json",
        )
        assert r.status_code == 201, r.content
        created = CourseModule.objects.get(course=target, title="Safety")
        assert created.content_items.get().title == "Reading"
        assert r.data["modules_copied"] == 1

    def test_nested_folder_subtree_copied(self, world):
        from academic.models import CourseModule

        source, _ = world["make_course"]("NEST")
        target, _ = world["make_course"]("NESTT")
        parent, _, _ = _module_with_items(source, title="Parent")
        child = CourseModule.objects.create(
            course=source, parent=parent, title="Child", order=1,
            container_type="folder", is_published=True,
        )
        r = _client(world["instructor"]).post(
            COPY_URL,
            {"source_course": source.id, "target_course": target.id,
             "module_ids": [parent.id]},
            format="json",
        )
        assert r.status_code == 201, r.content
        assert r.data["modules_copied"] == 2
        copied_child = CourseModule.objects.get(
            pk=r.data["module_id_map"][child.id],
        )
        assert copied_child.parent_id == r.data["module_id_map"][parent.id]

    def test_staff_required_on_both_courses(self, world):
        source, _ = world["make_course"]("PERM")
        # Target taught by someone else: source staff alone is not enough.
        foreign, _ = world["make_course"](
            "PERMT", teacher=world["other"],
        )
        module, item, _ = _module_with_items(source)
        r = _client(world["instructor"]).post(
            COPY_URL,
            {"source_course": source.id, "target_course": foreign.id,
             "module_ids": [module.id]},
            format="json",
        )
        assert r.status_code == 403, r.content
        assert foreign.modules.count() == 0

        # A student / non-staff instructor cannot copy at all.
        target, _ = world["make_course"]("PERMT2")
        for user in (world["student"], world["other"]):
            r = _client(user).post(
                COPY_URL,
                {"source_course": source.id, "target_course": target.id,
                 "module_ids": [module.id]},
                format="json",
            )
            assert r.status_code == 403, r.content
        assert target.modules.count() == 0
        # Anonymous is refused too.
        r = _client().post(
            COPY_URL,
            {"source_course": source.id, "target_course": target.id,
             "module_ids": [module.id]},
            format="json",
        )
        assert r.status_code in (401, 403), r.content

    def test_foreign_or_empty_selection_rejected(self, world):
        source, _ = world["make_course"]("VAL")
        target, _ = world["make_course"]("VALT")
        foreign_module, _, _ = _module_with_items(target, title="Foreign")
        r = _client(world["instructor"]).post(
            COPY_URL,
            {"source_course": source.id, "target_course": target.id,
             "module_ids": [foreign_module.id]},
            format="json",
        )
        assert r.status_code == 400, r.content
        r = _client(world["instructor"]).post(
            COPY_URL,
            {"source_course": source.id, "target_course": target.id},
            format="json",
        )
        assert r.status_code == 400, r.content
