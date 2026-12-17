"""
API views for TG-3.4: Language Test Framework.

CRUD for language tests, sections, CEFR mappings, score conversion tables,
attempts, audio recordings, and result reports.
"""

from decimal import Decimal

from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from core_platform.rbac import Permission, require_perm
from language.api.serializers import (
    CEFRMappingSerializer,
    LanguageTestAttemptListSerializer,
    LanguageTestAttemptSerializer,
    LanguageTestListSerializer,
    LanguageTestReportSerializer,
    LanguageTestSectionSerializer,
    LanguageTestSerializer,
    ScoreConversionTableSerializer,
    SpeakingAudioRecordingSerializer,
)
from language.models import (
    CEFRMapping,
    LanguageTest,
    LanguageTestAttempt,
    LanguageTestReport,
    LanguageTestSection,
    ScoreConversionTable,
    SpeakingAudioRecording,
)

# ── Language Test ──────────────────────────────────────────────────────────


class LanguageTestViewSet(viewsets.ModelViewSet):
    """Full CRUD for language test definitions."""

    queryset = LanguageTest.objects.prefetch_related(
        "sections",
        "cefr_mappings",
        "score_conversions",
    )
    serializer_class = LanguageTestSerializer

    def get_serializer_class(self):
        if self.action == "list":
            return LanguageTestListSerializer
        return LanguageTestSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        offering_id = self.request.query_params.get("course_offering_id")
        if offering_id:
            qs = qs.filter(course_offering_id=offering_id)
        lang = self.request.query_params.get("language")
        if lang:
            qs = qs.filter(language=lang)
        return qs

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)


# ── Language Test Sections ─────────────────────────────────────────────────


class LanguageTestSectionViewSet(viewsets.ModelViewSet):
    """CRUD for language test sections."""

    queryset = LanguageTestSection.objects.select_related("language_test")
    serializer_class = LanguageTestSectionSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        test_id = self.request.query_params.get("language_test_id")
        if test_id:
            qs = qs.filter(language_test_id=test_id)
        return qs


# ── CEFR Mappings ──────────────────────────────────────────────────────────


class CEFRMappingViewSet(viewsets.ModelViewSet):
    """CEFR level mappings for language tests."""

    queryset = CEFRMapping.objects.select_related("language_test", "created_by")
    serializer_class = CEFRMappingSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        test_id = self.request.query_params.get("language_test_id")
        if test_id:
            qs = qs.filter(language_test_id=test_id, is_active=True)
        return qs

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)

    @action(detail=True, methods=["post"])
    @require_perm(Permission.ASSESSMENT_CREATE)
    def new_version(self, request, pk=None):
        """Create a new versioned copy of this CEFR mapping."""
        original = self.get_object()
        original.is_active = False
        original.save(update_fields=["is_active"])

        serializer = CEFRMappingSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(
            language_test=original.language_test,
            version=original.version + 1,
            created_by=request.user,
        )
        return Response(serializer.data, status=status.HTTP_201_CREATED)


# ── Score Conversion Tables ────────────────────────────────────────────────


class ScoreConversionTableViewSet(viewsets.ModelViewSet):
    """Score conversion tables — versioned, no retroactive mutation."""

    queryset = ScoreConversionTable.objects.select_related("language_test")
    serializer_class = ScoreConversionTableSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        test_id = self.request.query_params.get("language_test_id")
        if test_id:
            qs = qs.filter(language_test_id=test_id, is_active=True)
        return qs

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)

    @action(detail=True, methods=["post"])
    @require_perm(Permission.ASSESSMENT_GRADE)
    def approve(self, request, pk=None):
        """Approve this conversion table for use."""
        table = self.get_object()
        table.approved_by = request.user
        table.approved_at = timezone.now()
        table.save(update_fields=["approved_by", "approved_at"])
        return Response(ScoreConversionTableSerializer(table).data)

    @action(detail=True, methods=["post"])
    @require_perm(Permission.ASSESSMENT_CREATE)
    def new_version(self, request, pk=None):
        """Create a new version of this conversion table."""
        original = self.get_object()
        original.is_active = False
        original.save(update_fields=["is_active"])

        serializer = ScoreConversionTableSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(
            language_test=original.language_test,
            version=original.version + 1,
            created_by=request.user,
        )
        return Response(serializer.data, status=status.HTTP_201_CREATED)


# ── Language Test Attempts ─────────────────────────────────────────────────


class LanguageTestAttemptViewSet(viewsets.ModelViewSet):
    """Language test attempts with per-skill scoring and CEFR calculation."""

    queryset = LanguageTestAttempt.objects.select_related(
        "language_test",
        "student",
        "assessment_attempt",
    ).prefetch_related("audio_recordings")
    serializer_class = LanguageTestAttemptSerializer

    def get_serializer_class(self):
        if self.action == "list":
            return LanguageTestAttemptListSerializer
        return LanguageTestAttemptSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        test_id = self.request.query_params.get("language_test_id")
        if test_id:
            qs = qs.filter(language_test_id=test_id)
        if self.request.user.role == "student":
            qs = qs.filter(student=self.request.user)
        return qs

    @action(detail=True, methods=["post"])
    @require_perm(Permission.ASSESSMENT_GRADE)
    def score(self, request, pk=None):
        """Calculate scaled scores and CEFR level for this attempt.

        Uses the active score conversion table and CEFR mappings to
        compute per-skill and overall results.
        """
        attempt = self.get_object()
        test = attempt.language_test

        # Gather raw scores
        skill_scores = request.data.get("skill_scores", {})
        total_raw = sum(Decimal(str(s.get("raw", 0))) for s in skill_scores.values())

        # Apply score conversion
        conversion = test.score_conversions.filter(is_active=True).first()
        if conversion:
            total_scaled = conversion.convert(total_raw)
            for skill, data in skill_scores.items():
                raw = Decimal(str(data.get("raw", 0)))
                data["scaled"] = str(conversion.convert(raw, skill=skill))
        else:
            total_scaled = total_raw

        total_pct = (
            (total_scaled / test.total_max_score * 100) if test.total_max_score else Decimal("0")
        )

        # Determine CEFR level
        cefr_mappings = test.cefr_mappings.filter(is_active=True)
        cefr_level = None
        cefr_evidence = "advisory"
        for mapping in cefr_mappings.order_by("-min_score_pct"):
            if total_pct >= mapping.min_score_pct:
                cefr_level = mapping.cefr_level
                cefr_evidence = mapping.evidence_level
                break

        # Update attempt
        attempt.total_raw_score = total_raw
        attempt.total_scaled_score = total_scaled
        attempt.total_percentage = total_pct
        attempt.cefr_level = cefr_level or ""
        attempt.cefr_evidence_level = cefr_evidence
        attempt.skill_scores = skill_scores
        attempt.status = "completed"
        attempt.completed_at = timezone.now()
        attempt.save()

        return Response(LanguageTestAttemptSerializer(attempt).data)

    @action(detail=True, methods=["post"])
    @require_perm(Permission.ASSESSMENT_GRADE)
    def generate_report(self, request, pk=None):
        """Generate a language test report with skill breakdown."""
        attempt = self.get_object()
        test = attempt.language_test

        # Build skill results
        skill_results = {}
        strengths = []
        weaknesses = []
        for skill, data in (attempt.skill_scores or {}).items():
            skill_section = test.sections.filter(skill=skill).first()
            section_max = float(skill_section.max_score) if skill_section else 100
            float(data.get("raw", 0))
            scaled = float(data.get("scaled", 0))
            pct = (scaled / section_max * 100) if section_max else 0

            skill_cefr = None
            for mapping in test.cefr_mappings.filter(
                is_active=True, skill_thresholds__has_key=skill
            ).order_by("-min_score_pct"):
                threshold = Decimal(str(mapping.skill_thresholds.get(skill, 0)))
                if Decimal(str(scaled)) >= threshold:
                    skill_cefr = mapping.cefr_level
                    break

            skill_results[skill] = {
                "raw_score": str(data.get("raw", 0)),
                "scaled_score": str(scaled),
                "percentage": round(pct, 1),
                "cefr_level": skill_cefr,
                "section_title": skill_section.title if skill_section else skill,
            }

            if pct >= 75:
                strengths.append(skill)
            elif pct < 50:
                weaknesses.append(skill)

        # Progress vs previous
        prev = (
            LanguageTestAttempt.objects.filter(
                language_test=test,
                student=attempt.student,
                status="completed",
            )
            .exclude(id=attempt.id)
            .order_by("-completed_at")
            .first()
        )

        progress = {}
        if prev and prev.total_percentage and attempt.total_percentage:
            progress["total_change_pct"] = round(
                float(attempt.total_percentage - prev.total_percentage),
                1,
            )

        cefr_desc = ""
        cefr_mapping = test.cefr_mappings.filter(
            cefr_level=attempt.cefr_level,
            is_active=True,
        ).first()
        if cefr_mapping:
            cefr_desc = cefr_mapping.level_description

        report = LanguageTestReport.objects.create(
            attempt=attempt,
            language_test=test,
            overall_cefr=attempt.cefr_level,
            cefr_evidence=attempt.cefr_evidence_level,
            cefr_description=cefr_desc,
            skill_results=skill_results,
            strengths=strengths,
            weaknesses=weaknesses,
            progress_since_last=progress,
            generated_by=request.user,
        )

        return Response(LanguageTestReportSerializer(report).data, status=status.HTTP_201_CREATED)


# ── Speaking Audio Recordings ──────────────────────────────────────────────


class SpeakingAudioRecordingViewSet(viewsets.ModelViewSet):
    """Audio recordings for speaking sections."""

    queryset = SpeakingAudioRecording.objects.select_related("attempt", "section")
    serializer_class = SpeakingAudioRecordingSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        attempt_id = self.request.query_params.get("attempt_id")
        if attempt_id:
            qs = qs.filter(attempt_id=attempt_id)
        return qs

    @action(detail=True, methods=["post"])
    def resume_upload(self, request, pk=None):
        """Check upload progress for resumable uploads."""
        recording = self.get_object()
        return Response(
            {
                "upload_id": recording.upload_id,
                "upload_progress_bytes": recording.upload_progress_bytes,
                "file_size_bytes": recording.file_size_bytes,
            }
        )


# ── Language Test Reports ──────────────────────────────────────────────────


class LanguageTestReportViewSet(viewsets.ReadOnlyModelViewSet):
    """Read-only access to generated reports."""

    queryset = LanguageTestReport.objects.select_related(
        "attempt",
        "language_test",
        "generated_by",
    )
    serializer_class = LanguageTestReportSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        attempt_id = self.request.query_params.get("attempt_id")
        if attempt_id:
            qs = qs.filter(attempt_id=attempt_id)
        test_id = self.request.query_params.get("language_test_id")
        if test_id:
            qs = qs.filter(language_test_id=test_id)
        return qs
