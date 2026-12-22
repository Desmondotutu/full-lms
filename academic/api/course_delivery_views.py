"""
API views for Phase 0 course delivery: sections, unified activity placement,
availability trees, activity completion and course completion.
"""
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from academic.models import (
    Activity,
    ActivityCompletion,
    ActivityCompletionRule,
    AvailabilityNode,
    ContentItem,
    CourseCompletionCriteria,
    CourseCompletionSettings,
    CourseOffering,
    CourseSection,
    Enrollment,
)
from academic.services import availability_service, completion_service
from academic.services.content_delivery_service import (
    _active_enrollment,
    is_course_staff,
)
from academic.services.course_access import (
    accessible_course_ids,
    can_view_course_content,
    course_access,
)
from core_platform.rbac import Permission, require_perm

from .course_access_permissions import (
    IsCourseMember,
    require_course_perm,
    restrict_to_member_courses,
)
from .course_delivery_serializers import (
    ActivityCompletionRuleSerializer,
    ActivityCompletionSerializer,
    ActivitySerializer,
    AvailabilityNodeSerializer,
    CourseCompletionCriteriaSerializer,
    CourseCompletionSettingsSerializer,
    CourseSectionSerializer,
)


def _can_edit_course(user, course_id, permissions=None):
    if not course_id:
        return False
    perms = permissions or (Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    access = course_access(user, course_id)
    return any(access.can(p) for p in perms)


class CourseSectionViewSet(viewsets.ModelViewSet):
    queryset = CourseSection.objects.all()
    serializer_class = CourseSectionSerializer
    permission_classes = [IsAuthenticated, IsCourseMember]

    def get_queryset(self):
        qs = super().get_queryset()
        qs = restrict_to_member_courses(qs, self.request.user, course_lookup="course")
        course_id = self.request.query_params.get("course_id")
        if course_id:
            qs = qs.filter(course_id=course_id)
        return qs.order_by("course_id", "order", "id")

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)

    @action(detail=False, methods=["post"], url_path="reorder")
    def reorder(self, request):
        course_id = request.data.get("course_id") or request.data.get("course")
        ordered_ids = request.data.get("ordered_ids") or []
        if not course_id or not ordered_ids:
            return Response(
                {"detail": "course_id and ordered_ids are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not _can_edit_course(request.user, int(course_id)):
            return Response(
                {"detail": "You cannot edit this course."},
                status=status.HTTP_403_FORBIDDEN,
            )
        sections = {
            s.id: s for s in CourseSection.objects.filter(
                course_id=course_id, id__in=ordered_ids,
            )
        }
        if len(sections) != len(set(ordered_ids)):
            return Response(
                {"detail": "Some sections do not belong to this course."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        for position, section_id in enumerate(ordered_ids):
            section = sections[section_id]
            section.order = position
            section.save(update_fields=["order", "updated_at"])
        return Response(
            CourseSectionSerializer(
                CourseSection.objects.filter(course_id=course_id).order_by("order", "id"),
                many=True,
            ).data
        )


class ActivityViewSet(viewsets.ModelViewSet):
    queryset = Activity.objects.select_related(
        "content_item", "assessment", "assignment", "lesson",
        "section", "course",
    ).all()
    serializer_class = ActivitySerializer
    permission_classes = [IsAuthenticated, IsCourseMember]

    def get_queryset(self):
        qs = super().get_queryset()
        qs = restrict_to_member_courses(qs, self.request.user, course_lookup="course")
        course_id = self.request.query_params.get("course_id")
        section_id = self.request.query_params.get("section_id")
        activity_type = self.request.query_params.get("activity_type")
        if course_id:
            qs = qs.filter(course_id=course_id)
        if section_id:
            qs = qs.filter(section_id=section_id)
        if activity_type:
            qs = qs.filter(activity_type=activity_type)
        return qs.order_by("section_id", "order", "id")

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["post"], url_path="move")
    def move(self, request, pk=None):
        activity = self.get_object()
        if not _can_edit_course(request.user, activity.course_id):
            return Response(
                {"detail": "You cannot edit this course."},
                status=status.HTTP_403_FORBIDDEN,
            )
        section_id = request.data.get("section")
        if section_id is not None:
            section = CourseSection.objects.filter(pk=section_id).first()
            if section is None or section.course_id != activity.course_id:
                return Response(
                    {"detail": "The target section must belong to this course."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            activity.section = section
        if "order" in request.data and request.data.get("order") is not None:
            activity.order = int(request.data["order"])
        elif "section" in request.data:
            last = (
                Activity.objects.filter(
                    course_id=activity.course_id,
                    section_id=activity.section_id,
                ).exclude(pk=activity.pk).order_by("-order").first()
            )
            activity.order = (last.order + 1) if last else 0
        if "indent" in request.data and request.data.get("indent") is not None:
            activity.indent = int(request.data["indent"])
        activity.save()
        return Response(ActivitySerializer(activity).data)

    @action(detail=True, methods=["get"], url_path="completion")
    def completion(self, request, pk=None):
        activity = self.get_object()
        user = request.user
        user_id = request.query_params.get("user_id")
        if user_id and int(user_id) != user.id:
            if not is_course_staff(user, activity.course) and not _can_edit_course(
                user, activity.course_id, (Permission.GRADE_MARK,),
            ):
                return Response(
                    {"detail": "You cannot view another user's completion."},
                    status=status.HTTP_403_FORBIDDEN,
                )
            from accounts.models import CustomUser
            user = get_object_or_404(CustomUser, pk=user_id)
        record = ActivityCompletion.objects.filter(
            activity=activity, user=user,
        ).first()
        if record is None:
            return Response({
                "activity": activity.id,
                "state": "incomplete",
                "viewed_at": None,
                "completed_at": None,
            })
        return Response(ActivityCompletionSerializer(record).data)

    @action(detail=True, methods=["post"], url_path="mark-viewed")
    def mark_viewed(self, request, pk=None):
        activity = self.get_object()
        if not can_view_course_content(request.user, activity.course_id):
            return Response(
                {"detail": "You do not have access to this course."},
                status=status.HTTP_403_FORBIDDEN,
            )
        availability = availability_service.evaluate_availability(
            "activity", activity.id, request.user,
        )
        if not availability.available and not is_course_staff(
            request.user, activity.course,
        ):
            return Response(
                {"detail": "; ".join(availability.reasons) or "Activity is locked."},
                status=status.HTTP_403_FORBIDDEN,
            )
        record = completion_service.record_view(activity, request.user)
        return Response(ActivityCompletionSerializer(record).data)

    @action(detail=True, methods=["post"], url_path="complete")
    def complete(self, request, pk=None):
        activity = self.get_object()
        if not can_view_course_content(request.user, activity.course_id):
            return Response(
                {"detail": "You do not have access to this course."},
                status=status.HTTP_403_FORBIDDEN,
            )
        availability = availability_service.evaluate_availability(
            "activity", activity.id, request.user,
        )
        if not availability.available and not is_course_staff(
            request.user, activity.course,
        ):
            return Response(
                {"detail": "; ".join(availability.reasons) or "Activity is locked."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if activity.content_item_id:
            from django.core.exceptions import ValidationError

            from academic.services import content_delivery_service as cds
            try:
                cds.mark_completed(item=activity.content_item, user=request.user)
            except ValidationError as exc:
                return Response(
                    {"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST,
                )
            record = ActivityCompletion.objects.filter(
                activity=activity, user=request.user,
            ).first()
        else:
            try:
                record = completion_service.set_manual_complete(
                    activity, request.user,
                )
            except ValueError as exc:
                return Response(
                    {"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST,
                )
        return Response(ActivityCompletionSerializer(record).data)

    @action(detail=True, methods=["post"], url_path="override")
    def override(self, request, pk=None):
        activity = self.get_object()
        if not _can_edit_course(
            request.user, activity.course_id,
            (Permission.COURSE_EDIT, Permission.CONTENT_BUILD, Permission.GRADE_MARK),
        ):
            return Response(
                {"detail": "You cannot override completion for this course."},
                status=status.HTTP_403_FORBIDDEN,
            )
        user_id = request.data.get("user")
        state = request.data.get("state")
        if not user_id or not state:
            return Response(
                {"detail": "user and state are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        from accounts.models import CustomUser
        target = get_object_or_404(CustomUser, pk=user_id)
        try:
            record = completion_service.override_completion(
                activity, target, state, actor=request.user,
                reason=request.data.get("reason", ""),
            )
        except ValueError as exc:
            return Response(
                {"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(ActivityCompletionSerializer(record).data)


class ActivityCompletionRuleViewSet(viewsets.ModelViewSet):
    queryset = ActivityCompletionRule.objects.select_related("activity").all()
    serializer_class = ActivityCompletionRuleSerializer
    permission_classes = [IsAuthenticated, IsCourseMember]

    def get_queryset(self):
        qs = super().get_queryset()
        qs = restrict_to_member_courses(
            qs, self.request.user, course_lookup="activity__course",
        )
        activity_id = self.request.query_params.get("activity_id")
        if activity_id:
            qs = qs.filter(activity_id=activity_id)
        return qs

    def _check_write(self, request, course_id):
        if not _can_edit_course(request.user, course_id):
            return Response(
                {"detail": "You cannot edit this course."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return None

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    def create(self, request, *args, **kwargs):
        activity = Activity.objects.filter(pk=request.data.get("activity")).first()
        if activity is None:
            return Response(
                {"detail": "activity is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        denied = self._check_write(request, activity.course_id)
        if denied:
            return denied
        return super().create(request, *args, **kwargs)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        denied = self._check_write(request, instance.activity.course_id)
        if denied:
            return denied
        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        instance = self.get_object()
        denied = self._check_write(request, instance.activity.course_id)
        if denied:
            return denied
        return super().partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        denied = self._check_write(request, instance.activity.course_id)
        if denied:
            return denied
        return super().destroy(request, *args, **kwargs)


class AvailabilityNodeViewSet(viewsets.ModelViewSet):
    queryset = AvailabilityNode.objects.all()
    serializer_class = AvailabilityNodeSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = super().get_queryset()
        ids = accessible_course_ids(self.request.user)
        if ids is not None:
            section_ids = CourseSection.objects.filter(course_id__in=ids).values_list(
                "id", flat=True,
            )
            activity_ids = Activity.objects.filter(course_id__in=ids).values_list(
                "id", flat=True,
            )
            item_ids = ContentItem.objects.filter(
                module__course_id__in=ids,
            ).values_list("id", flat=True)
            qs = qs.filter(
                Q(owner_type="section", owner_id__in=section_ids)
                | Q(owner_type="activity", owner_id__in=activity_ids)
                | Q(owner_type="content_item", owner_id__in=item_ids)
            )
        owner_type = self.request.query_params.get("owner_type")
        owner_id = self.request.query_params.get("owner_id")
        if owner_type:
            qs = qs.filter(owner_type=owner_type)
        if owner_id:
            qs = qs.filter(owner_id=owner_id)
        return qs.order_by("owner_type", "owner_id", "order", "id")

    def _course_for_data(self, data, instance=None):
        owner_type = data.get("owner_type") or getattr(instance, "owner_type", "")
        owner_id = data.get("owner_id") or getattr(instance, "owner_id", None)
        parent_id = data.get("parent")
        if parent_id:
            parent = AvailabilityNode.objects.filter(pk=parent_id).first()
            if parent:
                owner_type, owner_id = parent.owner_type, parent.owner_id
        if not owner_type or not owner_id:
            return None
        course = availability_service._owner_course(owner_type, int(owner_id))
        return course.id if course else None

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    def create(self, request, *args, **kwargs):
        course_id = self._course_for_data(request.data)
        if not _can_edit_course(request.user, course_id):
            return Response(
                {"detail": "You cannot edit this course."},
                status=status.HTTP_403_FORBIDDEN,
            )
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(created_by=request.user)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        course_id = self._course_for_data(request.data, instance)
        if not _can_edit_course(request.user, course_id):
            return Response(
                {"detail": "You cannot edit this course."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        instance = self.get_object()
        course_id = self._course_for_data(request.data, instance)
        if not _can_edit_course(request.user, course_id):
            return Response(
                {"detail": "You cannot edit this course."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return super().partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        course_id = self._course_for_data({}, instance)
        if not _can_edit_course(request.user, course_id):
            return Response(
                {"detail": "You cannot edit this course."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return super().destroy(request, *args, **kwargs)


class CourseCompletionSettingsViewSet(viewsets.ModelViewSet):
    queryset = CourseCompletionSettings.objects.all()
    serializer_class = CourseCompletionSettingsSerializer
    permission_classes = [IsAuthenticated, IsCourseMember]

    def get_queryset(self):
        qs = super().get_queryset()
        qs = restrict_to_member_courses(qs, self.request.user, course_lookup="course")
        course_id = self.request.query_params.get("course_id")
        if course_id:
            qs = qs.filter(course_id=course_id)
        return qs

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)


class CourseCompletionCriteriaViewSet(viewsets.ModelViewSet):
    queryset = CourseCompletionCriteria.objects.all()
    serializer_class = CourseCompletionCriteriaSerializer
    permission_classes = [IsAuthenticated, IsCourseMember]

    def get_queryset(self):
        qs = super().get_queryset()
        qs = restrict_to_member_courses(qs, self.request.user, course_lookup="course")
        course_id = self.request.query_params.get("course_id")
        if course_id:
            qs = qs.filter(course_id=course_id)
        return qs.order_by("course_id", "order", "id")

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)


class CoursePageView(APIView):
    """GET /api/academic/offerings/<offering_id>/course-page/"""

    def get(self, request, offering_id):
        offering = get_object_or_404(
            CourseOffering.objects.select_related("course"), pk=offering_id,
        )
        course = offering.course
        staff = is_course_staff(request.user, course)
        enrollment = Enrollment.objects.filter(
            student=request.user, course_offering=offering, status="active",
        ).first()
        if not staff and enrollment is None:
            return Response(
                {"detail": "You are not actively enrolled in this offering."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if enrollment is None:
            enrollment = _active_enrollment(request.user, course)

        sections = CourseSection.objects.filter(course=course).order_by("order", "id")
        completion_map = {}
        if not staff:
            completion_map = {
                c.activity_id: c
                for c in ActivityCompletion.objects.filter(
                    activity__course=course, user=request.user,
                )
            }

        sections_out = []
        for section in sections:
            if not staff and not section.is_visible:
                continue
            section_avail = availability_service.evaluate_availability(
                "section", section.id, request.user, enrollment,
            )
            section_locked = (not staff) and (not section_avail.available)
            activities = Activity.objects.filter(
                course=course, section=section,
            ).select_related(
                "content_item", "assessment", "assignment", "lesson",
                "choice", "feedback",
                "page", "label", "folder", "book", "subsection_section",
            ).order_by("order", "id")
            activity_rows = []
            for activity in activities:
                if not staff and (
                    not activity.visible_on_course_page or not activity.is_visible
                ):
                    continue
                avail = availability_service.evaluate_availability(
                    "activity", activity.id, request.user, enrollment,
                )
                locked = (not staff) and (not avail.available)
                completion = completion_map.get(activity.id)
                if completion is None:
                    completion_state = "not_started" if not staff else "incomplete"
                    completed_at = None
                else:
                    completion_state = completion.state
                    completed_at = completion.completed_at
                row = {
                    "id": activity.id,
                    "activity_type": activity.activity_type,
                    "title": activity.title,
                    "order": activity.order,
                    "indent": activity.indent,
                    "group_mode": activity.group_mode,
                    "completion_mode": activity.completion_mode,
                    "visible_on_course_page": activity.visible_on_course_page,
                    "release_at": activity.release_at,
                    "hide_at": activity.hide_at,
                    "locked": locked,
                    "lock_reason": "; ".join(avail.reasons) if locked else "",
                    "completion_state": completion_state,
                    "completed_at": completed_at,
                    "content_item_id": activity.content_item_id,
                    "assessment_id": activity.assessment_id,
                    "assignment_id": activity.assignment_id,
                    "lesson_id": activity.lesson_id,
                    "choice_id": activity.choice_id,
                    "feedback_id": activity.feedback_id,
                    "page_id": activity.page_id,
                    "label_id": activity.label_id,
                    "folder_id": activity.folder_id,
                    "book_id": activity.book_id,
                    "subsection_section_id": activity.subsection_section_id,
                }
                if activity.content_item_id:
                    row["content_type"] = activity.content_item.content_type
                    row["is_formative"] = activity.content_item.is_formative
                if activity.assessment_id:
                    row["assessment_status"] = activity.assessment.status
                if activity.assignment_id:
                    row["assignment_status"] = (
                        "published" if activity.assignment.is_published else "draft"
                    )
                if activity.lesson_id:
                    row["lesson_status"] = activity.lesson.status
                if activity.choice_id:
                    row["choice_status"] = (
                        "published" if activity.choice.is_published else "draft"
                    )
                if activity.feedback_id:
                    row["feedback_status"] = (
                        "published" if activity.feedback.is_published else "draft"
                    )
                activity_rows.append(row)
            sections_out.append({
                "id": section.id,
                "title": section.title,
                "summary": section.summary,
                "order": section.order,
                "is_visible": section.is_visible,
                "is_highlighted": section.is_highlighted,
                "locked": section_locked,
                "lock_reason": "; ".join(section_avail.reasons) if section_locked else "",
                "activities": activity_rows,
            })
        return Response({
            "offering_id": offering.id,
            "course_id": course.id,
            "course_title": course.title,
            "format": course.format,
            "is_staff": staff,
            "sections": sections_out,
        })


class CourseCompletionReportView(APIView):
    """GET /api/courses/<course_id>/completion/report/ — staff only."""

    permission_classes = [IsAuthenticated]

    def get(self, request, course_id):
        from accounts.models import CustomUser
        from academic.models import Course
        from academic.services.course_access import course_access
        course = get_object_or_404(Course, pk=course_id)
        access = course_access(request.user, course_id)
        if not access.is_member:
            return Response(
                {"detail": "You do not have access to this course."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if not access.is_staff:
            return Response(
                {"detail": "Only course staff can view the completion report."},
                status=status.HTTP_403_FORBIDDEN,
            )
        student_ids = list(
            Enrollment.objects.filter(
                course_offering__course=course, status="active",
            ).values_list("student_id", flat=True).distinct()
        )
        students = CustomUser.objects.filter(id__in=student_ids).order_by(
            "last_name", "first_name", "id",
        )
        rows = []
        complete_count = 0
        for student in students:
            enrollment = Enrollment.objects.filter(
                student=student, course_offering__course=course, status="active",
            ).first()
            completion = completion_service.evaluate_course_completion(
                course, student, enrollment=enrollment,
            )
            if completion.status == "complete":
                complete_count += 1
            rows.append({
                "student_id": student.id,
                "student_name": student.get_full_name(),
                "status": completion.status,
                "criteria_status": completion.criteria_status,
                "time_completed": completion.time_completed,
            })
        total = len(rows)
        return Response({
            "course_id": course.id,
            "total": total,
            "complete": complete_count,
            "incomplete": total - complete_count,
            "completion_rate": round(complete_count / total * 100, 2) if total else 0,
            "students": rows,
        })


class CourseCompletionView(APIView):
    """GET /api/academic/courses/<course_id>/completion/me/ (and ?user_id= for staff)"""

    def get(self, request, course_id):
        from academic.models import Course
        course = get_object_or_404(Course, pk=course_id)
        target = request.user
        target_id = request.query_params.get("user_id")
        if target_id and int(target_id) != request.user.id:
            if not is_course_staff(request.user, course) and not _can_edit_course(
                request.user, course.id, (Permission.GRADE_MARK,),
            ):
                return Response(
                    {"detail": "You cannot view another user's completion."},
                    status=status.HTTP_403_FORBIDDEN,
                )
            from accounts.models import CustomUser
            target = get_object_or_404(CustomUser, pk=target_id)
        elif not is_course_staff(request.user, course):
            if not Enrollment.objects.filter(
                student=request.user, course_offering__course=course,
                status="active",
            ).exists():
                return Response(
                    {"detail": "You are not enrolled in this course."},
                    status=status.HTTP_403_FORBIDDEN,
                )
        enrollment = Enrollment.objects.filter(
            student=target, course_offering__course=course, status="active",
        ).first()
        completion = completion_service.evaluate_course_completion(
            course, target, enrollment=enrollment,
        )
        return Response({
            "course_id": course.id,
            "user_id": target.id,
            "status": completion.status,
            "criteria_status": completion.criteria_status,
            "time_enrolled": completion.time_enrolled,
            "time_completed": completion.time_completed,
        })
