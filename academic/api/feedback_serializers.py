"""Serializers for Phase 5 Feedback activities."""
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from academic.models import (
    CourseSection,
    Feedback,
    FeedbackOption,
    FeedbackQuestion,
    FeedbackResponse,
)
from academic.services import feedback_service


def _run_model_clean(serializer, attrs):
    instance = serializer.instance or serializer.Meta.model()
    for attr, value in attrs.items():
        setattr(instance, attr, value)
    try:
        instance.clean()
    except DjangoValidationError as exc:
        raise serializers.ValidationError(exc.message_dict)


class FeedbackOptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = FeedbackOption
        fields = ["id", "question", "text", "sort_order", "created_at", "updated_at"]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate(self, attrs):
        _run_model_clean(self, attrs)
        return attrs


class FeedbackQuestionSerializer(serializers.ModelSerializer):
    options = FeedbackOptionSerializer(many=True, read_only=True)

    class Meta:
        model = FeedbackQuestion
        fields = [
            "id", "feedback", "text", "question_type", "required",
            "sort_order", "likert_points", "likert_min_label",
            "likert_max_label", "options", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate(self, attrs):
        _run_model_clean(self, attrs)
        return attrs


class FeedbackSerializer(serializers.ModelSerializer):
    section = serializers.PrimaryKeyRelatedField(
        queryset=CourseSection.objects.all(), required=False, allow_null=True,
        write_only=True,
    )
    section_id = serializers.SerializerMethodField()
    section_title = serializers.SerializerMethodField()
    questions = serializers.SerializerMethodField()
    has_submitted = serializers.SerializerMethodField()
    submitted_count = serializers.SerializerMethodField()
    can_submit = serializers.SerializerMethodField()
    is_open = serializers.SerializerMethodField()
    results = serializers.SerializerMethodField()
    total_responses = serializers.SerializerMethodField()
    can_manage = serializers.SerializerMethodField()

    class Meta:
        model = Feedback
        fields = [
            "id", "offering", "title", "intro", "is_published",
            "anonymous", "multiple_submissions",
            "time_open", "time_close", "completion_submit",
            "section", "section_id", "section_title",
            "questions", "has_submitted", "submitted_count", "can_submit",
            "is_open", "results", "total_responses", "can_manage",
            "created_by", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_by", "created_at", "updated_at"]

    def _request_user(self):
        return getattr(self.context.get("request"), "user", None)

    def _cached(self, key, obj, compute):
        cache = self.context.setdefault("_feedback_cache", {})
        slot = cache.setdefault(key, {})
        if obj.pk not in slot:
            slot[obj.pk] = compute()
        return slot[obj.pk]

    def _is_staff(self, obj):
        return self._cached(
            "is_staff", obj,
            lambda: feedback_service.is_feedback_staff(
                self._request_user(), obj,
            ),
        )

    def _summary(self, obj):
        return self._cached(
            "summary", obj, lambda: feedback_service.summary_for(obj),
        )

    def _section(self, obj):
        placement = getattr(obj, "activity_placement", None)
        return placement.section if placement is not None else None

    def get_section_id(self, obj):
        section = self._section(obj)
        return section.id if section is not None else None

    def get_section_title(self, obj):
        section = self._section(obj)
        return section.title if section is not None else None

    def get_questions(self, obj):
        return [
            {
                "id": question.id,
                "text": question.text,
                "question_type": question.question_type,
                "required": question.required,
                "sort_order": question.sort_order,
                "likert_points": question.likert_points,
                "likert_min_label": question.likert_min_label,
                "likert_max_label": question.likert_max_label,
                "options": [
                    {
                        "id": option.id,
                        "text": option.text,
                        "sort_order": option.sort_order,
                    }
                    for option in question.options.all().order_by(
                        "sort_order", "id",
                    )
                ],
            }
            for question in obj.questions.all().order_by("sort_order", "id")
        ]

    def _responses(self, obj):
        user = self._request_user()
        if not obj.pk or not getattr(user, "is_authenticated", False):
            return []
        return list(
            FeedbackResponse.objects.filter(feedback=obj, student=user)
            .values_list("id", flat=True)
        )

    def get_has_submitted(self, obj):
        return bool(self._responses(obj))

    def get_submitted_count(self, obj):
        return len(self._responses(obj))

    def get_can_submit(self, obj):
        user = self._request_user()
        if not obj.is_published or not feedback_service.is_enrolled(obj, user):
            return False
        if not self.get_is_open(obj):
            return False
        return obj.multiple_submissions or not self._responses(obj)

    def get_is_open(self, obj):
        return feedback_service.is_open(obj)

    def get_results(self, obj):
        if not self._is_staff(obj):
            return None
        return self._summary(obj)

    def get_total_responses(self, obj):
        if not self._is_staff(obj):
            return None
        return self._summary(obj)["total_responses"]

    def get_can_manage(self, obj):
        return self._is_staff(obj)

    def validate(self, attrs):
        section = attrs.get("section")
        if section is not None:
            offering = attrs.get("offering") or getattr(
                self.instance, "offering", None,
            )
            if offering is not None and section.course_id != offering.course_id:
                raise serializers.ValidationError(
                    {"section": "The section must belong to the feedback's course."}
                )
        model_attrs = {
            key: value for key, value in attrs.items() if key != "section"
        }
        _run_model_clean(self, model_attrs)
        return attrs
