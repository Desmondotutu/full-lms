"""
§15.1 unlimited folder nesting — CourseModule.parent.

Blackboard folders nest arbitrarily deep; before this change UTOP modules were
a flat list. The rules under test:

* a parent must belong to the same course (a folder is course structure),
* a parent must not close a cycle (self-parent, two-module loop),
* depth is *unbounded* — a five-level chain is legal, and depth() counts it,
* the API refuses a cross-course or cyclic parent with 400, not 500,
* the course copy service remaps parents so a copied tree keeps its shape
  even when children are copied before their parents.

Model-level tests assert both directions (a legal parent is accepted, an
illegal one refused) so a broken serializer that refuses everything cannot
pass trivially.
"""

import uuid
from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.test import RequestFactory
from rest_framework.test import APIClient, force_authenticate

from academic.api.views import CourseModuleViewSet
from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "NestingTest123!"

MODULES_URL = "/api/modules/"


def _user(prefix, role, **extra):
    return CustomUser.objects.create_user(
        email=f"{prefix}_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=extra.pop("first_name", prefix.title()),
        last_name=extra.pop("last_name", "Tester"),
        role=role,
        is_active=True,
        **extra,
    )


@pytest.fixture
def spine(db):
    """Institution, session, term, two courses, an offering, an instructor."""
    from academic.models import (
        AcademicSession,
        Course,
        CourseOffering,
        Institution,
        Term,
    )

    suffix = uuid.uuid4().hex[:6]
    institution = Institution.objects.create(
        name=f"Nest Inst {suffix}",
        short_name=f"NS{suffix}",
    )
    session = AcademicSession.objects.create(
        institution=institution,
        name="2026",
        start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31),
    )
    term = Term.objects.create(
        session=session,
        name="Spring",
        code=f"NSP{suffix}",
        start_date=date(2026, 1, 10),
        end_date=date(2026, 5, 20),
        registration_open=date(2025, 12, 1),
        registration_close=date(2026, 1, 5),
        add_deadline=date(2026, 1, 20),
        drop_deadline=date(2026, 2, 1),
        grade_submission_deadline=date(2026, 6, 1),
    )
    course_a = Course.objects.create(
        institution=institution,
        code=f"NA{suffix}",
        title="Ground School A",
        credits=3,
    )
    course_b = Course.objects.create(
        institution=institution,
        code=f"NB{suffix}",
        title="Ground School B",
        credits=3,
    )
    instructor = _user("nestinstructor", "instructor")
    offering = CourseOffering.objects.create(
        course=course_a,
        term=term,
        section="01",
        instructor=instructor,
        status="open",
    )
    return {
        "institution": institution,
        "term": term,
        "course_a": course_a,
        "course_b": course_b,
        "offering": offering,
        "instructor": instructor,
    }


def _module(course, title, parent=None, order=1):
    from academic.models.course import CourseModule

    return CourseModule.objects.create(
        course=course,
        title=title,
        parent=parent,
        order=order,
    )


# ── Model rules ──────────────────────────────────────────────────────────────


class TestModuleNestingModel:
    def test_a_child_anchors_under_its_parent(self, spine):
        parent = _module(spine["course_a"], "Week 1")
        child = _module(spine["course_a"], "Lesson 1", parent=parent)
        assert child.parent_id == parent.pk

    def test_depth_is_unbounded(self, spine):
        """Five levels deep is legal — no arbitrary cap like the old flat list."""
        course = spine["course_a"]
        current = None
        for i in range(5):
            current = _module(course, f"Level {i + 1}", parent=current, order=i + 1)
        assert current.depth() == 4  # root counts as depth 0

    def test_cross_course_parent_refused(self, spine):
        parent = _module(spine["course_b"], "Other course folder")
        with pytest.raises(ValidationError):
            _module(spine["course_a"], "Child in A", parent=parent)

    def test_self_parent_refused(self, spine):
        module = _module(spine["course_a"], "Loop")
        module.parent = module
        with pytest.raises(ValidationError):
            module.validate_parent()

    def test_cycle_refused(self, spine):
        course = spine["course_a"]
        a = _module(course, "A")
        b = _module(course, "B", parent=a)
        a.parent = b
        with pytest.raises(ValidationError):
            a.validate_parent()

    def test_legal_reparent_passes_validation(self, spine):
        course = spine["course_a"]
        a = _module(course, "A")
        b = _module(course, "B", parent=a)
        c = _module(course, "C")
        c.validate_parent(b)  # no exception: moving C under B is fine

    def test_would_create_cycle_detects_the_loop(self, spine):
        course = spine["course_a"]
        a = _module(course, "A")
        b = _module(course, "B", parent=a)
        assert a.would_create_cycle(b)
        assert not b.would_create_cycle(a)


# ── API ──────────────────────────────────────────────────────────────────────


class TestModuleNestingAPI:
    def _client(self, user):
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(user)
        return c

    def test_create_with_parent_returns_depth(self, spine):
        parent = _module(spine["course_a"], "Parent folder")
        child = _module(spine["course_a"], "Child folder", parent=parent)

        request = RequestFactory(SERVER_NAME=TEST_DOMAIN).get(
            MODULES_URL,
            {"course_id": spine["course_a"].pk},
        )
        force_authenticate(request, user=spine["instructor"])
        response = CourseModuleViewSet.as_view({"get": "list"})(request)
        assert response.status_code == 200, response.data
        rows = response.data["results"] if isinstance(response.data, dict) else response.data
        rows = {row["id"]: row for row in rows}
        assert rows[parent.pk]["depth"] == 0
        assert rows[child.pk]["depth"] == 1
        assert rows[child.pk]["parent"] == parent.pk

    def test_cross_course_parent_is_a_400(self, spine):
        parent = _module(spine["course_b"], "Foreign folder")
        c = self._client(spine["instructor"])
        response = c.post(
            MODULES_URL,
            {
                "course": spine["course_a"].pk,
                "title": "Child",
                "order": 1,
                "parent": parent.pk,
            },
            format="json",
        )
        assert response.status_code == 400, response.content
        assert "same course" in str(response.content)

    def test_cycle_through_the_api_is_a_400(self, spine):
        course = spine["course_a"]
        a = _module(course, "A")
        b = _module(course, "B", parent=a)
        c = self._client(spine["instructor"])
        # B currently hangs under A; pointing A at B closes a loop.
        response = c.patch(
            f"{MODULES_URL}{a.pk}/",
            {"parent": b.pk},
            format="json",
        )
        assert response.status_code == 400, response.content
        assert "cycle" in str(response.content)


# ── Course copy keeps the tree shape ─────────────────────────────────────────


class TestCopyPreservesNesting:
    def test_copied_modules_keep_their_parent_structure(self, spine):
        from academic.models.course import CourseModule
        from academic.services.course_copy_service import copy_course

        course_a = spine["course_a"]
        root = _module(course_a, "Root", order=2)
        mid = _module(course_a, "Mid", parent=root, order=2)
        leaf = _module(course_a, "Leaf", parent=mid, order=3)
        # A child copied *before* its parent by ``order`` — the remap must
        # survive that, because unlimited nesting cannot assume parents sort
        # first.
        _module(course_a, "Deep child", parent=leaf, order=1)

        target_term = spine["term"]
        target_course = spine["course_b"]
        _, result = copy_course(
            source_offering=spine["offering"],
            target_term=target_term,
            section="C1",
            target_course=target_course,
            actor=spine["instructor"],
        )
        assert result.modules_copied == 4

        copies = {m.title: m for m in CourseModule.objects.filter(course=target_course)}
        assert copies["Leaf"].parent_id == copies["Mid"].pk
        assert copies["Mid"].parent_id == copies["Root"].pk
        assert copies["Deep child"].parent_id == copies["Leaf"].pk
        assert copies["Root"].parent_id is None
