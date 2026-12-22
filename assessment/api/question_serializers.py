"""
Serializers for TG-3.1: Question Bank API.
"""
from rest_framework import serializers

from assessment.models import (
    ObjectiveAnswerKey,
    Question,
    QuestionCategory,
    QuestionMedia,
    QuestionVersion,
)


class QuestionCategorySerializer(serializers.ModelSerializer):
    """Full serializer for question categories (admin operations)."""
    parent_id = serializers.PrimaryKeyRelatedField(
        source="parent", queryset=QuestionCategory.objects.all(), write_only=True,
        # default=None (rather than just required=False) is load-bearing:
        # ModelSerializer attaches a UniqueTogetherValidator from
        # unique_together=(parent, code), whose enforce_required_fields()
        # raises "This field is required" for ANY create that omits parent —
        # i.e. every root-level bank, because the field's source is absent
        # from validated_data. With default=None the source is always
        # present, and the validator skips uniqueness when the value is
        # None (SQL NULL semantics), so root banks create normally.
        required=False, allow_null=True, default=None,
    )
    parent_code = serializers.CharField(source="parent.code", read_only=True)
    children_count = serializers.SerializerMethodField()
    question_count = serializers.SerializerMethodField()

    class Meta:
        model = QuestionCategory
        fields = [
            "id", "name", "code", "parent_id", "parent_code",
            "description", "sort_order", "is_active",
            "children_count", "question_count", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def get_children_count(self, obj) -> int:
        return obj.children.count()

    def get_question_count(self, obj) -> int:
        return obj.questions.count()


class QuestionCategoryTreeSerializer(serializers.ModelSerializer):
    """Nested tree representation for the category browser."""
    children = serializers.SerializerMethodField()

    class Meta:
        model = QuestionCategory
        fields = ["id", "name", "code", "children"]

    def get_children(self, obj) -> list:
        return self.__class__(
            obj.children.filter(is_active=True),
            many=True,
        ).data


class ObjectiveAnswerKeySerializer(serializers.ModelSerializer):
    class Meta:
        model = ObjectiveAnswerKey
        fields = [
            "id", "question_version", "correct_answer",
            "partial_credit_rules", "explanation",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class QuestionVersionSerializer(serializers.ModelSerializer):
    """Immutable question version — answer_key is stripped for non-instructor roles."""
    answer_key = serializers.SerializerMethodField()
    answers = serializers.SerializerMethodField()
    hints = serializers.SerializerMethodField()
    published_by_name = serializers.CharField(
        source="published_by.get_full_name", read_only=True,
    )

    class Meta:
        model = QuestionVersion
        fields = [
            "id", "question", "version_number",
            "content", "points", "partial_credit",
            "negative_marking", "negative_marking_penalty",
            "answer_key", "bank_entry", "status", "default_mark",
            "penalty", "general_feedback", "general_feedback_format",
            "combined_feedback", "answers", "hints",
            "published_by", "published_by_name",
            "published_at", "change_summary",
        ]
        read_only_fields = [
            "id", "published_by", "published_by_name", "published_at",
            "answers", "hints",
        ]

    def get_answer_key(self, obj):
        """QA-GATE-3.1: Only reveal answer keys to authorized roles (instructor, admin)."""
        request = self.context.get("request")
        if request and request.user.is_authenticated:
            if request.user.role in ("instructor", "institution_admin", "platform_admin"):
                if hasattr(obj, "answer_key") and obj.answer_key is not None:
                    return ObjectiveAnswerKeySerializer(obj.answer_key).data
        return None

    def _is_staff(self) -> bool:
        request = self.context.get("request")
        return bool(
            request and request.user.is_authenticated
            and request.user.role in (
                "instructor", "institution_admin", "platform_admin",
            )
        )

    def get_answers(self, obj):
        """Fraction/feedback rows are only visible to authorized roles."""
        if not self._is_staff():
            return []
        return [
            {
                "id": a.id, "answer": a.answer, "answer_format": a.answer_format,
                "fraction": str(a.fraction), "feedback": a.feedback,
                "feedback_format": a.feedback_format, "sort_order": a.sort_order,
            }
            for a in obj.answers.all()
        ]

    def get_hints(self, obj):
        return [
            {
                "id": h.id, "order": h.order, "text": h.text,
                "text_format": h.text_format,
                "options": h.options if self._is_staff() else {},
            }
            for h in obj.hints.all()
        ]


class QuestionMediaSerializer(serializers.ModelSerializer):
    uploaded_by_name = serializers.CharField(
        source="uploaded_by.get_full_name", read_only=True,
    )

    class Meta:
        model = QuestionMedia
        fields = [
            "id", "question", "media_type", "file_key",
            "original_filename", "alt_text", "sort_order",
            "uploaded_by", "uploaded_by_name", "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class QuestionListSerializer(serializers.ModelSerializer):
    """Compact serializer for question lists."""
    categories_names = serializers.SerializerMethodField()
    latest_version_id = serializers.SerializerMethodField()
    points = serializers.SerializerMethodField()

    class Meta:
        model = Question
        fields = [
            "id", "title", "question_type", "difficulty",
            "language", "current_version_number", "status",
            "categories", "categories_names", "latest_version_id", "points",
            "times_used", "average_score_pct", "updated_at",
        ]

    def get_categories_names(self, obj) -> list[str]:
        return [c.full_path for c in obj.categories.all()]

    def _latest_version(self, obj):
        versions = list(obj.versions.all())
        if not versions:
            return None
        return max(versions, key=lambda v: v.version_number)

    def get_latest_version_id(self, obj):
        version = self._latest_version(obj)
        return version.id if version else None

    def get_points(self, obj):
        version = self._latest_version(obj)
        return str(version.points) if version else None


class QuestionSerializer(serializers.ModelSerializer):
    """Full question serializer with versions and media."""
    categories_ids = serializers.PrimaryKeyRelatedField(
        source="categories", queryset=QuestionCategory.objects.all(),
        many=True, write_only=True, required=False,
    )
    versions = QuestionVersionSerializer(many=True, read_only=True)
    media = QuestionMediaSerializer(many=True, read_only=True)
    # P0b authoring payload: consumed by QuestionViewSet.perform_create /
    # perform_update to freeze a QuestionVersion (+ bank entry + answer
    # key) in the same request. Write-only: reads use ``versions``.
    content = serializers.DictField(write_only=True, required=False, allow_null=True)
    points = serializers.DecimalField(
        max_digits=7, decimal_places=2, write_only=True, required=False,
    )
    partial_credit = serializers.BooleanField(write_only=True, required=False)
    correct_answer = serializers.DictField(write_only=True, required=False, allow_null=True)
    explanation = serializers.CharField(
        write_only=True, required=False, allow_blank=True,
    )
    change_summary = serializers.CharField(
        write_only=True, required=False, allow_blank=True, max_length=500,
    )
    publish_question = serializers.BooleanField(
        write_only=True, required=False, default=False,
    )
    owner_name = serializers.CharField(
        source="owner.get_full_name", read_only=True,
    )

    class Meta:
        model = Question
        fields = [
            "id", "title", "question_type", "difficulty",
            "categories", "categories_ids", "language",
            "current_version_number", "status",
            "versions", "media",
            "content", "points", "partial_credit", "correct_answer",
            "explanation", "change_summary", "publish_question",
            "owner", "owner_name",
            "times_used", "average_score_pct",
            "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "current_version_number", "owner", "owner_name",
            "times_used", "average_score_pct", "created_at", "updated_at",
        ]

    def validate(self, attrs):
        """P2 types validate their content/key pair at authoring time.

        A calculated formula with an unsafe expression, a hotspot with
        no correct region, or a jumbled blank with two correct options
        would otherwise freeze into a version that can never grade
        fairly. Pre-existing types and metadata-only edits (no content
        supplied) keep their current behaviour.
        """
        from assessment.services.question_types import (
            NEW_QUESTION_TYPES,
            validate_new_question_type,
        )

        question_type = attrs.get("question_type") or (
            self.instance.question_type if self.instance else None)
        if question_type in NEW_QUESTION_TYPES and "content" in attrs:
            errors = validate_new_question_type(
                question_type, attrs.get("content"),
                attrs.get("correct_answer"))
            if errors:
                raise serializers.ValidationError(errors)
        return attrs
