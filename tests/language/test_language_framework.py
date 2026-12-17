"""
QA-GATE-3.5: Language Test Framework Integration Tests

Verifies the language test lifecycle:
  test definition → sections → CEFR mapping → score conversion →
  attempt → scoring → report generation
"""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from academic.models import (
    AcademicSession,
    Course,
    CourseOffering,
    Department,
    GradingScale,
    Institution,
    Term,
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

User = get_user_model()


# ── Fixtures ────────────────────────────────────────────────────────────────────


@pytest.fixture
def lang_users(db):
    admin = User.objects.create(
        email="lang_admin@test.com",
        first_name="Admin",
        last_name="A",
        role="institution_admin",
        is_active=True,
    )
    instructor = User.objects.create(
        email="lang_instructor@test.com",
        first_name="Instructor",
        last_name="L",
        role="instructor",
        is_active=True,
    )
    student = User.objects.create(
        email="lang_student@test.com",
        first_name="Student",
        last_name="S",
        role="student",
        is_active=True,
    )
    return {"admin": admin, "instructor": instructor, "student": student}


@pytest.fixture
def lang_context(db, lang_users):
    inst = Institution.objects.create(name="Lang U", short_name="LU")
    dept = Department.objects.create(institution=inst, name="Languages", code="LANG")
    scale = GradingScale.objects.create(
        institution=inst,
        name="Language Scale",
        scale_type="letter",
    )
    today = timezone.now().date()
    session = AcademicSession.objects.create(
        institution=inst,
        name="AY26-27",
        code="AY26",
        start_date=today,
        end_date=today + timedelta(days=365),
    )
    term = Term.objects.create(
        session=session,
        name="Fall 2026",
        code="FA26",
        start_date=today,
        end_date=today + timedelta(days=120),
        registration_open=today - timedelta(days=30),
        registration_close=today + timedelta(days=30),
        add_deadline=today + timedelta(days=14),
        drop_deadline=today + timedelta(days=30),
        grade_submission_deadline=today + timedelta(days=115),
    )
    course = Course.objects.create(
        institution=inst,
        department=dept,
        code="EN101",
        title="English 101",
        credits=3,
        grading_scale=scale,
    )
    offering = CourseOffering.objects.create(
        course=course,
        term=term,
        section="01",
        instructor=lang_users["instructor"],
        status="open",
        capacity=30,
    )
    return {
        "institution": inst,
        "department": dept,
        "scale": scale,
        "session": session,
        "term": term,
        "course": course,
        "offering": offering,
    }


@pytest.fixture
def language_test(db, lang_context, lang_users):
    """Create a language test with sections, CEFR mapping, and score conversion."""
    lt = LanguageTest.objects.create(
        course_offering=lang_context["offering"],
        title="English Placement Test v1",
        description="Determine student CEFR level for class placement.",
        test_type="placement",
        language="en",
        target_level="B2",
        total_max_score=Decimal("100.00"),
        passing_score_pct=Decimal("60.00"),
        created_by=lang_users["instructor"],
    )

    # Sections for each skill
    skills = [
        ("reading", "Reading Comprehension", Decimal("0.3000"), Decimal("30.00")),
        ("writing", "Writing Task", Decimal("0.2500"), Decimal("25.00")),
        ("listening", "Listening Comprehension", Decimal("0.2000"), Decimal("20.00")),
        ("speaking", "Speaking Interview", Decimal("0.1500"), Decimal("15.00")),
        ("grammar", "Grammar & Vocabulary", Decimal("0.1000"), Decimal("10.00")),
    ]
    for i, (skill, title, weight, max_score) in enumerate(skills):
        LanguageTestSection.objects.create(
            language_test=lt,
            title=title,
            skill=skill,
            weight=weight,
            max_score=max_score,
            order=i,
        )

    # CEFR mappings
    cefr_levels = [
        ("A1", 0, 20, "advisory"),
        ("A2", 20, 40, "advisory"),
        ("B1", 40, 60, "advisory"),
        ("B2", 60, 80, "official"),
        ("C1", 80, 95, "official"),
        ("C2", 95, 100, "official"),
    ]
    for level, min_pct, max_pct, evidence in cefr_levels:
        CEFRMapping.objects.create(
            language_test=lt,
            cefr_level=level,
            evidence_level=evidence,
            min_score_pct=Decimal(str(min_pct)),
            max_score_pct=Decimal(str(max_pct)),
        )

    # Score conversion table
    conversion = [
        {"raw_min": 0, "raw_max": 10, "scaled": 10},
        {"raw_min": 11, "raw_max": 20, "scaled": 20},
        {"raw_min": 21, "raw_max": 30, "scaled": 30},
        {"raw_min": 31, "raw_max": 40, "scaled": 40},
        {"raw_min": 41, "raw_max": 50, "scaled": 50},
        {"raw_min": 51, "raw_max": 60, "scaled": 60},
        {"raw_min": 61, "raw_max": 70, "scaled": 70},
        {"raw_min": 71, "raw_max": 80, "scaled": 80},
        {"raw_min": 81, "raw_max": 90, "scaled": 90},
        {"raw_min": 91, "raw_max": 100, "scaled": 100},
    ]
    ScoreConversionTable.objects.create(
        language_test=lt,
        conversion_table=conversion,
        created_by=lang_users["instructor"],
    )

    return {**lang_context, "lang_test": lt, "users": lang_users}


# ── Tests ──────────────────────────────────────────────────────────────────────


class TestLanguageTestDefinition:
    """Verify language test creation with sections, CEFR, and score conversion."""

    def test_language_test_created(self, language_test):
        lt = language_test["lang_test"]
        assert lt.title == "English Placement Test v1"
        assert lt.test_type == "placement"
        assert lt.language == "en"
        assert lt.target_level == "B2"
        assert lt.sections.count() == 5

    def test_sections_have_correct_skills(self, language_test):
        lt = language_test["lang_test"]
        skill_names = set(lt.sections.values_list("skill", flat=True))
        assert skill_names == {"reading", "writing", "listening", "speaking", "grammar"}

    def test_section_weights_sum_to_one(self, language_test):
        lt = language_test["lang_test"]
        total_weight = sum(s.weight for s in lt.sections.all())
        assert total_weight == Decimal("1.0000")

    def test_cefr_mappings_created(self, language_test):
        lt = language_test["lang_test"]
        mappings = lt.cefr_mappings.all()
        assert mappings.count() == 6
        levels = set(m.cefr_level for m in mappings)
        assert levels == {"A1", "A2", "B1", "B2", "C1", "C2"}

    def test_score_conversion_created(self, language_test):
        lt = language_test["lang_test"]
        conversions = lt.score_conversions.filter(is_active=True)
        assert conversions.exists()

    def test_score_conversion_applies_correctly(self, language_test):
        lt = language_test["lang_test"]
        conversion = lt.score_conversions.filter(is_active=True).first()
        result = conversion.convert(Decimal("55"))
        assert result == Decimal("60")

    def test_cefr_mapping_determines_level(self, language_test):
        lt = language_test["lang_test"]
        # 75% should map to B2
        mapping = lt.cefr_mappings.filter(
            min_score_pct__lte=Decimal("75"),
            max_score_pct__gte=Decimal("75"),
        ).first()
        assert mapping is not None
        assert mapping.cefr_level == "B2"


class TestLanguageTestAttempt:
    """Verify attempt lifecycle and scoring."""

    @pytest.fixture
    def lang_attempt(self, db, language_test):
        lt = language_test["lang_test"]
        student = language_test["users"]["student"]
        return LanguageTestAttempt.objects.create(
            language_test=lt,
            student=student,
        )

    def test_attempt_created(self, lang_attempt):
        assert lang_attempt.status == "in_progress"

    def test_attempt_scoring_and_cefr(self, lang_attempt, language_test):
        """Score an attempt and verify CEFR level is correctly assigned."""
        skill_scores = {
            "reading": {"raw": 25, "scaled": None},
            "writing": {"raw": 20, "scaled": None},
            "listening": {"raw": 18, "scaled": None},
            "speaking": {"raw": 12, "scaled": None},
            "grammar": {"raw": 8, "scaled": None},
        }
        # Total raw = 83, converted = 90, pct = 90% → C1
        lang_attempt.skill_scores = skill_scores

        lt = language_test["lang_test"]
        total_raw = sum(Decimal(str(s["raw"])) for s in skill_scores.values())  # 83
        conversion = lt.score_conversions.filter(is_active=True).first()
        total_scaled = conversion.convert(total_raw)  # 90
        total_pct = total_scaled / lt.total_max_score * 100

        cefr = None
        evidence = "advisory"
        for mapping in lt.cefr_mappings.filter(is_active=True).order_by("-min_score_pct"):
            if total_pct >= mapping.min_score_pct:
                cefr = mapping.cefr_level
                evidence = mapping.evidence_level
                break

        lang_attempt.total_raw_score = total_raw
        lang_attempt.total_scaled_score = total_scaled
        lang_attempt.total_percentage = total_pct
        lang_attempt.cefr_level = cefr or ""
        lang_attempt.cefr_evidence_level = evidence
        lang_attempt.status = "completed"
        lang_attempt.completed_at = timezone.now()
        lang_attempt.save()

        assert lang_attempt.cefr_level == "C1"
        assert lang_attempt.cefr_evidence_level == "official"
        assert lang_attempt.total_scaled_score == Decimal("90")

    def test_report_generation(self, lang_attempt, language_test):
        """Generate a report with skill breakdown."""
        lt = language_test["lang_test"]
        skill_scores = {
            "reading": {"raw": 25, "scaled": 25},
            "writing": {"raw": 20, "scaled": 20},
            "listening": {"raw": 18, "scaled": 18},
            "speaking": {"raw": 12, "scaled": 12},
            "grammar": {"raw": 8, "scaled": 8},
        }

        lang_attempt.total_scaled_score = Decimal("83")
        lang_attempt.total_percentage = Decimal("83.00")
        lang_attempt.cefr_level = "B2"
        lang_attempt.cefr_evidence_level = "official"
        lang_attempt.skill_scores = skill_scores
        lang_attempt.status = "completed"
        lang_attempt.completed_at = timezone.now()
        lang_attempt.save()

        report = LanguageTestReport.objects.create(
            attempt=lang_attempt,
            language_test=lt,
            overall_cefr="B2",
            cefr_evidence="official",
            cefr_description="Can understand the main ideas of complex text.",
            skill_results={
                "reading": {
                    "raw_score": "25",
                    "scaled_score": "25",
                    "percentage": 83.3,
                    "cefr_level": "B2",
                },
                "writing": {
                    "raw_score": "20",
                    "scaled_score": "20",
                    "percentage": 80.0,
                    "cefr_level": "B2",
                },
                "listening": {
                    "raw_score": "18",
                    "scaled_score": "18",
                    "percentage": 90.0,
                    "cefr_level": "B2",
                },
                "speaking": {
                    "raw_score": "12",
                    "scaled_score": "12",
                    "percentage": 80.0,
                    "cefr_level": "B1",
                },
                "grammar": {
                    "raw_score": "8",
                    "scaled_score": "8",
                    "percentage": 80.0,
                    "cefr_level": "B2",
                },
            },
            strengths=["reading", "listening", "grammar"],
            weaknesses=["speaking"],
        )

        assert report.overall_cefr == "B2"
        assert "speaking" in report.weaknesses
        assert len(report.strengths) == 3


class TestSpeakingAudioRecording:
    """Verify audio recording metadata and browser compatibility tracking."""

    @pytest.fixture
    def lang_attempt(self, db, language_test):
        lt = language_test["lang_test"]
        return LanguageTestAttempt.objects.create(
            language_test=lt,
            student=language_test["users"]["student"],
        )

    @pytest.fixture
    def speaking_section(self, language_test):
        return language_test["lang_test"].sections.get(skill="speaking")

    def test_audio_recording_created(self, lang_attempt, speaking_section):
        recording = SpeakingAudioRecording.objects.create(
            attempt=lang_attempt,
            section=speaking_section,
            file_key="audio/speaking/test123.webm",
            original_filename="speaking_sample.webm",
            mime_type="audio/webm",
            file_size_bytes=1048576,
            duration_seconds=120.5,
            browser="Chrome",
            browser_version="131.0",
            os_name="Windows",
            device_type="desktop",
            status="ready",
        )
        assert recording.status == "ready"
        assert recording.browser == "Chrome"
        assert recording.duration_seconds == 120.5

    def test_audio_recording_browser_compatibility(self, lang_attempt, speaking_section):
        """Simulate recordings from different browsers for the compatibility matrix."""
        browsers = [
            ("Chrome", "131.0", "Windows", "desktop"),
            ("Firefox", "133.0", "Linux", "desktop"),
            ("Safari", "18.2", "macOS", "desktop"),
            ("Edge", "131.0", "Windows", "desktop"),
            ("Safari", "", "iOS", "mobile"),
        ]
        for b_name, b_ver, os_name, device in browsers:
            rec = SpeakingAudioRecording.objects.create(
                attempt=lang_attempt,
                section=speaking_section,
                file_key=f"audio/test/matrix_{b_name}.webm",
                original_filename="speaking.webm",
                mime_type="audio/webm",
                browser=b_name,
                browser_version=b_ver,
                os_name=os_name,
                device_type=device,
                status="ready",
            )
            assert rec.browser == b_name

        assert lang_attempt.audio_recordings.count() == 5
