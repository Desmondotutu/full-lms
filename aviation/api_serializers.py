"""
DRF serializers for the aviation training module (Sprints 7-9).
"""

from rest_framework import serializers

from accounts.api.serializers import avatar_url_for
from aviation.models import (
    AircraftType,
    AircraftTypeCertificate,
    Competency,
    CompetencyAssessment,
    CompetencyFramework,
    CompetencyScale,
    CompetencyScaleLevel,
    FlightLogEntry,
    InstructorEndorsement,
    ObservableBehaviour,
    ProgressionRecord,
    StageWaiver,
    Syllabus,
    SyllabusVersion,
    TrainingCheck,
    TrainingStage,
)


class SyllabusSerializer(serializers.ModelSerializer):
    current_version = serializers.SerializerMethodField()
    version_count = serializers.SerializerMethodField()
    stage_count = serializers.SerializerMethodField()

    class Meta:
        model = Syllabus
        fields = [
            "id",
            "institution",
            "program",
            "code",
            "title",
            "description",
            "authority",
            "created_by",
            "created_at",
            "updated_at",
            "current_version",
            "version_count",
            "stage_count",
        ]
        read_only_fields = ["id", "created_by", "created_at", "updated_at"]

    def get_current_version(self, obj):
        v = obj.current_version
        return (
            {"id": v.id, "version_number": v.version_number, "effective_from": v.effective_from}
            if v
            else None
        )

    def get_version_count(self, obj):
        return obj.versions.count()

    def get_stage_count(self, obj):
        return obj.stages.count()


class SyllabusVersionSerializer(serializers.ModelSerializer):
    syllabus_code = serializers.CharField(source="syllabus.code", read_only=True)

    class Meta:
        model = SyllabusVersion
        fields = [
            "id",
            "syllabus",
            "syllabus_code",
            "version_number",
            "state",
            "effective_from",
            "effective_to",
            "content",
            "submitted_by",
            "submitted_at",
            "approved_by",
            "approved_at",
            "published_at",
            "superseded_at",
        ]
        read_only_fields = [
            "id",
            "submitted_by",
            "submitted_at",
            "approved_by",
            "approved_at",
            "published_at",
            "superseded_at",
        ]

    def validate(self, attrs):
        # Mirror SyllabusVersion.clean(): DRF never calls Model.clean(), and
        # this is the rule that keeps the audit question answerable.
        if self.instance and self.instance.state == "published":
            incoming = attrs.get("content", self.instance.content)
            if incoming != self.instance.content:
                raise serializers.ValidationError(
                    "A published syllabus version cannot be edited. Create a "
                    "new version and publish it instead."
                )
        return attrs


class TrainingStageSerializer(serializers.ModelSerializer):
    prerequisite_ids = serializers.PrimaryKeyRelatedField(
        many=True,
        source="prerequisites",
        required=False,
        queryset=TrainingStage.objects.all(),
    )
    course_ids = serializers.PrimaryKeyRelatedField(
        many=True,
        source="courses",
        required=False,
        queryset=__import__("academic.models", fromlist=["Course"]).Course.objects.all(),
    )

    class Meta:
        model = TrainingStage
        fields = [
            "id",
            "syllabus",
            "code",
            "title",
            "order",
            "description",
            "prerequisite_ids",
            "course_ids",
        ]
        read_only_fields = ["id"]

    def validate_prerequisite_ids(self, value):
        # A prerequisite from another syllabus would make progression
        # ambiguous about which document governs (see TrainingStage docstring).
        syllabus = None
        if self.instance is not None:
            syllabus = self.instance.syllabus
        else:
            syllabus = self.initial_data.get("syllabus")
        if syllabus is not None:
            foreign = [s for s in value if s.syllabus_id != int(getattr(syllabus, "id", syllabus))]
            if foreign:
                raise serializers.ValidationError(
                    "Prerequisites must belong to the same syllabus: "
                    + ", ".join(str(s) for s in foreign)
                )
        # A stage cannot be its own prerequisite (direct cycle).
        if self.instance is not None and self.instance in value:
            raise serializers.ValidationError("A stage cannot list itself as a prerequisite.")
        return value


class ProgressionRecordSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.get_full_name", read_only=True)
    avatar_url = serializers.SerializerMethodField()
    stage_label = serializers.CharField(source="stage.__str__", read_only=True)

    class Meta:
        model = ProgressionRecord
        fields = [
            "id",
            "student",
            "student_name",
            "avatar_url",
            "stage",
            "stage_label",
            "entered_via",
            "waiver",
            "entered_at",
            "completed_at",
            "entered_by",
        ]
        read_only_fields = ["id", "entered_via", "waiver", "entered_at", "entered_by"]

    def get_avatar_url(self, obj) -> str:
        return avatar_url_for(obj.student)

    def validate(self, attrs):
        # Direct writes to this endpoint are the *waiver path* only — the
        # enforced path must go through services.progression.enter_stage so
        # prerequisites are actually checked. A hand-crafted
        # entered_via='enforced' row here would be an unaudited bypass.
        if attrs.get("entered_via", "enforced") != "waived":
            raise serializers.ValidationError(
                "Direct stage entries must carry a waiver (the enforced path "
                "runs prerequisite checks server-side)."
            )
        waiver = attrs.get("waiver")
        student = attrs.get("student")
        stage = attrs.get("stage")
        if waiver is None:
            raise serializers.ValidationError(
                "A waived entry must reference the StageWaiver that authorized it."
            )
        if student and waiver.student_id != student.id:
            raise serializers.ValidationError("The waiver does not belong to this student.")
        if stage and waiver.stage_id != stage.id:
            raise serializers.ValidationError("The waiver is for a different stage.")
        return attrs


class StageWaiverSerializer(serializers.ModelSerializer):
    stage_label = serializers.CharField(source="stage.__str__", read_only=True)
    approved_by_name = serializers.CharField(source="approved_by.get_full_name", read_only=True)

    class Meta:
        model = StageWaiver
        fields = [
            "id",
            "student",
            "stage",
            "stage_label",
            "reason",
            "approved_by",
            "approved_by_name",
            "approved_at",
            "expires_at",
        ]
        read_only_fields = ["id", "approved_by", "approved_at"]

    def validate(self, attrs):
        from aviation.services.progression import APPROVER_ROLES

        approver = attrs.get("approved_by") or (
            self.instance.approved_by if self.instance else None
        )
        if approver is not None and approver.role not in APPROVER_ROLES:
            raise serializers.ValidationError(
                "Only training staff may approve a prerequisite waiver."
            )
        return attrs


class AircraftTypeSerializer(serializers.ModelSerializer):
    class Meta:
        model = AircraftType
        fields = [
            "id",
            "institution",
            "code",
            "manufacturer",
            "model",
            "simulator_only",
        ]
        read_only_fields = ["id"]


class AircraftTypeCertificateSerializer(serializers.ModelSerializer):
    pilot_name = serializers.CharField(source="pilot.get_full_name", read_only=True)
    type_code = serializers.CharField(source="aircraft_type.code", read_only=True)
    is_valid = serializers.SerializerMethodField()

    class Meta:
        model = AircraftTypeCertificate
        fields = [
            "id",
            "pilot",
            "pilot_name",
            "aircraft_type",
            "type_code",
            "issued_on",
            "expires_on",
            "revoked",
            "reference",
            "recorded_by",
            "created_at",
            "is_valid",
        ]
        read_only_fields = ["id", "recorded_by", "created_at"]

    def get_is_valid(self, obj) -> bool:
        return obj.is_valid_on()

    def validate(self, attrs):
        issued = attrs.get("issued_on") or (self.instance.issued_on if self.instance else None)
        expires = (
            attrs.get("expires_on")
            if "expires_on" in attrs
            else (self.instance.expires_on if self.instance else None)
        )
        if issued and expires and expires < issued:
            raise serializers.ValidationError("A certificate cannot expire before it is issued.")
        return attrs


# ---------------------------------------------------------------------------
# Sprint 8 — flight & simulator training records
# ---------------------------------------------------------------------------


class FlightLogEntrySerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.get_full_name", read_only=True)
    instructor_name = serializers.CharField(source="instructor.get_full_name", read_only=True)
    type_code = serializers.CharField(source="aircraft_type.code", read_only=True)
    hours = serializers.FloatField(read_only=True)
    signed_off = serializers.SerializerMethodField()

    class Meta:
        model = FlightLogEntry
        fields = [
            "id",
            "client_uuid",
            "student",
            "student_name",
            "instructor",
            "instructor_name",
            "aircraft_type",
            "type_code",
            "stage",
            "kind",
            "date",
            "duration_minutes",
            "hours",
            "role",
            "time_of_day",
            "conditions",
            "scenario",
            "remarks",
            "source",
            "created_by",
            "created_at",
            "updated_at",
            "signed_off",
        ]
        read_only_fields = [
            "id",
            "created_by",
            "created_at",
            "updated_at",
            "source",
        ]

    def get_signed_off(self, obj) -> bool:
        return obj.is_signed_off()

    def validate(self, attrs):
        # Mirror FlightLogEntry.clean(): DRF never calls Model.clean().
        date = attrs.get("date") or (self.instance.date if self.instance else None)
        duration = attrs.get(
            "duration_minutes", (self.instance.duration_minutes if self.instance else None)
        )
        kind = attrs.get("kind", self.instance.kind if self.instance else None)
        aircraft_type = attrs.get("aircraft_type") or (
            self.instance.aircraft_type if self.instance else None
        )
        from django.utils import timezone

        if date and date > timezone.localdate():
            raise serializers.ValidationError("A flight log entry cannot be dated in the future.")
        if duration == 0:
            raise serializers.ValidationError("Duration must be greater than zero minutes.")
        if kind == "flight" and aircraft_type is not None and aircraft_type.simulator_only:
            raise serializers.ValidationError(
                f"{aircraft_type.code} is a simulator-only type; it cannot "
                "appear on a flight entry."
            )
        # The lock: an instructor has attested to this entry's facts.
        if self.instance and self.instance.pk and self.instance.is_signed_off():
            changed = [
                f
                for f in FlightLogEntry.SIGNED_FIELDS
                if f in attrs and getattr(self.instance, f) != attrs.get(f)
            ]
            if changed:
                raise serializers.ValidationError(
                    "This entry is covered by an instructor endorsement and "
                    f"cannot be edited ({', '.join(changed)})."
                )
        return attrs


class TrainingCheckSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.get_full_name", read_only=True)
    examiner_name = serializers.CharField(source="examiner.get_full_name", read_only=True)

    class Meta:
        model = TrainingCheck
        fields = [
            "id",
            "student",
            "student_name",
            "check_type",
            "stage",
            "aircraft_type",
            "performed_on",
            "examiner",
            "examiner_name",
            "result",
            "remarks",
            "created_by",
            "created_at",
        ]
        read_only_fields = ["id", "created_by", "created_at"]

    def validate(self, attrs):
        from django.utils import timezone

        result = attrs.get("result", self.instance.result if self.instance else None)
        remarks = attrs.get("remarks", self.instance.remarks if self.instance else "")
        performed_on = attrs.get("performed_on") or (
            self.instance.performed_on if self.instance else None
        )
        if performed_on and performed_on > timezone.localdate():
            raise serializers.ValidationError("A check cannot be performed in the future.")
        if result in ("fail", "conditional") and not (remarks or "").strip():
            raise serializers.ValidationError(
                "A failed or conditional check must record remarks — an "
                "authority reading the record needs to know what to remediate."
            )
        return attrs


class InstructorEndorsementSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.get_full_name", read_only=True)
    instructor_name = serializers.CharField(source="instructor.get_full_name", read_only=True)
    signature_valid = serializers.SerializerMethodField()

    class Meta:
        model = InstructorEndorsement
        fields = [
            "id",
            "student",
            "student_name",
            "instructor",
            "instructor_name",
            "endorsement_type",
            "statement",
            "flight_log",
            "training_check",
            "signed_at",
            "signature",
            "signature_method",
            "signature_valid",
        ]
        read_only_fields = [
            "id",
            "instructor",
            "signed_at",
            "signature",
            "signature_method",
        ]

    def get_signature_valid(self, obj) -> bool:
        return obj.verify()

    def validate(self, attrs):
        if self.instance and self.instance.pk:
            # Immutable once signed — and every row is signed on save.
            raise serializers.ValidationError(
                "A signed endorsement is immutable — create a new endorsement instead."
            )
        student = attrs.get("student")
        # The signer is the *caller* (perform_create forces instructor=user),
        # so the self-endorsement check runs against request.user even though
        # the ``instructor`` column is read-only at the API surface.
        request = self.context.get("request")
        signer = request.user if request is not None else None
        if student and signer and getattr(student, "id", None) == getattr(signer, "id", None):
            raise serializers.ValidationError(
                "An instructor cannot endorse themselves — the signature "
                "must come from someone other than its subject."
            )
        if attrs.get("flight_log") and attrs.get("training_check"):
            raise serializers.ValidationError(
                "An endorsement attests to a log entry or a check, not both."
            )
        return attrs


# ---------------------------------------------------------------------------
# Sprint 9 — CBTA
# ---------------------------------------------------------------------------


class ObservableBehaviourSerializer(serializers.ModelSerializer):
    competency_code = serializers.CharField(source="competency.code", read_only=True)

    class Meta:
        model = ObservableBehaviour
        fields = [
            "id",
            "competency",
            "competency_code",
            "code",
            "description",
            "order",
        ]
        read_only_fields = ["id"]


class CompetencySerializer(serializers.ModelSerializer):
    observable_behaviours = ObservableBehaviourSerializer(many=True, read_only=True)

    class Meta:
        model = Competency
        fields = [
            "id",
            "framework",
            "code",
            "title",
            "description",
            "order",
            "cluster",
            "observable_behaviours",
        ]
        read_only_fields = ["id"]


class CompetencyScaleLevelSerializer(serializers.ModelSerializer):
    class Meta:
        model = CompetencyScaleLevel
        fields = ["id", "scale", "value", "label", "description"]
        read_only_fields = ["id"]


class CompetencyScaleSerializer(serializers.ModelSerializer):
    levels = CompetencyScaleLevelSerializer(many=True, read_only=True)

    class Meta:
        model = CompetencyScale
        fields = ["id", "institution", "code", "title", "is_default", "levels"]
        read_only_fields = ["id"]


class CompetencyFrameworkSerializer(serializers.ModelSerializer):
    competencies = CompetencySerializer(many=True, read_only=True)
    stage_gate_title = serializers.CharField(source="stage_gate.title", read_only=True)

    class Meta:
        model = CompetencyFramework
        fields = [
            "id",
            "institution",
            "code",
            "title",
            "authority",
            "version",
            "is_active",
            "stage_gate",
            "stage_gate_title",
            "description",
            "based_on",
            "created_by",
            "created_at",
            "competencies",
        ]
        read_only_fields = ["id", "created_by", "created_at", "based_on"]

    def validate(self, attrs):
        # Mirror CompetencyFramework.clean(): only one active version per
        # (institution, code).
        is_active = attrs.get("is_active", (self.instance.is_active if self.instance else False))
        if is_active and self.instance is None:
            institution = attrs.get("institution")
            code = attrs.get("code")
            if (
                institution
                and code
                and CompetencyFramework.objects.filter(
                    institution=institution, code=code, is_active=True
                ).exists()
            ):
                raise serializers.ValidationError(
                    "Only one active version of a framework is allowed per "
                    "institution — supersede it with a new version instead."
                )
        return attrs


class CompetencyAssessmentSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.get_full_name", read_only=True)
    instructor_name = serializers.CharField(source="instructor.get_full_name", read_only=True)
    ob_code = serializers.CharField(source="observable_behaviour.code", read_only=True)
    level_value = serializers.IntegerField(source="level.value", read_only=True)

    class Meta:
        model = CompetencyAssessment
        fields = [
            "id",
            "student",
            "student_name",
            "instructor",
            "instructor_name",
            "observable_behaviour",
            "ob_code",
            "level",
            "level_value",
            "flight_log",
            "training_check",
            "comment",
            "assessed_at",
        ]
        read_only_fields = ["id", "instructor", "assessed_at"]

    def validate(self, attrs):
        # Mirror CompetencyAssessment.clean(): anchored to exactly one event,
        # level on the institution's default scale.
        flight_log = attrs.get("flight_log") or (
            self.instance.flight_log if self.instance else None
        )
        training_check = attrs.get("training_check") or (
            self.instance.training_check if self.instance else None
        )
        if flight_log and training_check:
            raise serializers.ValidationError(
                "An assessment grades a log entry or a check, not both."
            )
        if not flight_log and not training_check:
            raise serializers.ValidationError(
                "An assessment must be anchored to a flight log entry or a training check."
            )
        ob = attrs.get("observable_behaviour") or (
            self.instance.observable_behaviour if self.instance else None
        )
        level = attrs.get("level") or (self.instance.level if self.instance else None)
        if ob and level:
            allowed = (
                CompetencyScale.objects.filter(
                    institution=ob.competency.framework.institution,
                    is_default=True,
                )
                .values_list("id", flat=True)
                .first()
            )
            if allowed and level.scale_id != allowed:
                raise serializers.ValidationError(
                    "The grading level must belong to the institution's default grading scale."
                )
        return attrs
