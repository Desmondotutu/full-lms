"""Phase 4 content resource models: page, label, folder and book.

Each resource belongs to a Course and is placed in a section through the
unified Phase 0 Activity row, like ContentItem and Assessment.
"""
import os
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


def folder_file_path(instance, filename):
    ext = os.path.splitext(filename)[1].lower()
    return f"course_folders/{uuid.uuid4().hex}{ext}"


class CoursePage(models.Model):
    """A single rich HTML page resource."""

    course = models.ForeignKey(
        "academic.Course", on_delete=models.CASCADE, related_name="course_pages",
    )
    title = models.CharField(max_length=255)
    intro = models.TextField(blank=True)
    content = models.TextField(blank=True)
    display_options = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="course_pages_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["course_id", "id"]

    def __str__(self):
        return self.title

    def clean(self):
        if not (self.title or "").strip():
            raise ValidationError({"title": "A page needs a title."})


class CourseLabel(models.Model):
    """Text or HTML shown inline on the course page."""

    course = models.ForeignKey(
        "academic.Course", on_delete=models.CASCADE, related_name="course_labels",
    )
    title = models.CharField(max_length=255, blank=True)
    content = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="course_labels_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["course_id", "id"]

    def __str__(self):
        return self.title or self.content[:40] or "Label"

    def clean(self):
        if not (self.content or "").strip():
            raise ValidationError({"content": "A label needs content."})


class CourseFolder(models.Model):
    """A folder resource that lists files."""

    course = models.ForeignKey(
        "academic.Course", on_delete=models.CASCADE, related_name="course_folders",
    )
    title = models.CharField(max_length=255)
    intro = models.TextField(blank=True)
    show_expanded = models.BooleanField(default=True)
    show_download_button = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="course_folders_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["course_id", "id"]

    def __str__(self):
        return self.title

    def clean(self):
        if not (self.title or "").strip():
            raise ValidationError({"title": "A folder needs a title."})


class FolderFile(models.Model):
    """One file inside a CourseFolder."""

    folder = models.ForeignKey(
        CourseFolder, on_delete=models.CASCADE, related_name="files",
    )
    name = models.CharField(max_length=255, blank=True)
    description = models.TextField(blank=True)
    file = models.FileField(upload_to=folder_file_path)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="folder_files_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["folder_id", "id"]

    def __str__(self):
        return self.name or self.file.name


class CourseBook(models.Model):
    """A multi-chapter book resource."""

    NUMBERING_CHOICES = [
        ("none", "No numbering"),
        ("numbers", "Numbers"),
        ("bullets", "Bullets"),
    ]
    NAV_STYLE_CHOICES = [
        ("toc", "Table of contents"),
        ("prevnext", "Previous / next only"),
        ("both", "Table of contents and previous / next"),
    ]

    course = models.ForeignKey(
        "academic.Course", on_delete=models.CASCADE, related_name="course_books",
    )
    title = models.CharField(max_length=255)
    intro = models.TextField(blank=True)
    numbering = models.CharField(
        max_length=20, choices=NUMBERING_CHOICES, default="numbers",
    )
    nav_style = models.CharField(
        max_length=20, choices=NAV_STYLE_CHOICES, default="both",
    )
    custom_titles = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="course_books_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["course_id", "id"]

    def __str__(self):
        return self.title

    def clean(self):
        if not (self.title or "").strip():
            raise ValidationError({"title": "A book needs a title."})


class BookChapter(models.Model):
    """One chapter in a CourseBook. Chapters may be hidden individually."""

    book = models.ForeignKey(
        CourseBook, on_delete=models.CASCADE, related_name="chapters",
    )
    title = models.CharField(max_length=255)
    content = models.TextField(blank=True)
    order = models.PositiveIntegerField(default=0)
    is_visible = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["book_id", "order", "id"]

    def __str__(self):
        return self.title

    def clean(self):
        if not (self.title or "").strip():
            raise ValidationError({"title": "A chapter needs a title."})
