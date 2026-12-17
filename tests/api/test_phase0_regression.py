"""
Phase 0 regression tests — Stabilization (docs/lms-upgrade/PHASE-0-STABILIZATION.md).

Defect 1 — Profile picture update fails when a picture already exists:
    PATCH /api/auth/me/update/ must accept a new avatar when one is already
    set (fresh upload, replacement, same-filename replacement, removal), and
    a storage failure must keep the existing photo with a friendly message.

Defect 2 — Course content menu / workflow throws errors:
    The performance availability rule used the wrong ORM path
    (``offering__course``) in its fallback component lookup, so any enrolled
    student whose component name only matched the fallback got a 500 from
    /api/student/my-courses/. These tests pin the fixed lookup path, the
    safe locked-with-reason behavior for unknown components, and role
    permission boundaries around the content workflow.

These tests pin the fixed behavior so neither defect can regress.
"""

import io
import shutil
import tempfile
import uuid
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

ME_UPDATE_URL = "/api/auth/me/update/"


# ── Helpers ──────────────────────────────────────────────────────────────────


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


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


def _png(color=(200, 60, 60)) -> bytes:
    """A minimal valid PNG built with Pillow (no fixture files on disk)."""
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (16, 16), color).save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def media_tmp(monkeypatch):
    """Redirect MEDIA_ROOT to a temp dir for the duration of a test."""
    from django.conf import settings

    tmp = tempfile.mkdtemp(prefix="phase0-media-")
    monkeypatch.setattr(settings, "MEDIA_ROOT", tmp)
    yield tmp
    shutil.rmtree(tmp, ignore_errors=True)


# ── Defect 1 — avatar lifecycle via PATCH /api/auth/me/update/ ──────────────


class TestAvatarUpdateRegression:
    def test_first_upload_when_none_exists(self, db, media_tmp):
        user = _user("p0avatar", "student")
        r = _client(user).patch(
            ME_UPDATE_URL,
            {
                "avatar": SimpleUploadedFile("photo.png", _png(), content_type="image/png"),
            },
            format="multipart",
        )
        assert r.status_code == 200, r.data
        assert r.data["profile"]["avatar_url"].endswith(".png")

    def test_reupload_when_avatar_already_exists(self, db, media_tmp):
        """The reported defect: replacing an existing photo must succeed."""
        user = _user("p0avatar", "student")
        c = _client(user)
        first = c.patch(
            ME_UPDATE_URL,
            {
                "avatar": SimpleUploadedFile(
                    "first.png", _png((255, 0, 0)), content_type="image/png"
                ),
            },
            format="multipart",
        )
        assert first.status_code == 200, first.data
        old_url = first.data["profile"]["avatar_url"]

        second = c.patch(
            ME_UPDATE_URL,
            {
                "avatar": SimpleUploadedFile(
                    "second.png", _png((0, 0, 255)), content_type="image/png"
                ),
            },
            format="multipart",
        )
        assert second.status_code == 200, second.data
        new_url = second.data["profile"]["avatar_url"]
        assert new_url and new_url != old_url

        # The new file must actually be stored and the old one cleaned up.
        from accounts.models.custom_user_profile import Profile

        profile = Profile.objects.get(user=user)
        assert profile.avatar and profile.avatar.storage.exists(profile.avatar.name)
        old_name = old_url.replace("/media/", "")
        assert not profile.avatar.storage.exists(old_name), "old avatar file was left behind"

    def test_reupload_same_filename_gets_unique_name(self, db, media_tmp):
        """Same-filename replacement must not collide or corrupt the old file."""
        user = _user("p0avatar", "student")
        c = _client(user)
        r1 = c.patch(
            ME_UPDATE_URL,
            {
                "avatar": SimpleUploadedFile(
                    "photo.png", _png((1, 2, 3)), content_type="image/png"
                ),
            },
            format="multipart",
        )
        assert r1.status_code == 200, r1.data
        url1 = r1.data["profile"]["avatar_url"]

        r2 = c.patch(
            ME_UPDATE_URL,
            {
                "avatar": SimpleUploadedFile(
                    "photo.png", _png((4, 5, 6)), content_type="image/png"
                ),
            },
            format="multipart",
        )
        assert r2.status_code == 200, r2.data
        assert r2.data["profile"]["avatar_url"] != url1

    def test_avatar_removal_then_reupload(self, db, media_tmp):
        """avatar='null' clears the photo; a later upload starts fresh."""
        user = _user("p0avatar", "student")
        c = _client(user)
        up = c.patch(
            ME_UPDATE_URL,
            {
                "avatar": SimpleUploadedFile("photo.png", _png(), content_type="image/png"),
            },
            format="multipart",
        )
        assert up.status_code == 200

        rm = c.patch(ME_UPDATE_URL, {"avatar": "null"}, format="multipart")
        assert rm.status_code == 200, rm.data
        assert rm.data["profile"]["avatar_url"] == ""

        again = c.patch(
            ME_UPDATE_URL,
            {
                "avatar": SimpleUploadedFile("again.png", _png(), content_type="image/png"),
            },
            format="multipart",
        )
        assert again.status_code == 200, again.data
        assert again.data["profile"]["avatar_url"].endswith("again.png")

    def test_invalid_file_rejected_without_losing_existing_avatar(self, db, media_tmp):
        """Non-image upload → 400; the existing picture stays intact."""
        user = _user("p0avatar", "student")
        c = _client(user)
        ok = c.patch(
            ME_UPDATE_URL,
            {
                "avatar": SimpleUploadedFile("good.png", _png(), content_type="image/png"),
            },
            format="multipart",
        )
        assert ok.status_code == 200
        kept_url = ok.data["profile"]["avatar_url"]

        bad = c.patch(
            ME_UPDATE_URL,
            {
                "avatar": SimpleUploadedFile(
                    "evil.png", b"definitely not an image", content_type="image/png"
                ),
            },
            format="multipart",
        )
        assert bad.status_code == 400, bad.data
        assert "avatar" in bad.data

        me = c.get("/api/auth/me/")
        assert me.status_code == 200
        assert (
            me.data["profile"]["avatar_url"] == kept_url
        ), "existing avatar must survive a failed upload"

    def test_storage_failure_keeps_existing_avatar_with_friendly_message(self, db, media_tmp):
        """Storage write failure → 400 with a friendly message; photo intact."""
        user = _user("p0avatar", "student")
        c = _client(user)
        ok = c.patch(
            ME_UPDATE_URL,
            {
                "avatar": SimpleUploadedFile("good.png", _png(), content_type="image/png"),
            },
            format="multipart",
        )
        assert ok.status_code == 200
        kept_url = ok.data["profile"]["avatar_url"]

        from accounts.api import views as accounts_views

        real_update = accounts_views.ProfileSerializer.update

        def exploding_update(self, instance, validated_data):
            if "avatar" in validated_data and validated_data["avatar"] is not None:
                raise OSError("disk full / quota exceeded")
            return real_update(self, instance, validated_data)

        from unittest import mock

        with mock.patch.object(accounts_views.ProfileSerializer, "update", exploding_update):
            failed = c.patch(
                ME_UPDATE_URL,
                {
                    "avatar": SimpleUploadedFile("new.png", _png(), content_type="image/png"),
                },
                format="multipart",
            )

        assert failed.status_code == 400, failed.data
        assert "avatar" in failed.data  # field-scoped, user-facing message
        me = c.get("/api/auth/me/")
        assert (
            me.data["profile"]["avatar_url"] == kept_url
        ), "existing avatar must survive a failed upload"


# ── Defect 2 — content menu/workflow availability evaluation ────────────────


@pytest.fixture
def p0_setup(db):
    """Course + offering + enrollment + module with a gated item."""
    from academic.models.course import ContentItem, Course, CourseModule, CourseOffering
    from academic.models.enrollment import Enrollment
    from academic.models.institution import AcademicSession, Institution, Term

    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(name=f"P0 Inst {suffix}", short_name=f"P0{suffix}")
    session = AcademicSession.objects.create(
        institution=inst,
        name="2026",
        start_date=__import__("datetime").date(2026, 1, 1),
        end_date=__import__("datetime").date(2026, 12, 31),
        is_current=True,
    )
    term = Term.objects.create(
        session=session,
        name="Fall 2026",
        code=f"P0{suffix}",
        start_date=__import__("datetime").date(2026, 9, 1),
        end_date=__import__("datetime").date(2026, 12, 20),
        registration_open=__import__("datetime").date(2026, 8, 1),
        registration_close=__import__("datetime").date(2026, 9, 15),
        add_deadline=__import__("datetime").date(2026, 9, 10),
        drop_deadline=__import__("datetime").date(2026, 9, 20),
        grade_submission_deadline=__import__("datetime").date(2026, 12, 20),
    )
    instructor = _user("p0instr", "instructor")
    student = _user("p0stud", "student")
    course = Course.objects.create(
        code=f"P0{suffix}", title="Phase Zero 101", institution=inst, credits=3
    )
    offering = CourseOffering.objects.create(
        course=course,
        term=term,
        section="01",
        instructor=instructor,
        status="open",
        capacity=30,
    )
    Enrollment.objects.create(
        student=student,
        course_offering=offering,
        status="active",
        enrollment_source="test",
    )
    mod = CourseModule.objects.create(course=course, title="Module 1", order=1, is_published=True)
    item_a = ContentItem.objects.create(
        module=mod,
        title="Open Lesson",
        content_type="rich_text",
        order=1,
        is_published=True,
        body="hello",
    )
    item_b = ContentItem.objects.create(
        module=mod,
        title="Gated Lesson",
        content_type="rich_text",
        order=2,
        is_published=True,
        body="secret",
    )
    return {
        "instructor": instructor,
        "student": student,
        "course": course,
        "offering": offering,
        "module": mod,
        "item_a": item_a,
        "item_b": item_b,
    }


class TestPerformanceRuleRegression:
    def _add_rule(self, setup, component_name, min_score="60"):
        from academic.models.content_delivery import ContentAvailabilityRule

        return ContentAvailabilityRule.objects.create(
            content_item=setup["item_b"],
            rule_type="performance",
            params={"component": component_name, "min_score": min_score},
        )

    def test_fallback_component_lookup_no_longer_raises(self, p0_setup):
        """Regression: the fallback lookup used offering__course (FieldError → 500).

        A component whose name exists only in ANOTHER offering of the same
        course must resolve through course_offering__course without raising.
        """
        from academic.models.gradebook import AssessmentComponent, ScoreEntry

        other_offering = type(p0_setup["offering"]).objects.create(
            course=p0_setup["course"],
            term=p0_setup["offering"].term,
            section="02",
            instructor=p0_setup["instructor"],
            status="open",
            capacity=30,
        )
        comp = AssessmentComponent.objects.create(
            course_offering=other_offering,
            name="Cross Offering Quiz",
            max_score=Decimal("100"),
            weight=Decimal("10"),
        )
        self._add_rule(p0_setup, "Cross Offering Quiz", min_score="50")
        ScoreEntry.objects.create(
            student=p0_setup["student"],
            component=comp,
            earned_score=Decimal("80"),
            status="graded",
        )

        from academic.services.content_delivery_service import visible_content_for_user

        result = visible_content_for_user(p0_setup["course"], p0_setup["student"])  # must not raise
        items = result["modules"][0]["content_items"]
        gated = [i for i in items if i["id"] == p0_setup["item_b"].id][0]
        assert gated["locked"] is False

    def test_unknown_component_locks_with_reason_not_500(self, p0_setup):
        """Missing component → locked with a friendly reason (never a crash)."""
        self._add_rule(p0_setup, "Airspace Regulations Quiz", min_score="60")

        from academic.services.content_delivery_service import visible_content_for_user

        result = visible_content_for_user(p0_setup["course"], p0_setup["student"])
        items = result["modules"][0]["content_items"]
        gated = [i for i in items if i["id"] == p0_setup["item_b"].id][0]
        assert gated["locked"] is True
        assert "score" in gated["lock_reason"].lower()

    def test_student_my_courses_200_with_performance_rule(self, p0_setup):
        """The live defect path: GET /api/student/my-courses/ must be 200."""
        self._add_rule(p0_setup, "Airspace Regulations Quiz", min_score="60")
        r = _client(p0_setup["student"]).get("/api/student/my_courses/")
        assert r.status_code == 200, r.data
        courses = r.data["enrolled_courses"]
        assert len(courses) == 1
        items = courses[0]["modules"][0]["content_items"]
        assert [i["title"] for i in items] == ["Open Lesson", "Gated Lesson"]
        locked = [i for i in items if i["id"] == p0_setup["item_b"].id][0]
        assert locked["locked"] is True

    def test_student_cannot_mutate_content_or_rules(self, p0_setup):
        """Permission boundary: students never reach instructor content actions."""
        c = _client(p0_setup["student"])
        r1 = c.post(
            "/api/availability-rules/",
            {
                "content_item": p0_setup["item_a"].id,
                "rule_type": "date",
                "params": {"release_at": "2099-01-01T00:00:00Z"},
            },
            format="json",
        )
        assert r1.status_code in (403, 401)

        r2 = c.post(
            "/api/content-items/",
            {
                "module": p0_setup["module"].id,
                "title": "Nope",
                "content_type": "rich_text",
                "order": 9,
            },
            format="json",
        )
        assert r2.status_code in (403, 401)
