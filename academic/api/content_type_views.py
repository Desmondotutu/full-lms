"""API views for Phase 4 content resources: page, label, folder, book."""
from rest_framework import status, viewsets
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from academic.models import (
    BookChapter,
    CourseBook,
    CourseFolder,
    CourseLabel,
    CoursePage,
    FolderFile,
)
from academic.services.course_access import course_access
from core_platform.rbac import Permission

from .content_type_serializers import (
    BookChapterSerializer,
    CourseBookSerializer,
    CourseFolderSerializer,
    CourseLabelSerializer,
    CoursePageSerializer,
    FolderFileSerializer,
)
from .course_access_permissions import IsCourseMember, restrict_to_member_courses


def _can_edit_course(user, course_id):
    if not course_id:
        return False
    access = course_access(user, course_id)
    return any(
        access.can(p) for p in (Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    )


def _denied(request, course_id):
    if _can_edit_course(request.user, course_id):
        return None
    return Response(
        {"detail": "You cannot edit this course."},
        status=status.HTTP_403_FORBIDDEN,
    )


class _CourseContentBase(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated, IsCourseMember]
    creator_field = "created_by"

    def get_queryset(self):
        qs = super().get_queryset()
        return restrict_to_member_courses(
            qs, self.request.user, course_lookup=self.course_lookup,
        )

    def _course_for_create(self, validated_data):
        course = validated_data.get("course")
        return course.id if course is not None else None

    def _course_for_instance(self, instance):
        return instance.course_id

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        denied = _denied(
            request, self._course_for_create(serializer.validated_data),
        )
        if denied:
            return denied
        if self.creator_field:
            serializer.save(**{self.creator_field: request.user})
        else:
            serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        denied = _denied(request, self._course_for_instance(instance))
        if denied:
            return denied
        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        instance = self.get_object()
        denied = _denied(request, self._course_for_instance(instance))
        if denied:
            return denied
        return super().partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        denied = _denied(request, self._course_for_instance(instance))
        if denied:
            return denied
        return super().destroy(request, *args, **kwargs)


class CoursePageViewSet(_CourseContentBase):
    queryset = CoursePage.objects.select_related("course").all()
    serializer_class = CoursePageSerializer
    course_lookup = "course"

    def get_queryset(self):
        qs = super().get_queryset()
        course_id = self.request.query_params.get("course_id")
        if course_id:
            qs = qs.filter(course_id=course_id)
        return qs.order_by("course_id", "id")


class CourseLabelViewSet(_CourseContentBase):
    queryset = CourseLabel.objects.select_related("course").all()
    serializer_class = CourseLabelSerializer
    course_lookup = "course"

    def get_queryset(self):
        qs = super().get_queryset()
        course_id = self.request.query_params.get("course_id")
        if course_id:
            qs = qs.filter(course_id=course_id)
        return qs.order_by("course_id", "id")


class CourseFolderViewSet(_CourseContentBase):
    queryset = CourseFolder.objects.select_related("course").all()
    serializer_class = CourseFolderSerializer
    course_lookup = "course"

    def get_queryset(self):
        qs = super().get_queryset()
        course_id = self.request.query_params.get("course_id")
        if course_id:
            qs = qs.filter(course_id=course_id)
        return qs.order_by("course_id", "id")


class FolderFileViewSet(_CourseContentBase):
    queryset = FolderFile.objects.select_related("folder__course").all()
    serializer_class = FolderFileSerializer
    course_lookup = "folder__course"
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get_queryset(self):
        qs = super().get_queryset()
        folder_id = self.request.query_params.get("folder_id")
        if folder_id:
            qs = qs.filter(folder_id=folder_id)
        return qs.order_by("folder_id", "id")

    def _course_for_create(self, validated_data):
        folder = validated_data.get("folder")
        return folder.course_id if folder is not None else None

    def _course_for_instance(self, instance):
        return instance.folder.course_id


class CourseBookViewSet(_CourseContentBase):
    queryset = CourseBook.objects.select_related("course").prefetch_related("chapters").all()
    serializer_class = CourseBookSerializer
    course_lookup = "course"

    def get_queryset(self):
        qs = super().get_queryset()
        course_id = self.request.query_params.get("course_id")
        if course_id:
            qs = qs.filter(course_id=course_id)
        return qs.order_by("course_id", "id")


class BookChapterViewSet(_CourseContentBase):
    queryset = BookChapter.objects.select_related("book__course").all()
    serializer_class = BookChapterSerializer
    course_lookup = "book__course"
    creator_field = None

    def get_queryset(self):
        qs = super().get_queryset()
        book_id = self.request.query_params.get("book_id")
        if book_id:
            qs = qs.filter(book_id=book_id)
        return qs.order_by("book_id", "order", "id")

    def _course_for_create(self, validated_data):
        book = validated_data.get("book")
        return book.course_id if book is not None else None

    def _course_for_instance(self, instance):
        return instance.book.course_id
