"""
Serializers for TG-3.4: Language Test Framework.
"""

from rest_framework import serializers

from language.models import (
    CEFRMapping,
    LanguageTest,
    LanguageTestAttempt,
    LanguageTestReport,
    LanguageTestSection,
    ScoreConversionTable,
    SpeakingAudioRecording,
)


class LanguageTestSectionSerializer(serializers.ModelSerializer):
    class Meta:
        model = LanguageTestSection
        fields = [
            "id",
            "language_test",
            "title",
            "skill",
            "description",
            "instructions_text",
            "instructions_audio_url",
            "instructions_video_url",
            "weight",
            "max_score",
            "order",
            "assessment_section",
            "media",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class CEFRMappingSerializer(serializers.ModelSerializer):
    created_by_name = serializers.CharField(
        source="created_by.get_full_name",
        read_only=True,
    )

    class Meta:
        model = CEFRMapping
        fields = [
            "id",
            "language_test",
            "cefr_level",
            "evidence_level",
            "min_score_pct",
            "max_score_pct",
            "skill_thresholds",
            "level_description",
            "version",
            "is_active",
            "created_by",
            "created_by_name",
            "created_at",
        ]
        read_only_fields = ["id", "version", "created_by", "created_at"]


class ScoreConversionTableSerializer(serializers.ModelSerializer):
    created_by_name = serializers.CharField(
        source="created_by.get_full_name",
        read_only=True,
    )
    approved_by_name = serializers.CharField(
        source="approved_by.get_full_name",
        read_only=True,
    )

    class Meta:
        model = ScoreConversionTable
        fields = [
            "id",
            "language_test",
            "conversion_table",
            "skill_overrides",
            "version",
            "is_active",
            "notes",
            "approved_by",
            "approved_by_name",
            "approved_at",
            "created_by",
            "created_by_name",
            "created_at",
        ]
        read_only_fields = ["id", "version", "created_by", "approved_by", "created_at"]


class LanguageTestListSerializer(serializers.ModelSerializer):
    section_count = serializers.SerializerMethodField()
    created_by_name = serializers.CharField(
        source="created_by.get_full_name",
        read_only=True,
    )

    class Meta:
        model = LanguageTest
        fields = [
            "id",
            "course_offering",
            "title",
            "test_type",
            "language",
            "target_level",
            "total_max_score",
            "passing_score_pct",
            "is_active",
            "section_count",
            "created_by",
            "created_by_name",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def get_section_count(self, obj) -> int:
        return obj.sections.count()


class LanguageTestSerializer(serializers.ModelSerializer):
    sections = LanguageTestSectionSerializer(many=True, read_only=True)
    cefr_mappings = CEFRMappingSerializer(many=True, read_only=True)
    score_conversions = ScoreConversionTableSerializer(many=True, read_only=True)
    created_by_name = serializers.CharField(
        source="created_by.get_full_name",
        read_only=True,
    )

    class Meta:
        model = LanguageTest
        fields = [
            "id",
            "course_offering",
            "title",
            "description",
            "test_type",
            "language",
            "target_level",
            "total_max_score",
            "passing_score_pct",
            "assessment",
            "is_active",
            "sections",
            "cefr_mappings",
            "score_conversions",
            "created_by",
            "created_by_name",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_by", "created_by_name", "created_at", "updated_at"]


# ── Attempts & Recordings ───────────────────────────────────────────────────


class SpeakingAudioRecordingSerializer(serializers.ModelSerializer):
    class Meta:
        model = SpeakingAudioRecording
        fields = [
            "id",
            "attempt",
            "section",
            "file_key",
            "original_filename",
            "mime_type",
            "file_size_bytes",
            "duration_seconds",
            "upload_id",
            "upload_progress_bytes",
            "user_agent",
            "browser",
            "browser_version",
            "os_name",
            "device_type",
            "status",
            "error_message",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "upload_id", "file_key", "status", "created_at", "updated_at"]


class LanguageTestAttemptListSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(
        source="student.get_full_name",
        read_only=True,
    )
    test_title = serializers.CharField(
        source="language_test.title",
        read_only=True,
    )

    class Meta:
        model = LanguageTestAttempt
        fields = [
            "id",
            "language_test",
            "test_title",
            "student",
            "student_name",
            "started_at",
            "completed_at",
            "total_scaled_score",
            "total_percentage",
            "cefr_level",
            "cefr_evidence_level",
            "status",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class LanguageTestAttemptSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(
        source="student.get_full_name",
        read_only=True,
    )
    audio_recordings = SpeakingAudioRecordingSerializer(many=True, read_only=True)
    report = serializers.SerializerMethodField()

    class Meta:
        model = LanguageTestAttempt
        fields = [
            "id",
            "language_test",
            "student",
            "student_name",
            "assessment_attempt",
            "started_at",
            "completed_at",
            "total_raw_score",
            "total_scaled_score",
            "total_percentage",
            "cefr_level",
            "cefr_evidence_level",
            "skill_scores",
            "status",
            "audio_recordings",
            "report",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def get_report(self, obj):
        if hasattr(obj, "report"):
            return LanguageTestReportSerializer(obj.report).data
        return None


# ── Reports ──────────────────────────────────────────────────────────────────


class LanguageTestReportSerializer(serializers.ModelSerializer):
    student_name = serializers.SerializerMethodField()
    test_title = serializers.CharField(
        source="language_test.title",
        read_only=True,
    )
    generated_by_name = serializers.CharField(
        source="generated_by.get_full_name",
        read_only=True,
    )

    class Meta:
        model = LanguageTestReport
        fields = [
            "id",
            "attempt",
            "language_test",
            "test_title",
            "student_name",
            "overall_cefr",
            "cefr_evidence",
            "cefr_description",
            "skill_results",
            "strengths",
            "weaknesses",
            "progress_since_last",
            "generated_at",
            "generated_by",
            "generated_by_name",
            "pdf_file_key",
            "pdf_generated_at",
            "created_at",
        ]
        read_only_fields = ["id", "generated_at", "pdf_file_key", "pdf_generated_at", "created_at"]

    def get_student_name(self, obj) -> str:
        return obj.attempt.student.get_full_name()
