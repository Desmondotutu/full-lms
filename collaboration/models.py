"""
Phase 4 Sprint 19 — communication & collaboration fabric.

Four capabilities share this app because they share one seam: the way a
learner and an instructor talk to each other and see each other's time.

* :class:`Conversation` / :class:`Post` / :class:`WikiRevision` / :class:`Mention`
  — the communications suite (discussions, journals, blogs, wikis). Course
  chat already exists (``academic.models.chat``); this is the durable,
  threadable half that Blackboard calls "Interaction".
* :class:`CalendarSubscription` — which calendar sources feed *this* user's
  unified calendar. Default-on, opt-out, one row per source.
* :class:`NotificationPreference` — per-channel, per-category delivery
  opt-in, enforced at the dispatcher (``collaboration.notify``) rather than
  at call sites, so a new caller cannot bypass it.
* :class:`PushDevice` / :class:`PushDelivery` — the push channel. Mobile is
  Sprint 24; the device registry and the delivery queue land now so push is
  a real, testable channel rather than a preference for something that
  cannot exist yet.

Scoping follows ``academic.models.chat``: no ``institution`` FK.
Everything reachable from a ``CourseOffering`` inherits the offering's
membership; a ``tenant_wide`` conversation is visible to the whole
institution.
"""

from django.conf import settings
from django.db import models
from django.utils import timezone


class Conversation(models.Model):
    """
    One conversation in a course (or the tenant).

    The four kinds differ in who may read and who may write, not in shape:

    ``discussion``
        Course-wide thread. Everyone in the offering reads; members post.
    ``journal``
        Private to its author plus the offering's teaching staff. A journal
        is never a course-wide read — that is the whole point of a journal,
        and the difference is enforced in ``collaboration.conversations``.
        A *group* journal (``group`` set) is the one widening: the group's
        members plus teaching staff read and post, nobody else. Grades in
        a group journal stay per-member (see :class:`ConversationGrade`),
        so members see each other's posts, never each other's grades.
    ``blog``
        Course-wide entries authored by teaching staff. Members read.
    ``wiki``
        Course-wide collaborative page. Members may edit; every save is a
        numbered :class:`WikiRevision`, so the history is the record.

    ``visibility`` narrows any kind further (a single-student discussion, a
    staff-only blog); ``course_offering`` null + ``tenant_wide`` true is the
    tenant noticeboard.
    """

    class Kind(models.TextChoices):
        DISCUSSION = "discussion", "Discussion"
        JOURNAL = "journal", "Journal"
        BLOG = "blog", "Blog"
        WIKI = "wiki", "Wiki"
        CLASS_CONVERSATION = "class_conversation", "Class conversation (on content)"

    class Visibility(models.TextChoices):
        COURSE = "course", "Everyone in the course"
        PARTICIPANTS = "participants", "Named participants only"

    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.DISCUSSION)
    course_offering = models.ForeignKey(
        "academic.CourseOffering",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="conversations",
    )
    tenant_wide = models.BooleanField(
        default=False,
        help_text="Visible to the whole tenant. Requires no course offering.",
    )
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    visibility = models.CharField(
        max_length=20, choices=Visibility.choices, default=Visibility.COURSE,
    )
    # Class Conversations (Blackboard parity): anchor the thread to a specific
    # content item (Document/Assignment). Null for ordinary course-wide
    # conversations.
    content_item = models.ForeignKey(
        "academic.ContentItem",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="class_conversations",
    )
    # P0c: a class conversation may instead anchor to an assignment or a
    # test (assessment). Exactly one of the three anchors is set for
    # ``kind='class_conversation'`` (enforced in
    # ``collaboration.conversations.create_conversation``); the partial
    # unique constraints below keep it to one thread per assignment/test.
    assignment = models.ForeignKey(
        "academic.Assignment",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="class_conversations",
    )
    assessment = models.ForeignKey(
        "assessment.Assessment",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="class_conversations",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="conversations_authored",
    )
    # Graded discussions/journals (P1, audit E8/E9). ``points_possible``
    # null means ungraded — the pre-P1 behaviour of every conversation.
    # Only discussion/journal may carry points, only teaching staff may
    # set them, and the gradebook column (``grade_component``) is created
    # lazily on the first grade rather than at creation, so a graded
    # thread nobody has marked yet does not pollute the gradebook. The
    # rules live in ``collaboration.conversations``; ``clean()`` below
    # states them for model-level callers too.
    points_possible = models.DecimalField(
        max_digits=7, decimal_places=2, null=True, blank=True,
        help_text="Points possible when graded. Null = ungraded.",
    )
    grade_weight = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
        help_text=(
            "Gradebook weight (percent) of the linked component. "
            "Defaults to points_possible (capped at 100) when points "
            "are set without a weight."
        ),
    )
    grade_component = models.ForeignKey(
        "academic.AssessmentComponent",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="conversations",
        help_text="Gradebook column created on the first grade.",
    )
    # Group journal (P1, audit E9): a journal assigned to one course
    # group. Group members + teaching staff read/post; grading is
    # per-member. SET_NULL on group deletion narrows the journal back
    # to author + staff rather than deleting the writing.
    group = models.ForeignKey(
        "academic.CourseGroup",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="journal_conversations",
    )
    is_pinned = models.BooleanField(default=False)
    is_locked = models.BooleanField(
        default=False,
        help_text="Locked conversations accept reads only — new posts are refused.",
    )
    is_archived = models.BooleanField(default=False)

    # Wiki pointer: the revision currently rendered as the page body. Null for
    # every other kind, and for a wiki that has never been saved.
    current_revision = models.ForeignKey(
        "WikiRevision",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    participants = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        through="ConversationParticipant",
        related_name="conversation_participantships",
        # Two FKs point at CustomUser (``user`` and ``added_by``), so Django
        # cannot infer which is the participant without being told.
        through_fields=("conversation", "user"),
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_activity_at = models.DateTimeField(
        default=timezone.now,
        help_text="Denormalised latest post time, for ordering without a join.",
    )

    class Meta:
        db_table = "collaboration_conversations"
        ordering = ["-is_pinned", "-last_activity_at"]
        indexes = [
            models.Index(fields=["course_offering", "kind"]),
            models.Index(fields=["tenant_wide", "is_archived"]),
            models.Index(fields=["-last_activity_at"]),
        ]
        constraints = [
            models.CheckConstraint(
                check=(
                    models.Q(tenant_wide=True)
                    | models.Q(course_offering__isnull=False)
                ),
                name="collab_conversation_scoped",
            ),
            models.UniqueConstraint(
                fields=["assignment"],
                condition=models.Q(assignment__isnull=False),
                name="collab_one_class_conversation_per_assignment",
            ),
            models.UniqueConstraint(
                fields=["assessment"],
                condition=models.Q(assessment__isnull=False),
                name="collab_one_class_conversation_per_assessment",
            ),
            models.CheckConstraint(
                check=(
                    models.Q(points_possible__isnull=True)
                    | models.Q(points_possible__gt=0)
                ),
                name="collab_points_possible_positive",
            ),
            models.CheckConstraint(
                check=(
                    models.Q(grade_weight__isnull=True)
                    | models.Q(grade_weight__gt=0, grade_weight__lte=100)
                ),
                name="collab_grade_weight_range",
            ),
        ]

    def __str__(self):
        scope = self.course_offering_id or "tenant"
        return f"[{self.kind}] {self.title} ({scope})"

    @property
    def is_graded(self) -> bool:
        """Points set = graded. Null points = ungraded (the default)."""
        return self.points_possible is not None

    def clean(self):
        from django.core.exceptions import ValidationError

        errors = {}
        graded_kinds = (self.Kind.DISCUSSION, self.Kind.JOURNAL)
        if self.points_possible is not None:
            if self.kind not in graded_kinds:
                errors["points_possible"] = (
                    "Only discussions and journals can be graded."
                )
            if self.points_possible <= 0:
                errors["points_possible"] = "Points possible must be greater than zero."
            if not self.course_offering_id or self.tenant_wide:
                errors["points_possible"] = (
                    "A graded conversation belongs to a course offering."
                )
        if self.grade_weight is not None:
            if self.points_possible is None:
                errors["grade_weight"] = (
                    "A grade weight needs points possible — set points first."
                )
            elif not (0 < self.grade_weight <= 100):
                errors["grade_weight"] = "Grade weight must be between 0 and 100."
        if self.group_id:
            if self.kind != self.Kind.JOURNAL:
                errors["group"] = "Only a journal can be assigned to a course group."
            elif (
                self.course_offering_id
                and self.group.group_set.offering_id != self.course_offering_id
            ):
                errors["group"] = (
                    "The group must belong to the journal's course offering."
                )
        if (
            self.grade_component_id and self.course_offering_id
            and self.grade_component.course_offering_id != self.course_offering_id
        ):
            errors["grade_component"] = (
                "The grade component must belong to the same offering."
            )
        if errors:
            raise ValidationError(errors)


class ConversationOfferingShare(models.Model):
    """
    An extra offering a conversation is shared into (cross-course messaging).

    The primary ``course_offering`` stays the conversation's home; share rows
    are the *permission* mechanism: members of a shared offering gain read
    access, and the rules in ``collaboration.conversations`` refuse to create
    a share into a course the creator does not teach. Journals and blogs are
    never shared — their privacy and authorship are offering-scoped by design.
    """

    conversation = models.ForeignKey(
        Conversation, on_delete=models.CASCADE, related_name="share_rows",
    )
    offering = models.ForeignKey(
        "academic.CourseOffering",
        on_delete=models.CASCADE,
        related_name="shared_conversations",
    )
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="conversation_shares_added",
    )
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "collaboration_conversation_shares"
        ordering = ["added_at"]
        unique_together = [("conversation", "offering")]

    def __str__(self):
        return f"{self.conversation_id} shared into offering {self.offering_id}"


class ConversationParticipant(models.Model):
    """Explicit membership for ``visibility='participants'`` conversations."""

    class Role(models.TextChoices):
        MEMBER = "member", "Member"
        MODERATOR = "moderator", "Moderator"
        OBSERVER = "observer", "Observer"

    conversation = models.ForeignKey(
        Conversation, on_delete=models.CASCADE, related_name="participant_rows",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="conversation_participant_rows",
    )
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.MEMBER)
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="conversation_participants_added",
    )
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "collaboration_conversation_participants"
        ordering = ["added_at"]
        unique_together = [("conversation", "user")]

    def __str__(self):
        return f"{self.user} in {self.conversation_id}"


class ConversationGrade(models.Model):
    """
    One student's grade + feedback in a graded discussion/journal.

    Per-student even in a group journal: the group shares the writing,
    never the marks — each member is graded on their own contribution
    and sees only their own row. ``score`` is nullable so feedback can
    be given (or a grade cleared) without inventing a number; a null
    score writes no gradebook entry.

    ``score_entry`` is the gradebook row this grade synced to
    (``academic.ScoreEntry`` under the conversation's
    ``grade_component``). It is the link, not a second source of truth:
    re-grading rewrites both, and clearing the score deletes the entry.
    A gradebook-side override after that is the gradebook's own feature
    and wins until the next re-grade (see
    ``collaboration.conversations.grade_participant``).
    """

    conversation = models.ForeignKey(
        Conversation, on_delete=models.CASCADE, related_name="grades",
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="conversation_grades",
    )
    score = models.DecimalField(
        max_digits=7, decimal_places=2, null=True, blank=True,
        help_text="Null = feedback only / grade cleared.",
    )
    feedback = models.TextField(blank=True)
    graded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="conversation_grades_given",
    )
    graded_at = models.DateTimeField(null=True, blank=True)
    score_entry = models.ForeignKey(
        "academic.ScoreEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="conversation_grades",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "collaboration_conversation_grades"
        ordering = ["conversation_id", "student__last_name", "student_id"]
        unique_together = [("conversation", "student")]
        indexes = [models.Index(fields=["student", "conversation"])]
        constraints = [
            models.CheckConstraint(
                check=models.Q(score__isnull=True) | models.Q(score__gte=0),
                name="collab_grade_score_non_negative",
            ),
        ]

    def __str__(self):
        return f"{self.student} in {self.conversation_id}: {self.score}"


class Post(models.Model):
    """
    A message in a conversation. ``parent`` makes it a reply; depth is capped
    at :data:`MAX_REPLY_DEPTH` by the service, because an unbounded thread is
    unreadable in both the UI and the iCal-adjacent notification preview.
    """

    conversation = models.ForeignKey(
        Conversation, on_delete=models.CASCADE, related_name="posts",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="conversation_posts",
    )
    parent = models.ForeignKey(
        "self", on_delete=models.CASCADE, null=True, blank=True, related_name="replies",
    )
    body = models.TextField(max_length=20000)
    is_deleted = models.BooleanField(
        default=False,
        help_text="Soft-deleted for moderation; the row keeps its audit value.",
    )
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="conversation_posts_deleted",
    )
    deleted_at = models.DateTimeField(null=True, blank=True)
    edited_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "collaboration_posts"
        ordering = ["created_at", "id"]
        indexes = [
            models.Index(fields=["conversation", "created_at"]),
            models.Index(fields=["conversation", "parent"]),
            models.Index(fields=["author", "-created_at"]),
        ]

    def __str__(self):
        return f"{self.author} @ {self.conversation_id}: {self.body[:40]}"


class WikiRevision(models.Model):
    """
    One save of a wiki page. ``number`` is per-conversation and gap-free, so a
    restore is "make revision N current" and the history reads as a sequence
    rather than a set.
    """

    conversation = models.ForeignKey(
        Conversation, on_delete=models.CASCADE, related_name="revisions",
    )
    number = models.PositiveIntegerField()
    title = models.CharField(max_length=255)
    body = models.TextField()
    summary = models.CharField(
        max_length=255, blank=True, help_text="Edit note shown in the history.",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="wiki_revisions_authored",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "collaboration_wiki_revisions"
        ordering = ["conversation_id", "-number"]
        unique_together = [("conversation", "number")]
        indexes = [models.Index(fields=["conversation", "-number"])]

    def __str__(self):
        return f"{self.conversation_id} r{self.number} ({self.title})"


class Mention(models.Model):
    """An ``@user`` reference resolved inside a post body."""

    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="mentions")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="conversation_mentions",
    )
    token = models.CharField(
        max_length=150, help_text="The literal text that resolved, e.g. '@j.okafor'.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "collaboration_mentions"
        ordering = ["id"]
        unique_together = [("post", "user")]

    def __str__(self):
        return f"{self.token} → {self.user_id}"


class CalendarSubscription(models.Model):
    """
    Which calendar sources reach one user's unified calendar.

    Every source is on unless a row says otherwise, so the unified calendar
    is useful on day one; a row exists only to switch something off or to
    carry per-source colour preference.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="calendar_subscriptions",
    )
    source = models.CharField(
        max_length=20,
        help_text="Registry key from collaboration.calendar_sources.",
    )
    is_enabled = models.BooleanField(default=True)
    color_override = models.CharField(
        max_length=7, blank=True, help_text="#rrggbb, empty to use the source default.",
    )

    class Meta:
        db_table = "collaboration_calendar_subscriptions"
        ordering = ["source"]
        unique_together = [("user", "source")]

    def __str__(self):
        return f"{self.user_id} {self.source}={'on' if self.is_enabled else 'off'}"


class NotificationPreference(models.Model):
    """
    Per-category, per-channel delivery opt-in.

    Absent row = the category default (see ``collaboration.notify``). A row
    with ``is_enabled=False`` is an opt-out that a call site cannot override.
    ``quiet_start``/``quiet_end`` are UTC wall times (client converts); an
    end at or before the start means the window wraps past midnight.

    Note: ``CustomUser.notification_preferences`` (a Sprint 1 JSONField keyed
    by notification *type*) still exists and still backs the older Phase F
    endpoints. This table is the matrix Sprint 19 gates dispatch on, because
    a JSON blob cannot express "email off for calendar, on for grading, with
    quiet hours" — the shape a user actually needs. The legacy field is left
    untouched rather than migrated: it is read by endpoints this sprint does
    not own, and a silent rewrite of a user's stored JSON is not a change to
    make inside an unrelated feature.
    """

    class Category(models.TextChoices):
        COURSE = "course", "Course activity"
        GRADING = "grading", "Grading"
        CALENDAR = "calendar", "Calendar & sessions"
        ANNOUNCEMENT = "announcement", "Announcements"
        CONVERSATION = "conversation", "Conversations & mentions"
        SYSTEM = "system", "System"
        SECURITY = "security", "Security"

    CHANNELS = ("in_app", "email", "push", "sms")

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notification_preference_rows",
    )
    category = models.CharField(max_length=20, choices=Category.choices)
    channel = models.CharField(max_length=20)
    is_enabled = models.BooleanField(default=True)
    quiet_start = models.TimeField(
        null=True,
        blank=True,
        help_text="UTC wall time; deliveries in this window are deferred.",
    )
    quiet_end = models.TimeField(null=True, blank=True)

    class Meta:
        db_table = "collaboration_notification_preferences"
        ordering = ["category", "channel"]
        unique_together = [("user", "category", "channel")]
        constraints = [
            models.CheckConstraint(
                check=models.Q(channel__in=["in_app", "email", "push", "sms"]),
                name="collab_pref_channel_known",
            ),
        ]

    def __str__(self):
        return f"{self.user_id} {self.category}/{self.channel}={self.is_enabled}"


class PushDevice(models.Model):
    """A registered device for the push channel (consumed in Sprint 24)."""

    class Platform(models.TextChoices):
        IOS = "ios", "iOS"
        ANDROID = "android", "Android"
        WEB = "web", "Web push"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="push_devices",
    )
    token = models.CharField(max_length=512)
    platform = models.CharField(max_length=20, choices=Platform.choices)
    app_version = models.CharField(max_length=40, blank=True)
    is_active = models.BooleanField(default=True)
    last_seen_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "collaboration_push_devices"
        ordering = ["-last_seen_at"]
        unique_together = [("user", "token")]

    def __str__(self):
        return f"{self.user_id} {self.platform} {self.token[:12]}…"


class PushDelivery(models.Model):
    """
    A queued push message and its outcome.

    Mobile is Sprint 24, so nothing drains this queue yet — that is the
    point: the *preference* is real today (a user can switch push off and
    see that honoured), and the queue is inspectable rather than implicit in
    a log line.
    """

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Skipped (no device or suppressed)"

    device = models.ForeignKey(
        PushDevice, on_delete=models.CASCADE, related_name="deliveries",
    )
    notification_type = models.CharField(max_length=60)
    title = models.CharField(max_length=255)
    body = models.TextField(blank=True)
    link_url = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.QUEUED)
    attempts = models.PositiveSmallIntegerField(default=0)
    error = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "collaboration_push_deliveries"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "created_at"]),
            models.Index(fields=["device", "-created_at"]),
        ]

    def __str__(self):
        return f"{self.device_id} {self.notification_type} [{self.status}]"