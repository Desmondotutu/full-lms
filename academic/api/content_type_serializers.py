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
from academic.services.assignment_file_service import (
    ALLOWED_FILE_EXTENSIONS,
    MAX_FILE_SIZE,
    MAX_FILE_SIZE_MB,
)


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
        if upload.size > MAX_FILE_SIZE:
            raise serializers.ValidationError(
                f"File is too large. Maximum size is {MAX_FILE_SIZE_MB} MB."
            )
        return upload

    def validate(self, attrs):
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
