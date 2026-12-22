"""
Public guest catalogue (P3 A9 — Blackboard Catalog/guest).

Anonymous, read-only browsing of *published* courses by programme category
(AMT / AVM / FDK / GNC / GOP … — whatever Program rows the institution has;
categories are derived from those rows, never hard-coded).

    GET /api/public-catalog/                 programmes + published courses
    GET /api/public-catalog/?program=AMT     filter by programme code
    GET /api/public-catalog/?search=danger   title/code search
    GET /api/public-catalog/{course_id}/     detail + open sections

"Published" means the course is active AND has at least one offering open
for enrolment — a draft/closed-only course is not public, and its detail
answers 404 (not 403: existence is not confirmed to guests).

The payload is an explicit allowlist built field by field. It never carries
access codes, enrolment counts/rosters, capacity internals beyond what a
prospect needs, grades, or any user record beyond the section instructor's
display name. Enrolling still requires an account — the UI sends guests to
sign in; no anonymous write exists here.
"""

from django.db.models import Count, Prefetch, Q
from django.shortcuts import get_object_or_404
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from academic.models import Course, CourseOffering, Program


def _published_courses():
    """Active courses with at least one open offering, card-ready."""
    return (
        Course.objects.filter(is_active=True, offerings__status="open")
        .select_related("program", "department")
        .prefetch_related(
            Prefetch(
                "offerings",
                queryset=CourseOffering.objects.filter(status="open")
                .select_related("term", "instructor")
                .order_by("term__start_date", "section"),
                to_attr="open_offerings",
            )
        )
        .distinct()
        .order_by("code")
    )


def _representative_offering(course):
    """The open offering whose banner/theme the card shows (banner wins)."""
    offerings = getattr(course, "open_offerings", [])
    for offering in offerings:
        if offering.banner_image:
            return offering
    return offerings[0] if offerings else None


def _course_payload(course, *, detail=False):
    offering = _representative_offering(course)
    payload = {
        "id": course.id,
        "code": course.code,
        "title": course.title,
        "description": course.description,
        "credits": course.credits,
        "level": course.level,
        "department_name": course.department.name if course.department_id else None,
        "program": (
            {
                "id": course.program_id,
                "code": course.program.code,
                "name": course.program.name,
            }
            if course.program_id
            else None
        ),
        "banner_image": (
            offering.banner_image.url
            if offering and offering.banner_image
            else None
        ),
        "banner_alt_text": offering.banner_alt_text if offering else "",
        "banner_is_decorative": (
            bool(offering.banner_is_decorative) if offering else False
        ),
        "theme_color": offering.theme_color if offering else "",
        "banner_style": offering.banner_style if offering else "gradient",
        "open_offering_count": len(getattr(course, "open_offerings", [])),
    }
    if detail:
        payload["learning_objectives"] = course.learning_objectives
        payload["offerings"] = [
            {
                "id": off.id,
                "section": off.section,
                "term_name": off.term.name,
                "instructor_name": (
                    off.instructor.get_full_name() if off.instructor_id else None
                ),
                "schedule_days": off.schedule_days,
                "schedule_start_time": off.schedule_start_time,
                "schedule_end_time": off.schedule_end_time,
                "location": off.location,
                "self_enrollment_enabled": off.self_enrollment_enabled,
                # Whether a code is needed is public; the code never is.
                "requires_access_code": bool((off.access_code or "").strip()),
            }
            for off in getattr(course, "open_offerings", [])
        ]
    return payload


class PublicCatalogView(APIView):
    """GET list — programme categories + published courses."""

    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        courses = _published_courses()
        program_code = (request.query_params.get("program") or "").strip()
        if program_code:
            courses = courses.filter(program__code__iexact=program_code)
        search = (request.query_params.get("search") or "").strip()
        if search:
            courses = courses.filter(
                Q(code__icontains=search) | Q(title__icontains=search)
            )
        course_list = list(courses)

        # Categories come from the programmes that actually have published
        # courses, so an empty programme never renders as a dead filter.
        programmes = (
            Program.objects.filter(
                is_active=True,
                courses__is_active=True,
                courses__offerings__status="open",
            )
            .annotate(
                course_count=Count("courses", filter=Q(
                    courses__is_active=True,
                    courses__offerings__status="open",
                ), distinct=True)
            )
            .distinct()
            .order_by("code")
        )
        return Response(
            {
                "programmes": [
                    {
                        "id": p.id,
                        "code": p.code,
                        "name": p.name,
                        "description": p.description,
                        "program_type": p.program_type,
                        "course_count": p.course_count,
                    }
                    for p in programmes
                ],
                "courses": [_course_payload(c) for c in course_list],
            }
        )


class PublicCatalogDetailView(APIView):
    """GET one published course + its open sections (404 otherwise)."""

    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request, course_id):
        course = get_object_or_404(_published_courses(), pk=course_id)
        return Response(_course_payload(course, detail=True))
