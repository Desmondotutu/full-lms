"""
Assessment page breaks (Blackboard parity row #28).

Each AssessmentSection can carry a positive `page_breaks` value: the
attempt player renders that many page boundaries between the section's
questions. Sections are natural pages already (one page per section by
default); page_breaks splits a section across multiple pages.
"""
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from assessment.models import AssessmentSection


def compute_pages(section: AssessmentSection) -> list[list[dict]]:
    """
    Distribute a section's assigned questions across
    `page_breaks + 1` pages, preserving order. Returns a list of pages,
    each a list of serialized AssessmentSectionQuestion dicts.
    """
    questions = [
        {
            "id": sq.id,
            "question_version": sq.question_version_id,
            "order": sq.order,
            "stem": sq.question_version.content.get("stem", ""),
            "question_type": sq.question_version.question.question_type,
            "points": str(sq.effective_points),
        }
        for sq in section.assigned_questions.select_related(
            "question_version__question",
        ).order_by("order", "id")
    ]
    breaks = max(0, int(section.page_breaks or 0))
    page_count = min(breaks + 1, max(1, len(questions))) if questions else 1
    per_page = -(-len(questions) // page_count)  # ceil division

    pages = []
    for start in range(0, len(questions), per_page):
        pages.append(questions[start:start + per_page])
    return pages or [[]]


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def section_pages(request, section_id: int):
    """
    GET /api/assessment-sections/{id}/pages/

    The page-split layout for a section: {"section": id, "page_breaks": n,
    "pages": [[question, ...], ...]}.
    """
    section = get_object_or_404(AssessmentSection, pk=section_id)
    return Response({
        "section": section.id,
        "page_breaks": section.page_breaks,
        "pages": compute_pages(section),
    })
