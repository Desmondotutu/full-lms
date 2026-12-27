"""
Serializers for TG-3.2: Assessment Delivery API.
"""
from rest_framework import serializers

#: Keys that carry the answer to a question. Any snapshot content shipped
#: to a client is projected through this set — the key lives *inside* the
#: same JSON blob as the stem, so whitelisting is not available.
ANSWER_KEY_FIELDS = frozenset({
    "is_correct", "correct_answer", "answer_key",
    # AI-materialised questions: bloom/outcome/mark scheme (ai.materialise).
    "ai_metadata",
})


def redact_snapshot_data(node):
    """Recursively drop answer-key fields from snapshot content.

    Shared by the attempt-snapshot serializer and the peer-review payload:
    a peer reviewer is a student, and a student must never receive the
    key, however they reach the paper.
    """
    if isinstance(node, list):
        return [redact_snapshot_data(child) for child in node]
    if isinstance(node, dict):
        return {
            key: redact_snapshot_data(value)
            for key, value in node.items()
            if key not in ANSWER_KEY_FIELDS
        }
    return node
from assessment.models import (
    Assessment,
    AssessmentAccommodation,
    AssessmentAttempt,
    AssessmentSection,
    AssessmentSectionQuestion,
    AttemptAnswer,
    AttemptAutosave,
    AttemptSnapshot,
    SubmissionReceipt,
)

# ── Assessment ─────────────────────────────────────────────────────────────────

class AssessmentSectionQuestionSerializer(serializers.ModelSerializer):
    question_title = serializers.CharField(source="question_version.question.title", read_only=True)
    question_type = serializers.CharField(source="question_version.question.question_type", read_only=True)
    effective_points = serializers.DecimalField(max_digits=7, decimal_places=2, read_only=True)

    class Meta:
        model = AssessmentSectionQuestion
        fields = [
            "id", "section", "question_version", "order",
            "override_points", "effective_points",
            "question_title", "question_type",
        ]
        read_only_fields = ["id"]


class AssessmentSectionSerializer(serializers.ModelSerializer):
    assigned_questions = AssessmentSectionQuestionSerializer(many=True, read_only=True)
    question_count = serializers.SerializerMethodField()

    class Meta:
        model = AssessmentSection
        fields = [
            "id", "assessment", "title", "description", "instructions",
            "order", "time_limit_minutes", "randomize_questions",
            "pool_count", "page_breaks", "assigned_questions", "question_count",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def get_question_count(self, obj) -> int:
        return obj.assigned_questions.count()


class AssessmentListSerializer(serializers.ModelSerializer):
    section_count = serializers.SerializerMethodField()
    requires_access_code = serializers.SerializerMethodField()

    class Meta:
        model = Assessment
        fields = [
            "id", "course_offering", "title", "description", "instructions",
            "time_limit_minutes", "navigation_mode", "max_attempts",
            "cooldown_minutes", "total_points", "passing_score_pct", "status",
            "show_results_after", "show_correct_answers",
            "shuffle_questions", "shuffle_options", "requires_access_code",
            "anonymous_grading", "class_conversations_enabled",
            "grades_released_at",
            "peer_review_enabled", "peer_review_count",
            "assignment_type", "group_assignment", "group_set",
            "group_max_attempts",
            "section_count", "deadline", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "grades_released_at", "created_at", "updated_at"]

    def get_section_count(self, obj) -> int:
        return obj.sections.count()

    def get_requires_access_code(self, obj) -> bool:
        return bool((obj.access_code or "").strip())


class AssessmentSerializer(serializers.ModelSerializer):
    sections = AssessmentSectionSerializer(many=True, read_only=True)
    created_by_name = serializers.CharField(source="created_by.get_full_name", read_only=True)
    # Access code (row #29): write-only — never leaked to any client
    access_code = serializers.CharField(
        write_only=True, required=False, allow_blank=True, max_length=32,
    )
    requires_access_code = serializers.SerializerMethodField()
    # P0c: the requesting student's own accommodations + the time limit
    # they will actually get, so the pre-start screen need not show the
    # bare class limit to a student who has extra time. Read-only, own
    # rows only, and deliberately without `reason` (staff's note).
    my_accommodations = serializers.SerializerMethodField()
    effective_time_limit_minutes = serializers.SerializerMethodField()

    class Meta:
        model = Assessment
        fields = [
            "id", "course_offering", "title", "description", "instructions",
            "time_limit_minutes", "effective_time_limit_minutes",
            "my_accommodations",
            "navigation_mode", "allow_backtracking",
            "max_attempts", "cooldown_minutes", "deadline",
            "total_points", "passing_score_pct",
            "show_results_after", "show_correct_answers",
            "shuffle_questions", "shuffle_options",
            "access_code", "requires_access_code",
            "anonymous_grading", "class_conversations_enabled",
            "grades_released_at",
            "peer_review_enabled", "peer_review_count",
            "assignment_type", "group_assignment", "group_set",
            "group_max_attempts",
            "open_at", "close_at", "question_behaviour", "overdue_handling",
            "overdue_grace_minutes", "questions_per_page", "review_options",
            "decimal_places", "allow_redo", "attempt_on_last", "grading_method",
            "status", "sections",
            "created_by", "created_by_name",
            "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "total_points", "created_by", "created_by_name",
            "grades_released_at",
            "created_at", "updated_at",
        ]

    def get_requires_access_code(self, obj) -> bool:
        return bool((obj.access_code or "").strip())

    def _request_user(self):
        request = self.context.get("request")
        user = getattr(request, "user", None)
        return user if user is not None and user.is_authenticated else None

    def _my_accommodation_rows(self, obj):
        user = self._request_user()
        if user is None:
            return []
        return list(obj.accommodations.filter(student=user))

    def get_my_accommodations(self, obj) -> list:
        return [
            {"accommodation_type": row.accommodation_type, "value": row.value}
            for row in self._my_accommodation_rows(obj)
        ]

    def get_effective_time_limit_minutes(self, obj):
        """Class limit as attempt-start will apply it to this student.

        Mirrors AssessmentAttemptViewSet.start: per-student override
        limit first, then each accommodation, then the offering-wide
        extra minutes. None when the assessment is untimed.
        """
        user = self._request_user()
        minutes = obj.time_limit_minutes
        if user is not None:
            from assessment.services.quiz_delivery_service import (
                effective_settings,
            )
            minutes = effective_settings(obj, user)["time_limit_minutes"]
            for row in self._my_accommodation_rows(obj):
                minutes = row.effective_time_limit(minutes)
        if minutes is None:
            return None
        offering = obj.course_offering
        if offering is not None and offering.accommodation_extra_time_minutes:
            minutes += offering.accommodation_extra_time_minutes
        return minutes

    def validate(self, attrs):
        # P0c: class conversations and anonymous grading are mutually
        # exclusive (Blackboard rule), in both directions — enabling
        # either while the other is set is refused. The model clean()
        # states the same rule; Assessment.save() does not full_clean(),
        # so the API edge enforces it here, merging PATCH attrs over the
        # stored instance.
        enabled = attrs.get(
            "class_conversations_enabled",
            getattr(self.instance, "class_conversations_enabled", False),
        )
        anonymous = attrs.get(
            "anonymous_grading",
            getattr(self.instance, "anonymous_grading", "none"),
        )
        if enabled and anonymous != "none":
            raise serializers.ValidationError({
                "class_conversations_enabled": (
                    "Class conversations cannot be enabled while anonymous "
                    "grading is on; turn one of them off."
                ),
            })
        return attrs


# ── Accommodations ────────────────────────────────────────────────────────────

class AssessmentAccommodationSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.get_full_name", read_only=True)
    approved_by_name = serializers.CharField(source="approved_by.get_full_name", read_only=True)
    is_aviation = serializers.BooleanField(read_only=True)

    class Meta:
        model = AssessmentAccommodation
        fields = [
            "id", "assessment", "student", "student_name",
            "accommodation_type", "value", "reason",
            "credential_kind", "credential_id", "credential_reference",
            "is_aviation",
            "approved_by", "approved_by_name", "approved_at",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]

    def validate(self, attrs):
        """Rows #23–24 — a credential-citing accommodation is verified.

        The model's ``clean()`` states the rule; this enforces it at the
        API edge *and* fills ``credential_reference`` from the real
        record, so the stored justification is the credential's own
        identifier rather than whatever the caller typed.
        """
        accommodation_type = attrs.get(
            "accommodation_type",
            getattr(self.instance, "accommodation_type", None))
        from assessment.models import AssessmentAccommodation
        if accommodation_type not in AssessmentAccommodation.AVIATION_TYPES:
            return attrs

        kind = attrs.get("credential_kind",
                         getattr(self.instance, "credential_kind", ""))
        credential_id = attrs.get("credential_id",
                                  getattr(self.instance, "credential_id", None))
        if not kind or not credential_id:
            raise serializers.ValidationError(
                "A medical or currency accommodation must reference the "
                "credential that justifies it (credential_kind and "
                "credential_id).")

        reference = _aviation_credential_reference(kind, credential_id)
        if reference is None:
            raise serializers.ValidationError(
                f"No {kind} credential with id {credential_id} exists.")
        attrs["credential_reference"] = reference
        return attrs


def _aviation_credential_reference(kind: str, credential_id: int) -> str | None:
    """Look the credential up in its owning table; None when absent.

    Imported lazily so the assessment app keeps no import-time dependency
    on aviation.
    """
    from aviation.licensing_models import (
        MedicalCertificate,
        PilotLicense,
        TypeRating,
    )
    model = {
        "medical": MedicalCertificate,
        "licence": PilotLicense,
        "type_rating": TypeRating,
    }.get(kind)
    if model is None:
        return None
    record = model.objects.filter(pk=credential_id).first()
    if record is None:
        return None
    return (
        getattr(record, "certificate_number", None)
        or getattr(record, "licence_number", None)
        or str(record.pk)
    )


# ── Attempt ────────────────────────────────────────────────────────────────────

class AttemptAnswerSerializer(serializers.ModelSerializer):
    question_stem = serializers.SerializerMethodField()

    class Meta:
        model = AttemptAnswer
        fields = [
            "id", "attempt", "question_version",
            "section_order", "question_order",
            "answer_data", "status",
            "time_spent_seconds", "save_version",
            "last_saved_at", "question_stem",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "save_version", "last_saved_at", "created_at", "updated_at"]

    def get_question_stem(self, obj) -> str | None:
        if obj.question_version and obj.question_version.content:
            return obj.question_version.content.get("stem", "")
        return None


class AttemptSnapshotSerializer(serializers.ModelSerializer):
    """The attempt's paper, minus the answers.

    Sprint 27: ``assessment_data`` holds the frozen options — and authoring
    stores ``is_correct`` inside them. Serializing the blob verbatim handed
    every correct answer to the client the moment the attempt started.
    The redaction runs for **every** role: staff read keys through the
    question API, not through a student's snapshot.
    """

    assessment_data = serializers.SerializerMethodField()

    class Meta:
        model = AttemptSnapshot
        fields = [
            "id", "attempt", "assessment_data", "randomization_seed",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]

    @staticmethod
    def _redact(node):
        """Strip answer-key material from snapshot data, recursively.

        Delegates to the module-level helper so the peer-review payload
        (a different app path) redacts identically — two copies of an
        answer-key filter is how one of them ends up stale.
        """
        return redact_snapshot_data(node)

    def get_assessment_data(self, obj):
        return redact_snapshot_data(obj.assessment_data)


class SubmissionReceiptSerializer(serializers.ModelSerializer):
    # P0a: one receipt shape for both kinds — assessment attempts and
    # assignment submissions. Fields for the other kind are null.
    kind = serializers.SerializerMethodField()
    assignment_submission = serializers.PrimaryKeyRelatedField(read_only=True)
    assignment = serializers.SerializerMethodField()
    assignment_title = serializers.SerializerMethodField()
    assessment = serializers.SerializerMethodField()
    assessment_title = serializers.SerializerMethodField()
    student = serializers.SerializerMethodField()
    student_name = serializers.SerializerMethodField()

    class Meta:
        model = SubmissionReceipt
        fields = [
            "id", "attempt", "assignment_submission", "receipt_id",
            "submitted_at", "kind",
            "assignment", "assignment_title",
            "assessment", "assessment_title",
            "student", "student_name",
            "sections_completed", "total_questions",
            "questions_answered", "questions_flagged",
            "time_spent_total_seconds",
            "email_sent", "email_sent_at",
        ]
        read_only_fields = fields

    def get_kind(self, obj):
        return obj.kind

    def get_assignment(self, obj):
        if obj.assignment_submission_id:
            return obj.assignment_submission.assignment_id
        return None

    def get_assignment_title(self, obj):
        if obj.assignment_submission_id:
            return obj.assignment_submission.assignment.title
        return None

    def get_assessment(self, obj):
        if obj.attempt_id:
            return obj.attempt.assessment_id
        return None

    def get_assessment_title(self, obj):
        if obj.attempt_id:
            return obj.attempt.assessment.title
        return None

    def _masked_label(self, obj):
        """Anonymous label when this receipt must not unmask the
        student, else None. Covers both kinds: assessment attempts
        under anonymous grading (P1/E18) and assignment submissions
        under blind marking — the receipts table sits next to the
        grading view, so a real name here de-anonymizes by timing.
        The student themselves is never masked."""
        request = self.context.get("request")
        viewer = getattr(request, "user", None)
        if obj.attempt_id:
            from assessment.services.grading_modes import (
                anon_label,
                identity_masked,
            )

            if identity_masked(
                    obj.attempt.assessment, viewer, obj.attempt.student_id):
                return anon_label(obj.attempt_id)
            return None
        if obj.assignment_submission_id:
            from academic.services.assignment_service import (
                assignment_identity_masked,
            )

            submission = obj.assignment_submission
            if assignment_identity_masked(
                    submission.assignment, submission, viewer):
                # Same label the grading dialog shows for this
                # submission, so staff can correlate the two.
                return f"Anon #{submission.id}"
        return None

    def get_student(self, obj):
        if self._masked_label(obj) is not None:
            return None
        student = obj.student
        return student.id if student else None

    def get_student_name(self, obj):
        label = self._masked_label(obj)
        if label is not None:
            return label
        student = obj.student
        if student is None:
            return None
        return student.get_full_name() or student.email


class _AttemptIdentityMixin:
    """P1 (E18): blind/parallel grading masks student identity in
    attempt payloads until grades are released. The student reading
    their own attempt is never masked."""

    def _identity(self, obj):
        from assessment.services.grading_modes import student_identity

        request = self.context.get("request")
        viewer = getattr(request, "user", None)
        return student_identity(obj.assessment, viewer, obj)

    def get_student(self, obj):
        return self._identity(obj)["student"]

    def get_student_name(self, obj):
        return self._identity(obj)["student_name"]

    def get_anonymous(self, obj) -> bool:
        return self._identity(obj)["anonymous"]


class AssessmentAttemptListSerializer(
        _AttemptIdentityMixin, serializers.ModelSerializer):
    assessment_title = serializers.CharField(source="assessment.title", read_only=True)
    student = serializers.SerializerMethodField()
    student_name = serializers.SerializerMethodField()
    anonymous = serializers.SerializerMethodField()
    answers_count = serializers.SerializerMethodField()

    class Meta:
        model = AssessmentAttempt
        fields = [
            "id", "assessment", "assessment_title", "student", "student_name",
            "anonymous",
            "group",
            "attempt_number", "status",
            "started_at", "deadline_at", "last_activity_at",
            "total_score", "percentage", "passed",
            "answers_count", "submitted_at",
        ]
        read_only_fields = ["id"]

    def get_answers_count(self, obj) -> int:
        return obj.answers.count()


class AssessmentAttemptSerializer(
        _AttemptIdentityMixin, serializers.ModelSerializer):
    answers = AttemptAnswerSerializer(many=True, read_only=True)
    snapshot = AttemptSnapshotSerializer(read_only=True)
    receipt = SubmissionReceiptSerializer(read_only=True)
    remaining_seconds = serializers.IntegerField(read_only=True)
    is_timed_out = serializers.BooleanField(read_only=True)
    # student stays a writable PK (staff create attempts directly);
    # masking happens in to_representation below.
    student_name = serializers.SerializerMethodField()
    anonymous = serializers.SerializerMethodField()

    class Meta:
        model = AssessmentAttempt
        fields = [
            "id", "assessment", "student", "student_name", "anonymous",
            "group", "attempt_number",
            "started_at", "deadline_at", "last_activity_at",
            "accumulated_time_seconds", "grace_period_minutes",
            "current_section_order", "current_question_order",
            "status", "submitted_at", "idempotency_key",
            "total_score", "percentage", "passed", "is_preview",
            "remaining_seconds", "is_timed_out",
            "answers", "snapshot", "receipt",
            "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "started_at", "submitted_at", "idempotency_key",
            "total_score", "percentage", "passed",
            "remaining_seconds", "is_timed_out",
            "created_at", "updated_at",
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # P1 (E18): mask the student id itself under anonymous
        # grading; student_name/anonymous already carry the label.
        data["student"] = self._identity(instance)["student"]
        return data


class AttemptAutosaveSerializer(serializers.ModelSerializer):
    class Meta:
        model = AttemptAutosave
        fields = [
            "id", "attempt", "idempotency_key",
            "saved_state", "answers_saved",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]
