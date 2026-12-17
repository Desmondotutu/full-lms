"""
Analytics engine — TG-5.3.

Language performance dashboards, trend reports, instructor analytics,
and cross-skill comparison data. All aggregation is server-side with
configurable caching to avoid expensive real-time queries.
"""

from __future__ import annotations

from django.db import models
from django.db.models import Avg, Max
from django.utils import timezone

# ── Performance Snapshot (cached aggregate) ─────────────────────────────────


class PerformanceSnapshot(models.Model):
    """
    Pre-computed performance snapshot for dashboards.

    Regenerated daily via Celery beat task. One snapshot per student
    per language test per date. Avoids real-time aggregation on dashboard load.

    QA-GATE-5.3: Data must match gradebook source-of-truth within rounding tolerance.
    """

    student = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.CASCADE,
        related_name="perf_snapshots",
    )
    language_test = models.ForeignKey(
        "language.LanguageTest",
        on_delete=models.CASCADE,
        related_name="perf_snapshots",
    )
    snapshot_date = models.DateField(default=timezone.now)

    # Overall
    overall_cefr = models.CharField(max_length=3, blank=True)
    overall_score_pct = models.DecimalField(max_digits=5, decimal_places=2, null=True)

    # Per-skill scores
    skill_scores = models.JSONField(default=dict, blank=True)

    # Progress
    cefr_change = models.CharField(
        max_length=10, blank=True, help_text="e.g., 'A2→B1' or 'no change'"
    )
    score_change_pct = models.DecimalField(max_digits=6, decimal_places=2, null=True)

    # Attempt metadata
    attempt_count = models.PositiveIntegerField(default=0)
    average_score = models.DecimalField(max_digits=5, decimal_places=2, null=True)
    best_score = models.DecimalField(max_digits=5, decimal_places=2, null=True)
    total_time_minutes = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("student", "language_test", "snapshot_date")]
        ordering = ["-snapshot_date"]

    def __str__(self):
        return f"{self.student} / {self.language_test.title} @ {self.snapshot_date}"

    @classmethod
    def compute_for_student(cls, student, language_test):
        """Compute today's snapshot from live data."""
        from language.models import LanguageTestAttempt

        today = timezone.now().date()
        attempts = LanguageTestAttempt.objects.filter(
            student=student,
            language_test=language_test,
            status="completed",
        ).order_by("completed_at")

        if not attempts.exists():
            return None

        latest = attempts.last()
        first = attempts.first()

        # CEFR change
        cefr_change = "no change"
        if first.cefr_level and latest.cefr_level and first.cefr_level != latest.cefr_level:
            cefr_change = f"{first.cefr_level}→{latest.cefr_level}"

        # Score change
        score_change = None
        if first.total_percentage is not None and latest.total_percentage is not None:
            score_change = latest.total_percentage - first.total_percentage

        # Time stats
        total_time = int(
            sum(
                (a.completed_at - a.started_at).total_seconds() / 60
                for a in attempts
                if a.completed_at and a.started_at
            )
        )

        agg = attempts.aggregate(
            avg=Avg("total_percentage"),
            best=Max("total_percentage"),
        )

        obj, _ = cls.objects.update_or_create(
            student=student,
            language_test=language_test,
            snapshot_date=today,
            defaults={
                "overall_cefr": latest.cefr_level,
                "overall_score_pct": latest.total_percentage,
                "skill_scores": latest.skill_scores,
                "cefr_change": cefr_change,
                "score_change_pct": score_change,
                "attempt_count": attempts.count(),
                "average_score": agg["avg"],
                "best_score": agg["best"],
                "total_time_minutes": total_time,
            },
        )
        return obj


# ── Cohort Performance ──────────────────────────────────────────────────────


class CohortPerformance(models.Model):
    """
    Aggregated performance metrics for a cohort (course offering + term).

    One row per cohort per snapshot date. Used for cohort-over-cohort
    comparison and trend reports.
    """

    course_offering = models.ForeignKey(
        "academic.CourseOffering",
        on_delete=models.CASCADE,
        related_name="cohort_perf",
    )
    language_test = models.ForeignKey(
        "language.LanguageTest",
        on_delete=models.CASCADE,
        related_name="cohort_perf",
        null=True,
        blank=True,
    )
    snapshot_date = models.DateField(default=timezone.now)

    student_count = models.PositiveIntegerField(default=0)
    completed_count = models.PositiveIntegerField(default=0)

    # Score distribution
    average_score_pct = models.DecimalField(max_digits=5, decimal_places=2, null=True)
    median_score_pct = models.DecimalField(max_digits=5, decimal_places=2, null=True)
    std_dev_score = models.DecimalField(max_digits=5, decimal_places=2, null=True)
    min_score_pct = models.DecimalField(max_digits=5, decimal_places=2, null=True)
    max_score_pct = models.DecimalField(max_digits=5, decimal_places=2, null=True)

    # CEFR distribution (JSON: {A1: 5, A2: 12, B1: 8, ...})
    cefr_distribution = models.JSONField(default=dict)

    # Per-skill averages
    skill_averages = models.JSONField(default=dict)

    # Pass rate
    pass_rate_pct = models.DecimalField(max_digits=5, decimal_places=2, null=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("course_offering", "language_test", "snapshot_date")]
        ordering = ["-snapshot_date"]

    def __str__(self):
        return f"Cohort {self.course_offering} @ {self.snapshot_date}"


# ── Instructor Analytics ─────────────────────────────────────────────────────


class InstructorAnalytics(models.Model):
    """
    Instructor-specific analytics: class performance, struggling students,
    item analysis, grading workload.
    """

    instructor = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.CASCADE,
        related_name="instructor_analytics",
    )
    course_offering = models.ForeignKey(
        "academic.CourseOffering",
        on_delete=models.CASCADE,
        related_name="instructor_analytics",
    )
    snapshot_date = models.DateField(default=timezone.now)

    # Class overview
    active_students = models.PositiveIntegerField(default=0)
    average_attendance_pct = models.DecimalField(max_digits=5, decimal_places=2, null=True)

    # Assessment stats
    assessments_created = models.PositiveIntegerField(default=0)
    average_completion_rate_pct = models.DecimalField(max_digits=5, decimal_places=2, null=True)
    average_turnaround_hours = models.DecimalField(
        max_digits=6,
        decimal_places=1,
        null=True,
        help_text="Average time from submission to grading.",
    )

    # Struggling students (list of student IDs below threshold)
    struggling_students = models.JSONField(default=list)
    at_risk_count = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("instructor", "course_offering", "snapshot_date")]
        ordering = ["-snapshot_date"]

    def __str__(self):
        return f"Instructor {self.instructor} / {self.course_offering} @ {self.snapshot_date}"


# ── Item Analysis ──────────────────────────────────────────────────────────


class ItemAnalysis(models.Model):
    """
    Assessment item-level analysis: difficulty, discrimination index,
    point-biserial correlation, distractor analysis.

    TG-5.3.3: Item analysis for objective questions.
    """

    question_version = models.ForeignKey(
        "assessment.QuestionVersion",
        on_delete=models.CASCADE,
        related_name="item_analyses",
    )
    assessment = models.ForeignKey(
        "assessment.Assessment",
        on_delete=models.CASCADE,
        related_name="item_analyses",
    )
    snapshot_date = models.DateField(default=timezone.now)

    # Sample
    total_attempts = models.PositiveIntegerField(default=0)
    attempts_answered = models.PositiveIntegerField(default=0)

    # Difficulty (0-1: proportion correct)
    difficulty_index = models.FloatField(null=True)

    # Discrimination: high scorers correct rate - low scorers correct rate
    discrimination_index = models.FloatField(null=True)

    # Distractor analysis (JSON: {option_id: {count, pct}})
    distractor_distribution = models.JSONField(default=dict)

    # Point-biserial correlation (approximate)
    point_biserial = models.FloatField(null=True)

    # Average time to answer (seconds)
    average_time_seconds = models.FloatField(null=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("question_version", "assessment", "snapshot_date")]
        ordering = ["-snapshot_date"]

    def __str__(self):
        return f"Item Analysis: QV#{self.question_version_id} in {self.assessment.title}"


# ── Analytics Query Helpers ─────────────────────────────────────────────────


class AnalyticsQuerySet:
    """Mix of static methods for building dashboard data without full ORM snapshots."""

    @staticmethod
    def skill_radar_data(student, language_test) -> dict:
        """Build radar chart data: per-skill scores for a student."""
        from language.models import LanguageTestAttempt

        attempt = (
            LanguageTestAttempt.objects.filter(
                student=student,
                language_test=language_test,
                status="completed",
            )
            .order_by("-completed_at")
            .first()
        )

        if not attempt or not attempt.skill_scores:
            return {"labels": [], "datasets": []}

        skills = []
        values = []
        for skill, data in sorted(attempt.skill_scores.items()):
            skills.append(skill.title())
            section = language_test.sections.filter(skill=skill).first()
            max_s = float(section.max_score) if section else 100
            scaled = float(data.get("scaled", 0))
            values.append(round((scaled / max_s * 100) if max_s else 0, 1))

        return {
            "labels": skills,
            "datasets": [{"label": "Score %", "data": values}],
        }

    @staticmethod
    def cefr_progression(student, language_test) -> list[dict]:
        """Build CEFR progression timeline for a student."""
        from language.models import LanguageTestAttempt

        attempts = LanguageTestAttempt.objects.filter(
            student=student,
            language_test=language_test,
            status="completed",
        ).order_by("completed_at")

        cefr_rank = {"A1": 1, "A2": 2, "B1": 3, "B2": 4, "C1": 5, "C2": 6}

        timeline = []
        for a in attempts:
            timeline.append(
                {
                    "date": a.completed_at.isoformat() if a.completed_at else None,
                    "score_pct": float(a.total_percentage) if a.total_percentage else 0,
                    "cefr": a.cefr_level,
                    "cefr_numeric": cefr_rank.get(a.cefr_level, 0),
                }
            )
        return timeline

    @staticmethod
    def cohort_comparison(cohort_a_offering_id, cohort_b_offering_id, language_test_id):
        """Compare two cohorts on the same language test."""
        snapshots_a = (
            CohortPerformance.objects.filter(
                course_offering_id=cohort_a_offering_id,
                language_test_id=language_test_id,
            )
            .order_by("-snapshot_date")
            .first()
        )

        snapshots_b = (
            CohortPerformance.objects.filter(
                course_offering_id=cohort_b_offering_id,
                language_test_id=language_test_id,
            )
            .order_by("-snapshot_date")
            .first()
        )

        return {
            "cohort_a": {
                "avg_score": float(snapshots_a.average_score_pct) if snapshots_a else None,
                "pass_rate": float(snapshots_a.pass_rate_pct) if snapshots_a else None,
                "cefr_distribution": snapshots_a.cefr_distribution if snapshots_a else {},
            },
            "cohort_b": {
                "avg_score": float(snapshots_b.average_score_pct) if snapshots_b else None,
                "pass_rate": float(snapshots_b.pass_rate_pct) if snapshots_b else None,
                "cefr_distribution": snapshots_b.cefr_distribution if snapshots_b else {},
            },
        }

    @staticmethod
    def struggling_students_detection(course_offering, threshold_pct=60) -> list[dict]:
        """Identify students below the score threshold — early warning indicators."""
        from language.models import LanguageTestAttempt

        attempts = (
            LanguageTestAttempt.objects.filter(
                language_test__course_offering=course_offering,
                status="completed",
                total_percentage__lt=threshold_pct,
            )
            .select_related("student", "language_test")
            .order_by("total_percentage")
        )

        return [
            {
                "student_id": a.student_id,
                "student_name": a.student.get_full_name() if a.student_id else "Unknown",
                "test": a.language_test.title,
                "score_pct": float(a.total_percentage) if a.total_percentage else 0,
                "cefr": a.cefr_level,
                "last_active": a.completed_at.isoformat() if a.completed_at else None,
            }
            for a in attempts[:50]
        ]
