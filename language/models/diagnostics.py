"""
Diagnostic assessments and recommendation engine — TG-5.1.5.

DiagnosticTest: generates a skill profile from assessment results.
SkillProfile: per-student language skill map with CEFR per skill.
RecommendationRule: configurable rules mapping weak areas → practice items.
LearningPath: prerequisite-based sequenced learning path generator.
"""

from __future__ import annotations

from decimal import Decimal

from django.db import models
from django.utils import timezone

# ── Diagnostic Test ─────────────────────────────────────────────────────────


class DiagnosticTest(models.Model):
    """
    A diagnostic language test that generates a detailed skill profile.

    Differs from LanguageTest: diagnostic tests focus on identifying
    specific weak areas, not overall proficiency placement. Results feed
    into the recommendation engine.
    """

    language_test = models.OneToOneField(
        "language.LanguageTest",
        on_delete=models.CASCADE,
        related_name="diagnostic_config",
        help_text="The language test used for diagnosis.",
    )
    auto_generate_profile = models.BooleanField(
        default=True,
        help_text="Whether to auto-generate a skill profile on completion.",
    )
    min_questions_per_skill = models.PositiveSmallIntegerField(
        default=5,
        help_text="Minimum number of questions per skill for reliable diagnosis.",
    )

    # Thresholds for weak/strong classification
    weak_threshold_pct = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("50.00"),
    )
    strong_threshold_pct = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("75.00"),
    )

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Diagnostic: {self.language_test.title}"


# ── Skill Profile ───────────────────────────────────────────────────────────


class SkillProfile(models.Model):
    """
    A per-student language skill profile generated from diagnostic test results.

    Tracks CEFR level per skill, confidence level, and last assessment date.
    Updated on each diagnostic test completion.
    """

    student = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.CASCADE,
        related_name="skill_profiles",
    )
    language = models.CharField(max_length=5, default="en")

    # Per-skill CEFR levels and scores
    skills = models.JSONField(
        default=dict,
        help_text="Per-skill profile: {reading: {cefr, score_pct, confidence, last_tested}, ...}",
    )

    # Overall recommendation summary
    primary_weakness = models.CharField(max_length=20, blank=True)
    secondary_weakness = models.CharField(max_length=20, blank=True)
    recommended_focus = models.JSONField(
        default=list,
        help_text="List of recommended skill areas to focus on.",
    )

    generated_at = models.DateTimeField(default=timezone.now)
    source_test = models.ForeignKey(
        "language.LanguageTest",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="generated_profiles",
    )

    class Meta:
        unique_together = [("student", "language")]
        ordering = ["-generated_at"]

    def __str__(self):
        return f"Skill Profile: {self.student} ({self.language})"

    @classmethod
    def from_attempt(cls, attempt, diagnostic_test) -> SkillProfile:
        """Generate a skill profile from a completed diagnostic test attempt."""
        skills = {}
        for skill, data in (attempt.skill_scores or {}).items():
            scaled = Decimal(str(data.get("scaled", 0)))
            skill_section = attempt.language_test.sections.filter(skill=skill).first()
            max_score = skill_section.max_score if skill_section else Decimal("100")
            pct = float(scaled / max_score * 100) if max_score else 0

            # Determine CEFR from active mappings
            cefr = None
            for mapping in attempt.language_test.cefr_mappings.filter(
                is_active=True,
                skill_thresholds__has_key=skill,
            ).order_by("-min_score_pct"):
                threshold = Decimal(str(mapping.skill_thresholds.get(skill, 0)))
                if scaled >= threshold:
                    cefr = mapping.cefr_level
                    break

            skills[skill] = {
                "cefr": cefr,
                "score_pct": round(pct, 1),
                "confidence": "high" if pct > 60 else "medium" if pct > 40 else "low",
                "last_tested": timezone.now().isoformat(),
            }

        # Determine weaknesses
        weaknesses = sorted(
            [(s, d["score_pct"]) for s, d in skills.items()],
            key=lambda x: x[1],
        )
        primary = weaknesses[0][0] if weaknesses else ""
        secondary = weaknesses[1][0] if len(weaknesses) > 1 else ""

        # Generate recommended focus areas
        recommendations = [
            {
                "skill": weak[0],
                "reason": f"Score ({weak[1]:.0f}%) below strong threshold",
                "suggested_deck_type": "grammar"
                if weak[0] in ("grammar", "writing")
                else "vocabulary",
            }
            for weak in weaknesses[:3]
            if weak[1] < 75
        ]

        profile, _ = cls.objects.update_or_create(
            student=attempt.student,
            language=attempt.language_test.language,
            defaults={
                "skills": skills,
                "primary_weakness": primary,
                "secondary_weakness": secondary,
                "recommended_focus": recommendations,
                "generated_at": timezone.now(),
                "source_test": attempt.language_test,
            },
        )
        return profile


# ── Recommendation Rule ─────────────────────────────────────────────────────


class RecommendationRule(models.Model):
    """
    A configurable rule for the recommendation engine.

    Maps: "if {condition} → recommend {action} with {priority}"

    Conditions can check: skill, CEFR level, score range, test type.
    Actions specify: deck ID, item types, practice frequency.

    Rules are ordered by priority (highest first). The recommendation engine
    evaluates rules in order and collects actions for matched rules.
    """

    RULE_ACTION_CHOICES = [
        ("recommend_deck", "Recommend a Deck"),
        ("suggest_focus", "Suggest Focus Area"),
        ("unlock_items", "Unlock Practice Items"),
        ("adjust_interval", "Adjust SRS Interval Multiplier"),
    ]

    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)

    # Condition: JSON specifying what triggers this rule
    # e.g., {"skill": "grammar", "score_lt": 60, "cefr_max": "B1"}
    condition = models.JSONField(default=dict)

    # Action: what to do when condition matches
    action = models.CharField(max_length=30, choices=RULE_ACTION_CHOICES)
    action_params = models.JSONField(default=dict)

    priority = models.PositiveSmallIntegerField(default=50)
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-priority", "name"]

    def __str__(self):
        return f"Rule: {self.name} (priority={self.priority})"

    def matches(self, skill_profile: SkillProfile) -> bool:
        """Check if this rule applies to a given skill profile."""
        cond = self.condition
        for skill, thresholds in cond.get("per_skill", {}).items():
            skill_data = skill_profile.skills.get(skill, {})
            if not skill_data:
                return False
            score = skill_data.get("score_pct", 0)
            if "score_lt" in thresholds and score >= thresholds["score_lt"]:
                return False
            if "score_gt" in thresholds and score <= thresholds["score_gt"]:
                return False
            if "cefr_max" in thresholds:
                cefr_rank = {"A1": 1, "A2": 2, "B1": 3, "B2": 4, "C1": 5, "C2": 6}
                if cefr_rank.get(skill_data.get("cefr", "A1"), 1) > cefr_rank.get(
                    thresholds["cefr_max"], 6
                ):
                    return False
        return True


# ── Learning Path ───────────────────────────────────────────────────────────


class LearningPath(models.Model):
    """
    A prerequisite-based sequenced learning path.

    Generated from a student's skill profile and active recommendation rules.
    Each path step links to specific practice items with expected outcomes.
    """

    student = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.CASCADE,
        related_name="learning_paths",
    )
    language = models.CharField(max_length=5, default="en")
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    source_profile = models.ForeignKey(
        SkillProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="learning_paths",
    )

    status = models.CharField(
        max_length=20,
        choices=[("active", "Active"), ("completed", "Completed"), ("abandoned", "Abandoned")],
        default="active",
    )
    started_at = models.DateTimeField(default=timezone.now)
    completed_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.title} — {self.student}"


class PathStep(models.Model):
    """
    A single step in a learning path — links to one or more SRS decks/practice items.
    """

    path = models.ForeignKey(LearningPath, on_delete=models.CASCADE, related_name="steps")
    step_number = models.PositiveSmallIntegerField()
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)

    # Target skill this step addresses
    target_skill = models.CharField(max_length=20, blank=True)

    # Prerequisites within the same path
    prerequisites = models.ManyToManyField(
        "self", symmetrical=False, blank=True, related_name="unlocks"
    )

    # Decks assigned to this step
    decks = models.ManyToManyField("language.Deck", blank=True, related_name="path_steps")

    # Completion criteria
    completion_criteria = models.JSONField(
        default=dict,
        blank=True,
        help_text=('{"min_correct": 10, "min_quality": 4, "all_mastered": true}'),
    )

    status = models.CharField(
        max_length=20,
        choices=[
            ("locked", "Locked"),
            ("available", "Available"),
            ("in_progress", "In Progress"),
            ("completed", "Completed"),
        ],
        default="locked",
    )
    completed_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["path", "step_number"]

    def __str__(self):
        return f"Step {self.step_number}: {self.title}"

    @property
    def is_unlocked(self) -> bool:
        """A step is unlocked if all its prerequisites are completed."""
        if not self.prerequisites.exists():
            return True
        return not self.prerequisites.exclude(status="completed").exists()

    @classmethod
    def generate_path(cls, skill_profile: SkillProfile) -> LearningPath:
        """
        Generate a learning path from a skill profile using recommendation rules.

        Steps are ordered by priority (strongest weaknesses first), each step
        targets one weak skill area.
        """
        path = LearningPath.objects.create(
            student=skill_profile.student,
            language=skill_profile.language,
            title=f"Learning Path — {skill_profile.language.upper()} ({skill_profile.generated_at.date()})",
            source_profile=skill_profile,
        )

        # Find matching rules
        RecommendationRule.objects.filter(is_active=True).order_by("-priority")
        step_number = 0

        for rec in skill_profile.recommended_focus:
            step_number += 1
            skill = rec["skill"]
            step = PathStep.objects.create(
                path=path,
                step_number=step_number,
                title=f"Improve {skill.title()}",
                description=rec.get("reason", f"Focus on {skill} skills"),
                target_skill=skill,
                status="available" if step_number == 1 else "locked",
            )

            # Link recommended decks
            from language.models.srs import Deck

            matching_decks = Deck.objects.filter(
                deck_type__in=(
                    ["grammar"]
                    if skill in ("grammar", "writing")
                    else ["vocabulary"]
                    if skill == "vocabulary"
                    else ["pronunciation"]
                ),
                language=skill_profile.language,
                is_active=True,
            )
            step.decks.add(*matching_decks[:3])

        return path
