"""Serializers for Phase 4 content resources."""
import os

from rest_framework import serializers

from academic.models import (
    BookChapter,
    CourseBook,
    CourseFolder,
    CourseLabel,
    CoursePage,
    FolderFile,
)
from academic.services.assignment_file_service import ALLOWED_FILE_EXTENSIONS
from core_platform.quotas import QuotaExceeded, validate_upload_size


class CoursePageSerializer(serializers.ModelSerializer):
    class Meta:
        model = CoursePage
        fields = [
            "id", "course", "title", "intro", "content", "display_options",
            "created_by", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_by", "created_at", "updated_at"]


class CourseLabelSerializer(serializers.ModelSerializer):
    class Meta:
        model = CourseLabel
        fields = [
            "id", "course", "title", "content",
            "created_by", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_by", "created_at", "updated_at"]


class CourseFolderSerializer(serializers.ModelSerializer):
    class Meta:
        model = CourseFolder
        fields = [
            "id", "course", "title", "intro", "show_expanded",
            "show_download_button", "created_by", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_by", "created_at", "updated_at"]


class FolderFileSerializer(serializers.ModelSerializer):
    class Meta:
        model = FolderFile
        fields = [
            "id", "folder", "name", "description", "file",
            "created_by", "created_at",
        ]
        read_only_fields = ["id", "created_by", "created_at"]

    def validate_file(self, upload):
        name = os.path.basename(upload.name or "")
        ext = os.path.splitext(name)[1].lower().lstrip(".")
        if ext not in ALLOWED_FILE_EXTENSIONS:
            raise serializers.ValidationError(
                f"File type '.{ext}' is not allowed."
            )
        if (upload.size or 0) <= 0:
            raise serializers.ValidationError("The file is empty.")
        try:
            validate_upload_size(upload)
        except QuotaExceeded as exc:
            raise serializers.ValidationError(str(exc))
        return upload

    def validate(self, attrs):
        # Per-course storage quota (P3 H10), crediting a replaced file.
        upload = attrs.get("file")
        folder = attrs.get("folder") or getattr(self.instance, "folder", None)
        if upload is not None and folder is not None:
            from academic.services.storage_quota import check_course_quota

            replacing = 0
            if self.instance is not None and self.instance.file:
                try:
                    replacing = self.instance.file.size or 0
                except Exception:
                    replacing = 0
            try:
                check_course_quota(
                    folder.course, upload.size or 0,
                    replacing_bytes=replacing,
                )
            except QuotaExceeded as exc:
                raise serializers.ValidationError({"file": str(exc)})
        if not attrs.get("name"):
            upload = attrs.get("file") or getattr(self.instance, "file", None)
            if upload is not None:
                attrs["name"] = os.path.basename(getattr(upload, "name", "") or "")
        return attrs


class BookChapterSerializer(serializers.ModelSerializer):
    class Meta:
        model = BookChapter
        fields = [
            "id", "book", "title", "content", "order", "is_visible",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class CourseBookSerializer(serializers.ModelSerializer):
    chapters = BookChapterSerializer(many=True, read_only=True)

    class Meta:
        model = CourseBook
        fields = [
            "id", "course", "title", "intro", "numbering", "nav_style",
            "custom_titles", "chapters",
            "created_by", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "chapters", "created_by", "created_at", "updated_at"]
