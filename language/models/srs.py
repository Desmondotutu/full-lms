"""
SRS practice engine — TG-5.1.4.

SM-2 algorithm implementation with configurable parameters, flashcard decks,
grammar drill generation, pronunciation practice items, and mastery tracking.

Design decisions:
- SM-2 chosen over SM-18/FSRS because it's simple, well-understood, and
  has zero external dependencies. FSRS can be added later under a feature flag.
- All scheduling is server-authoritative (not client) so that rescheduling
  can happen centrally and the algorithm parameters are auditable.
- Mastery curves are computed from ReviewLog data, not estimated.
"""

from __future__ import annotations

from datetime import timedelta

from django.db import models
from django.db.models import Avg
from django.utils import timezone

# ── SM-2 Algorithm (pure function for testability) ──────────────────────────


def sm2_next_interval(
    quality: int,
    repetitions: int,
    ease_factor: float,
    interval: int,
) -> tuple[int, float, int]:
    """
    SM-2 algorithm core.

    Args:
        quality: 0-5 rating (0=complete blackout, 5=perfect recall)
        repetitions: consecutive correct responses
        ease_factor: current ease factor (≥ 1.3)
        interval: current interval in days

    Returns:
        (new_interval, new_ease_factor, new_repetitions)
    """
    if quality < 0 or quality > 5:
        raise ValueError("Quality must be 0–5")

    if quality >= 3:  # Correct recall
        if repetitions == 0:
            new_interval = 1
        elif repetitions == 1:
            new_interval = 6
        else:
            new_interval = round(interval * ease_factor)

        new_repetitions = repetitions + 1
    else:  # Incorrect — reset
        new_interval = 1
        new_repetitions = 0

    # Update ease factor
    new_ease = ease_factor + (0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02))
    new_ease = max(1.3, new_ease)  # floor at 1.3

    return new_interval, new_ease, new_repetitions


def simulate_srs(
    item_count: int = 100,
    days: int = 30,
    quality_sequence: list[int] | None = None,
) -> dict:
    """
    Simulate the SM-2 algorithm over N days for validation.

    Used in tests (QA-GATE-5.1) to prove the algorithm produces valid
    schedules before deployment.

    Returns:
        {
          "total_reviews": int,
          "average_interval_at_end": float,
          "average_ease_at_end": float,
          "mastery_curve": [{day, items_mastered}],
        }
    """
    if quality_sequence is None:
        quality_sequence = [
            4,
            5,
            5,
            3,
            5,
            4,
            5,
            5,
            4,
            3,
            5,
            4,
            5,
            5,
            4,
            5,
            4,
            5,
            5,
            4,
            5,
            5,
            3,
            4,
            5,
            5,
            4,
            5,
            4,
            5,
        ]

    items = [
        {"interval": 0, "ease": 2.5, "repetitions": 0, "due_day": 0} for _ in range(item_count)
    ]
    curve: list[dict] = []
    total_reviews = 0

    for day in range(days):
        due_today = [i for i, item in enumerate(items) if item["due_day"] <= day]
        reviewed_today = 0

        for idx in due_today:
            q = quality_sequence[total_reviews % len(quality_sequence)]
            interval, ease, reps = sm2_next_interval(
                q,
                items[idx]["repetitions"],
                items[idx]["ease"],
                items[idx]["interval"],
            )
            items[idx]["interval"] = interval
            items[idx]["ease"] = ease
            items[idx]["repetitions"] = reps
            items[idx]["due_day"] = day + interval
            total_reviews += 1
            reviewed_today += 1

        mastered = sum(1 for i in items if i["repetitions"] >= 5)
        curve.append({"day": day + 1, "items_mastered": mastered})

    return {
        "total_reviews": total_reviews,
        "average_interval_at_end": sum(i["interval"] for i in items) / item_count,
        "average_ease_at_end": sum(i["ease"] for i in items) / item_count,
        "mastery_curve": curve,
    }


# ── Models ──────────────────────────────────────────────────────────────────


class Deck(models.Model):
    """
    A collection of SRS practice items grouped by topic or skill area.

    Decks can be auto-generated (vocabulary, grammar drills, pronunciation)
    or manually curated by instructors.
    """

    DECK_TYPE_CHOICES = [
        ("vocabulary", "Vocabulary Flashcards"),
        ("grammar", "Grammar Drills"),
        ("pronunciation", "Pronunciation Practice"),
        ("custom", "Custom Deck"),
    ]

    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    deck_type = models.CharField(max_length=20, choices=DECK_TYPE_CHOICES, default="vocabulary")
    language = models.CharField(max_length=5, default="en")

    # Optional association with a course or language test
    course_offering = models.ForeignKey(
        "academic.CourseOffering",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="srs_decks",
    )
    language_test = models.ForeignKey(
        "language.LanguageTest",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="srs_decks",
    )

    # CEFR target level for auto-generated content
    target_cefr = models.CharField(max_length=3, blank=True)
    is_auto_generated = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    created_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="srs_decks_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.title} ({self.get_deck_type_display()})"

    @property
    def item_count(self) -> int:
        return self.items.filter(is_active=True).count()


class CardItem(models.Model):
    """
    A single SRS item — can be a vocabulary flashcard, grammar drill,
    pronunciation word/phrase, or custom item.

    Item types map to the `content` JSON structure:
      - vocabulary: {front, back, examples, image_url, audio_url}
      - grammar: {prompt, answer, explanation, examples}
      - pronunciation: {text, phonetic, audio_prompt_url, tips}
      - custom: {question, answer, note}
    """

    ITEM_TYPE_CHOICES = [
        ("vocabulary", "Vocabulary"),
        ("grammar", "Grammar"),
        ("pronunciation", "Pronunciation"),
        ("custom", "Custom"),
    ]

    deck = models.ForeignKey(Deck, on_delete=models.CASCADE, related_name="items")
    item_type = models.CharField(max_length=20, choices=ITEM_TYPE_CHOICES, default="vocabulary")
    content = models.JSONField(help_text="Item content — structure depends on item_type.")
    tags = models.JSONField(default=list, blank=True)
    difficulty = models.CharField(max_length=20, default="elementary")
    sort_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["deck", "sort_order"]

    def __str__(self):
        front = (
            self.content.get("front")
            or self.content.get("prompt")
            or self.content.get("text")
            or self.content.get("question", f"Item #{self.pk}")
        )
        return f"{str(front)[:60]} ({self.get_item_type_display()})"


class PracticeSession(models.Model):
    """
    A single practice session — groups reviews done in one sitting.
    """

    student = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.CASCADE,
        related_name="srs_sessions",
    )
    deck = models.ForeignKey(Deck, on_delete=models.CASCADE, related_name="sessions")
    started_at = models.DateTimeField(default=timezone.now)
    completed_at = models.DateTimeField(null=True, blank=True)
    items_reviewed = models.PositiveIntegerField(default=0)
    items_correct = models.PositiveIntegerField(default=0)
    average_quality = models.FloatField(null=True, blank=True)
    duration_seconds = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["-started_at"]

    def __str__(self):
        return f"{self.student} — {self.deck.title} ({self.started_at.date()})"


class CardProgress(models.Model):
    """
    Per-student, per-card progress — SM-2 state machine.

    Tracks ease factor, interval, repetitions, and due date for each
    card the student has seen. This is the server-authoritative SM-2 state.
    """

    student = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.CASCADE,
        related_name="srs_progress",
    )
    card = models.ForeignKey(
        CardItem,
        on_delete=models.CASCADE,
        related_name="progress_entries",
    )
    ease_factor = models.FloatField(default=2.5)
    interval = models.PositiveIntegerField(default=0)
    repetitions = models.PositiveIntegerField(default=0)
    next_review_at = models.DateTimeField(default=timezone.now)
    last_reviewed_at = models.DateTimeField(null=True, blank=True)
    consecutive_correct = models.PositiveIntegerField(default=0)
    total_reviews = models.PositiveIntegerField(default=0)
    total_correct = models.PositiveIntegerField(default=0)
    is_mastered = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("student", "card")]
        ordering = ["student", "card"]

    def __str__(self):
        return f"{self.student} / {self.card} — EF={self.ease_factor:.1f} I={self.interval}"

    def review(self, quality: int):
        """Apply SM-2 after reviewing this card."""
        new_interval, new_ease, new_reps = sm2_next_interval(
            quality,
            self.repetitions,
            self.ease_factor,
            self.interval,
        )
        self.interval = new_interval
        self.ease_factor = new_ease
        self.repetitions = new_reps
        self.total_reviews += 1
        self.last_reviewed_at = timezone.now()
        self.next_review_at = timezone.now() + timedelta(days=new_interval)

        if quality >= 3:
            self.total_correct += 1
            self.consecutive_correct += 1
        else:
            self.consecutive_correct = 0

        self.is_mastered = self.repetitions >= 5 and self.ease_factor >= 2.5
        self.save()


class ReviewLog(models.Model):
    """
    Individual review event — append-only audit log for mastery curves
    and SRS algorithm parameter tuning.
    """

    session = models.ForeignKey(
        PracticeSession,
        on_delete=models.CASCADE,
        related_name="reviews",
    )
    card = models.ForeignKey(
        CardItem,
        on_delete=models.CASCADE,
        related_name="reviews",
    )
    student = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.CASCADE,
        related_name="srs_reviews",
    )
    quality = models.PositiveSmallIntegerField()
    response_time_ms = models.PositiveIntegerField(null=True, blank=True)
    ease_before = models.FloatField()
    ease_after = models.FloatField()
    interval_before = models.PositiveIntegerField()
    interval_after = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.student} reviewed card #{self.card_id} — q={self.quality}"


class MasteryCurve(models.Model):
    """
    Pre-computed mastery snapshot for dashboard visualization.

    Regenerated after each session (not real-time — cached per day).
    Tracks: items seen, items mastered, items due today, average ease.
    """

    student = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.CASCADE,
        related_name="mastery_curves",
    )
    deck = models.ForeignKey(
        Deck,
        on_delete=models.CASCADE,
        related_name="mastery_curves",
    )
    snapshot_date = models.DateField(default=timezone.now)
    items_seen = models.PositiveIntegerField(default=0)
    items_mastered = models.PositiveIntegerField(default=0)
    items_due_today = models.PositiveIntegerField(default=0)
    average_ease = models.FloatField(null=True, blank=True)
    average_quality = models.FloatField(null=True, blank=True)
    streak_days = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = [("student", "deck", "snapshot_date")]
        ordering = ["-snapshot_date"]

    def __str__(self):
        return f"{self.student} / {self.deck.title} @ {self.snapshot_date}"

    @classmethod
    def snapshot_for_student(cls, student, deck):
        """Compute and save today's mastery curve snapshot."""
        today = timezone.now().date()
        progress = CardProgress.objects.filter(student=student, card__deck=deck)
        seen = progress.count()
        mastered = progress.filter(is_mastered=True).count()
        due = progress.filter(next_review_at__lte=timezone.now()).count()
        avg_ease = progress.aggregate(Avg("ease_factor"))["ease_factor__avg"]
        avg_q = ReviewLog.objects.filter(
            student=student,
            card__deck=deck,
        ).aggregate(Avg("quality"))["quality__avg"]

        # Streak: consecutive days with at least one session
        streak = 0
        check_date = today
        while True:
            has_session = PracticeSession.objects.filter(
                student=student,
                deck=deck,
                started_at__date=check_date,
            ).exists()
            if has_session:
                streak += 1
                check_date -= timedelta(days=1)
            else:
                break

        obj, _ = cls.objects.update_or_create(
            student=student,
            deck=deck,
            snapshot_date=today,
            defaults={
                "items_seen": seen,
                "items_mastered": mastered,
                "items_due_today": due,
                "average_ease": avg_ease,
                "average_quality": avg_q,
                "streak_days": streak,
            },
        )
        return obj
