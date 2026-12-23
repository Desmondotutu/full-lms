"""Route-collision regression: course sections vs assessment sections.

Both apps used to register a plain ``sections`` route at the API root.
``flexicash.urls`` includes academic first, so CourseSectionViewSet
shadowed AssessmentSectionViewSet: assessment-section list/detail/CRUD
were unreachable at ``/api/sections/`` (and ``/api/v1/sections/``), while
uniquely-named actions (``reorder`` / ``add_question``) fell through to
their owner. Canonical paths are now ``course-sections/`` and
``assessment-sections/``; ``sections/`` remains a deprecated alias for
course sections, the resource the old path actually served.
"""
import uuid
from datetime import date

import pytest
from django.urls import resolve, reverse
from rest_framework.test import APIClient

from academic.api.course_delivery_views import CourseSectionViewSet
from assessment.api.assessment_views import AssessmentSectionViewSet

TEST_DOMAIN = "test.localhost"


def _rows(resp):
    data = resp.data
    return data["results"] if isinstance(data, dict) and "results" in data else data


@pytest.fixture
def instructor(db):
    from accounts.models.custom_user import CustomUser

    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"sections_{suffix}@aviatolms.com",
        password=uuid.uuid4().hex,
        first_name="Sections",
        last_name="Tester",
        role="instructor",
        is_active=True,
    )


@pytest.fixture
def setup(db, instructor):
    from academic.models import (
        AcademicSession,
        Course,
        CourseOffering,
        CourseSection,
        Institution,
        Term,
    )
    from assessment.models import Assessment, AssessmentSection

    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(name=f"Sec Inst {suffix}", short_name=f"S{suffix}")
    session = AcademicSession.objects.create(
        institution=inst, name="2026", start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31), is_current=True,
    )
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"S{suffix}",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 20),
        registration_open=date(2026, 8, 1), registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 10), drop_deadline=date(2026, 9, 20),
        grade_submission_deadline=date(2026, 12, 20),
    )
    course = Course.objects.create(
        institution=inst, code=f"SEC{suffix}", title="Sections Course", credits=3,
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01",
        instructor=instructor, status="open",
    )
    course_section = CourseSection.objects.create(
        course=course, title="Week 1 (course)", order=0,
    )
    assessment = Assessment.objects.create(
        course_offering=offering, title="Quiz 1", status="published",
    )
    assessment_section = AssessmentSection.objects.create(
        assessment=assessment, title="Part A (assessment)", order=0,
    )
    return {
        "course": course,
        "offering": offering,
        "course_section": course_section,
        "assessment": assessment,
        "assessment_section": assessment_section,
    }


def _client(user):
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user)
    return client


class TestCanonicalResolution:
    @pytest.mark.parametrize("prefix", ["/api", "/api/v1"])
    def test_each_resource_resolves_to_its_own_viewset(self, prefix):
        assert resolve(f"{prefix}/course-sections/").func.cls is CourseSectionViewSet
        assert resolve(f"{prefix}/course-sections/1/").func.cls is CourseSectionViewSet
        assert resolve(f"{prefix}/assessment-sections/").func.cls is AssessmentSectionViewSet
        assert resolve(f"{prefix}/assessment-sections/1/").func.cls is AssessmentSectionViewSet

    @pytest.mark.parametrize("prefix", ["/api", "/api/v1"])
    def test_actions_and_pages_still_resolve(self, prefix):
        assert resolve(f"{prefix}/course-sections/reorder/").func.cls is CourseSectionViewSet
        assert (
            resolve(f"{prefix}/assessment-sections/1/add_question/").func.cls
            is AssessmentSectionViewSet
        )
        assert (
            resolve(f"{prefix}/assessment-sections/1/remove_question/").func.cls
            is AssessmentSectionViewSet
        )
        # Pre-existing explicit pages route shares the assessment-sections
        # prefix and must not be swallowed by the router detail route.
        assert resolve(f"{prefix}/assessment-sections/1/pages/").url_name == "section-pages"

    @pytest.mark.parametrize("prefix", ["/api", "/api/v1"])
    def test_deprecated_alias_serves_course_sections(self, prefix):
        assert resolve(f"{prefix}/sections/").func.cls is CourseSectionViewSet
        assert resolve(f"{prefix}/sections/1/").func.cls is CourseSectionViewSet

    def test_reverse_names(self):
        assert reverse("course-section-list") == "/api/course-sections/"
        assert reverse("api-v1:course-section-list") == "/api/v1/course-sections/"
        assert reverse("assessment-section-list") == "/api/assessment-sections/"
        assert reverse("api-v1:assessment-section-list") == "/api/v1/assessment-sections/"
        # Historical name keeps resolving, to the deprecated alias.
        assert reverse("section-list") == "/api/sections/"


class TestBothResourcesReachable:
    @pytest.mark.parametrize("prefix", ["/api", "/api/v1"])
    def test_course_sections_list_and_detail(self, setup, instructor, prefix):
        client = _client(instructor)
        resp = client.get(
            f"{prefix}/course-sections/", {"course_id": setup["course"].id},
        )
        assert resp.status_code == 200, resp.content
        rows = _rows(resp)
        assert [r["title"] for r in rows] == ["Week 1 (course)"]
        assert rows[0]["course"] == setup["course"].id
        assert "assessment" not in rows[0]

        detail = client.get(
            f"{prefix}/course-sections/{setup['course_section'].id}/",
        )
        assert detail.status_code == 200, detail.content
        assert detail.data["title"] == "Week 1 (course)"
        assert detail.data["course"] == setup["course"].id

    @pytest.mark.parametrize("prefix", ["/api", "/api/v1"])
    def test_assessment_sections_list_and_detail(self, setup, instructor, prefix):
        client = _client(instructor)
        resp = client.get(
            f"{prefix}/assessment-sections/",
            {"assessment_id": setup["assessment"].id},
        )
        assert resp.status_code == 200, resp.content
        rows = _rows(resp)
        assert [r["title"] for r in rows] == ["Part A (assessment)"]
        assert rows[0]["assessment"] == setup["assessment"].id
        assert rows[0]["question_count"] == 0
        assert "course" not in rows[0]

        detail = client.get(
            f"{prefix}/assessment-sections/{setup['assessment_section'].id}/",
        )
        assert detail.status_code == 200, detail.content
        assert detail.data["title"] == "Part A (assessment)"
        assert detail.data["assessment"] == setup["assessment"].id

    def test_create_on_each_canonical_path_creates_its_own_resource(
        self, setup, instructor,
    ):
        from academic.models import CourseSection
        from assessment.models import AssessmentSection

        client = _client(instructor)
        created_course = client.post(
            "/api/v1/course-sections/",
            {"course": setup["course"].id, "title": "Week 2 (course)", "order": 1},
            format="json",
        )
        assert created_course.status_code == 201, created_course.content
        assert CourseSection.objects.filter(
            pk=created_course.data["id"], title="Week 2 (course)",
        ).exists()

        # Before the fix this POST hit the course-section serializer and
        # failed validation (no "course" field) instead of creating an
        # assessment section.
        created_assessment = client.post(
            "/api/v1/assessment-sections/",
            {
                "assessment": setup["assessment"].id,
                "title": "Part B (assessment)",
                "order": 1,
            },
            format="json",
        )
        assert created_assessment.status_code == 201, created_assessment.content
        assert AssessmentSection.objects.filter(
            pk=created_assessment.data["id"], title="Part B (assessment)",
        ).exists()

    def test_add_question_action_reachable_on_canonical_path(
        self, setup, instructor,
    ):
        client = _client(instructor)
        resp = client.post(
            f"/api/assessment-sections/{setup['assessment_section'].id}/add_question/",
            {},
            format="json",
        )
        # Route exists and validates input; it is not a 404 and does not
        # land on the course-section viewset.
        assert resp.status_code == 400, resp.content

    def test_deprecated_alias_still_returns_course_sections(
        self, setup, instructor,
    ):
        client = _client(instructor)
        resp = client.get("/api/sections/", {"course_id": setup["course"].id})
        assert resp.status_code == 200, resp.content
        rows = _rows(resp)
        assert [r["title"] for r in rows] == ["Week 1 (course)"]
        assert rows[0]["course"] == setup["course"].id
