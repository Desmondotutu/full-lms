"""
Goals / Outcomes alignment API (T-BB-03).

Endpoints:
  GET  /api/goal-sets/            list sets (staff) / all (admin)
  POST /api/goal-sets/            create a set (instructor/admin)
  GET  /api/goal-sets/{id}/goals/  list goals in a set
  POST /api/goal-sets/{id}/goals/  add a goal
  POST /api/goal-alignments/content/   align a content item to a goal
  POST /api/goal-alignments/assessment/ align an assessment component to a goal
  GET  /api/goals/coverage/?course_id=   course goal coverage
  GET  /api/goals/performance/?course_id=  course goal performance
"""

from django.shortcuts import get_object_or_404
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from academic.models import (
    AssessmentComponent,
    AssessmentGoalAlignment,
    ContentGoalAlignment,
    ContentItem,
    Course,
    Goal,
    GoalSet,
    Institution,
)
from academic.services.goals_service import (
    course_goal_coverage,
    course_goal_performance,
)
from core_platform.rbac import Permission, require_perm


class GoalSetViewSet(viewsets.ModelViewSet):
    queryset = GoalSet.objects.select_related("institution").all()
    serializer_class = None  # not provided; we return dicts for simplicity

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        qs = self.get_queryset()
        data = [{"id": g.id, "name": g.name, "description": g.description} for g in qs]
        return Response(data)

    @require_perm(Permission.COURSE_EDIT)
    def create(self, request, *args, **kwargs):
        name = request.data.get("name")
        if not name:
            return Response({"detail": "name is required."}, status=status.HTTP_400_BAD_REQUEST)
        # GoalSet.institution is required. Authoring happens from a course's
        # Goals tab, so prefer the instructor's own institution and fall back to
        # the tenant's single institution when the user has none.
        institution = getattr(request.user, "institution", None)
        if institution is None:
            institution = Institution.objects.order_by("id").first()
        if institution is None:
            return Response(
                {"detail": "No institution is configured for goal sets."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        gs = GoalSet.objects.create(
            name=name,
            description=request.data.get("description", ""),
            created_by=request.user,
            institution=institution,
        )
        return Response({"id": gs.id, "name": gs.name}, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get", "post"], url_path="goals")
    def goals(self, request, pk=None):
        gs = get_object_or_404(GoalSet, pk=pk)
        if request.method == "GET":
            rows = [
                {
                    "id": g.id,
                    "code": g.code,
                    "statement": g.statement,
                    "area": g.area,
                    "target_score": float(g.target_score),
                }
                for g in gs.goals.all()
            ]
            return Response(rows)
        # POST: add a goal
        statement = request.data.get("statement")
        if not statement:
            return Response(
                {"detail": "statement is required."}, status=status.HTTP_400_BAD_REQUEST
            )
        g = Goal.objects.create(
            goal_set=gs,
            code=request.data.get("code", ""),
            statement=statement,
            area=request.data.get("area", ""),
            target_score=request.data.get("target_score", 70),
        )
        return Response(
            {
                "id": g.id,
                "code": g.code,
                "statement": g.statement,
                "area": g.area,
                "target_score": float(g.target_score),
            },
            status=status.HTTP_201_CREATED,
        )


class GoalAlignmentViewSet(viewsets.ViewSet):
    @action(detail=False, methods=["post"], url_path="content")
    @require_perm(Permission.COURSE_EDIT)
    def align_content(self, request):
        goal_id = request.data.get("goal_id")
        item_id = request.data.get("content_item_id")
        if not goal_id or not item_id:
            return Response(
                {"detail": "goal_id and content_item_id are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        goal = get_object_or_404(Goal, pk=goal_id)
        item = get_object_or_404(ContentItem, pk=item_id)
        alignment, created = ContentGoalAlignment.objects.get_or_create(
            goal=goal,
            content_item=item,
            defaults={"created_by": request.user},
        )
        return Response({"id": alignment.id, "created": created})

    @action(detail=False, methods=["post"], url_path="assessment")
    @require_perm(Permission.COURSE_EDIT)
    def align_assessment(self, request):
        goal_id = request.data.get("goal_id")
        component_id = request.data.get("component_id")
        if not goal_id or not component_id:
            return Response(
                {"detail": "goal_id and component_id are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        goal = get_object_or_404(Goal, pk=goal_id)
        component = get_object_or_404(AssessmentComponent, pk=component_id)
        alignment, created = AssessmentGoalAlignment.objects.get_or_create(
            goal=goal,
            component=component,
            defaults={"created_by": request.user},
        )
        return Response({"id": alignment.id, "created": created})


class GoalReportViewSet(viewsets.ViewSet):
    @action(detail=False, methods=["get"], url_path="coverage")
    @require_perm(Permission.COURSE_VIEW)
    def coverage(self, request):
        course_id = request.query_params.get("course_id")
        if not course_id:
            return Response(
                {"detail": "course_id is required."}, status=status.HTTP_400_BAD_REQUEST
            )
        course = get_object_or_404(Course, pk=course_id)
        return Response(course_goal_coverage(course))

    @action(detail=False, methods=["get"], url_path="performance")
    @require_perm(Permission.COURSE_VIEW)
    def performance(self, request):
        course_id = request.query_params.get("course_id")
        if not course_id:
            return Response(
                {"detail": "course_id is required."}, status=status.HTTP_400_BAD_REQUEST
            )
        course = get_object_or_404(Course, pk=course_id)
        return Response(course_goal_performance(course))
