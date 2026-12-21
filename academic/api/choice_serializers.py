"""Serializers for Phase 5 Choice activities."""
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from academic.models import Choice, ChoiceOption, CourseSection
from academic.services import choice_service


def _run_model_clean(serializer, attrs):
    instance = serializer.instance or serializer.Meta.model()
    for attr, value in attrs.items():
        setattr(instance, attr, value)
    try:
        instance.clean()
    except DjangoValidationError as exc:
        raise serializers.ValidationError(exc.message_dict)


class ChoiceOptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = ChoiceOption
        fields = [
            "id", "choice", "text", "max_answers", "sort_order", "is_active",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate(self, attrs):
        _run_model_clean(self, attrs)
        return attrs


class ChoiceSerializer(serializers.ModelSerializer):
    section = serializers.PrimaryKeyRelatedField(
        queryset=CourseSection.objects.all(), required=False, allow_null=True,
        write_only=True,
    )
    section_id = serializers.SerializerMethodField()
    section_title = serializers.SerializerMethodField()
    options = serializers.SerializerMethodField()
    my_answers = serializers.SerializerMethodField()
    has_submitted = serializers.SerializerMethodField()
    can_submit = serializers.SerializerMethodField()
    is_open = serializers.SerializerMethodField()
    results_visible = serializers.SerializerMethodField()
    results = serializers.SerializerMethodField()
    total_answers = serializers.SerializerMethodField()
    can_manage = serializers.SerializerMethodField()

    class Meta:
        model = Choice
        fields = [
            "id", "offering", "title", "intro", "is_published",
            "allow_multiple", "allow_update", "limit_answers",
            "include_inactive", "results_visibility",
            "time_open", "time_close", "completion_submit",
            "section", "section_id", "section_title",
            "options", "my_answers", "has_submitted", "can_submit", "is_open",
            "results_visible", "results", "total_answers", "can_manage",
            "created_by", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_by", "created_at", "updated_at"]

    def _request_user(self):
        return getattr(self.context.get("request"), "user", None)

    def _cached(self, key, obj, compute):
        cache = self.context.setdefault("_choice_cache", {})
        slot = cache.setdefault(key, {})
        if obj.pk not in slot:
            slot[obj.pk] = compute()
        return slot[obj.pk]

    def _is_staff(self, obj):
        return self._cached(
            "is_staff", obj,
            lambda: choice_service.is_choice_staff(self._request_user(), obj),
        )

    def _answer_ids(self, obj):
        return self._cached(
            "answers", obj,
            lambda: choice_service.my_answer_ids(obj, self._request_user()),
        )

    def _results(self, obj):
        return self._cached(
            "results", obj, lambda: choice_service.results_for(obj),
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

    def get_options(self, obj):
        qs = obj.options.all()
        if not self._is_staff(obj):
            qs = qs.filter(is_active=True)
        return [
            {
                "id": option.id,
                "text": option.text,
                "max_answers": option.max_answers,
                "sort_order": option.sort_order,
                "is_active": option.is_active,
            }
            for option in qs.order_by("sort_order", "id")
        ]

    def get_my_answers(self, obj):
        return self._answer_ids(obj)

    def get_has_submitted(self, obj):
        return bool(self._answer_ids(obj))

    def get_can_submit(self, obj):
        if not obj.is_published or not choice_service.is_enrolled(
            obj, self._request_user(),
        ):
            return False
        if not self.get_is_open(obj):
            return False
        return obj.allow_update or not self._answer_ids(obj)

    def get_is_open(self, obj):
        return choice_service.is_open(obj)

    def get_results_visible(self, obj):
        return self._cached(
            "results_visible", obj,
            lambda: choice_service.results_visible(obj, self._request_user()),
        )

    def get_results(self, obj):
        if not self.get_results_visible(obj):
            return None
        return self._results(obj)["results"]

    def get_total_answers(self, obj):
        if not self.get_results_visible(obj):
            return None
        return self._results(obj)["total_answers"]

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
                    {"section": "The section must belong to the choice's course."}
                )
        model_attrs = {
            key: value for key, value in attrs.items() if key != "section"
        }
        _run_model_clean(self, model_attrs)
        return attrs
