"""Serializers for Phase 0 course delivery models."""
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from academic.models import (
    Activity,
    ActivityCompletion,
    ActivityCompletionRule,
    AvailabilityNode,
    CourseCompletionCriteria,
    CourseCompletionSettings,
    CourseSection,
)


class CourseSectionSerializer(serializers.ModelSerializer):
    class Meta:
        model = CourseSection
        fields = [
            "id", "course", "title", "summary", "order", "is_visible",
            "is_highlighted", "format_component", "format_item_id",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class ActivitySerializer(serializers.ModelSerializer):
    class Meta:
        model = Activity
        fields = [
            "id", "course", "section", "activity_type", "title",
            "content_item", "assessment", "assignment", "lesson", "choice",
            "feedback", "page", "label", "folder", "book", "subsection_section",
            "order", "indent",
            "is_visible", "visible_on_course_page", "idnumber",
            "group_mode", "group_set", "completion_mode",
            "release_at", "hide_at", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate(self, attrs):
        course = attrs.get("course") or getattr(self.instance, "course", None)
        section = attrs.get("section", getattr(self.instance, "section", None))
        content_item = attrs.get(
            "content_item", getattr(self.instance, "content_item", None),
        )
        assessment = attrs.get(
            "assessment", getattr(self.instance, "assessment", None),
        )
        if course is None and content_item is not None:
            course = content_item.module.course
            attrs["course"] = course
        if course is None and assessment is not None:
            course = assessment.course_offering.course
            attrs["course"] = course
        assignment = attrs.get(
            "assignment", getattr(self.instance, "assignment", None),
        )
        lesson = attrs.get(
            "lesson", getattr(self.instance, "lesson", None),
        )
        if course is None and assignment is not None:
            course = assignment.offering.course
            attrs["course"] = course
        if course is None and lesson is not None:
            course = lesson.offering.course
            attrs["course"] = course
        choice = attrs.get("choice", getattr(self.instance, "choice", None))
        if course is None and choice is not None:
            course = choice.offering.course
            attrs["course"] = course
        feedback = attrs.get(
            "feedback", getattr(self.instance, "feedback", None),
        )
        if course is None and feedback is not None:
            course = feedback.offering.course
            attrs["course"] = course
        targets = [content_item, assessment, assignment, lesson, choice, feedback]
        for field in ("page", "label", "folder", "book"):
            target = attrs.get(field, getattr(self.instance, field, None))
            targets.append(target)
            if course is None and target is not None:
                course = target.course
                attrs["course"] = course
        if course is None:
            raise serializers.ValidationError({"course": "This field is required."})
        if sum(bool(x) for x in targets) > 1:
            raise serializers.ValidationError(
                {"activity_type": "Link one activity target only."}
            )
        if section is not None and section.course_id != course.id:
            raise serializers.ValidationError(
                {"section": "The section must belong to the same course."}
            )
        instance = self.instance or Activity()
        for attr, value in attrs.items():
            setattr(instance, attr, value)
        try:
            instance.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict)
        return attrs


class AvailabilityNodeSerializer(serializers.ModelSerializer):
    class Meta:
        model = AvailabilityNode
        fields = [
            "id", "owner_type", "owner_id", "parent", "node_type",
            "operator", "condition_type", "params", "negate", "order",
            "description", "created_by", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_by", "created_at", "updated_at"]

    def validate(self, attrs):
        parent = attrs.get("parent", getattr(self.instance, "parent", None))
        if parent is not None:
            attrs["owner_type"] = parent.owner_type
            attrs["owner_id"] = parent.owner_id
        instance = self.instance or AvailabilityNode()
        for attr, value in attrs.items():
            setattr(instance, attr, value)
        try:
            instance.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict)
        return attrs


class ActivityCompletionRuleSerializer(serializers.ModelSerializer):
    class Meta:
        model = ActivityCompletionRule
        fields = [
            "id", "activity", "mode", "require_view", "require_grade",
            "require_pass_grade", "require_submit",
            "require_attempts_exhausted", "min_attempts",
            "min_time_seconds", "require_end_reached", "expected_at",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class ActivityCompletionSerializer(serializers.ModelSerializer):
    class Meta:
        model = ActivityCompletion
        fields = [
            "id", "activity", "user", "state", "viewed_at", "completed_at",
            "time_spent_seconds", "source", "override_by",
            "override_reason", "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "user", "created_at", "updated_at",
        ]


class CourseCompletionSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = CourseCompletionSettings
        fields = [
            "id", "course", "enabled", "aggregation_method",
            "aggregation_value", "updated_at",
        ]
        read_only_fields = ["id", "updated_at"]


class CourseCompletionCriteriaSerializer(serializers.ModelSerializer):
    class Meta:
        model = CourseCompletionCriteria
        fields = [
            "id", "course", "criteria_type", "params", "is_active",
            "order", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate(self, attrs):
        instance = self.instance or CourseCompletionCriteria()
        for attr, value in attrs.items():
            setattr(instance, attr, value)
        try:
            instance.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict)
        return attrs
