"""
Runtime state for the standards app (Phase 4 Sprint 20).

One design decision shapes everything here: **the stored record is
version-neutral, the vocabulary is not.** A row holds ``completion_status``
because that is what both 2004 and cmi5 call it and what neither 1.2 nor the
rollup disagree with; :mod:`standards.cmi` decides what to *call* it when a
given version asks. Storing per-version keys instead would mean three columns
per fact and a migration every time a version is added.

The consequence to be careful about: ``cmi.core.lesson_status`` (1.2) carries
both completion and success in one field, while 2004 splits them. The row has
separate ``completion_status`` and ``success_status`` columns, and
:func:`standards.cmi.success_for` reconciles them on the way in and out. Storing
only what 1.2 can express would throw away 2004's distinction between
"completed but failed" and "passed".

``extra`` holds what cannot be a column: the ``cmi.interactions.n.*`` list and,
for cmi5, the per-activity tree. Those are addressed by ids the content invents
at runtime, so there is nothing to declare in advance — which is exactly why a
relational schema cannot hold them and a JSON column can.
"""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone

from standards import cmi


class ScormRuntime(models.Model):
    """
    One attempt at a SCORM/cmi5 package, with the full runtime data model.

    Keyed by ``(package, student, attempt_number)`` rather than one row per
    package/student: the standard explicitly allows a learner to retry, and a
    single row per package would mean a second attempt silently overwriting the
    first attempt's history. ``academic.SCORMPackage``/``SCORMAttempt`` keep
    their existing one-row-per-student shape for the gradebook rollup; this
    table is the detail behind it.
    """

    class Mode(models.TextChoices):
        BROWSE = "browse", "Browse"
        NORMAL = "normal", "Normal"
        REVIEW = "review", "Review"

    class Entry(models.TextChoices):
        AB_INITIO = "ab-initio", "Ab initio"
        RESUME = "resume", "Resume"
        EMPTY = "", "Empty"

    package = models.ForeignKey(
        "academic.SCORMPackage",
        on_delete=models.CASCADE,
        related_name="runtimes",
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="scorm_runtimes",
    )
    attempt_number = models.PositiveIntegerField(default=1)

    #: Which vocabulary this attempt is exposed through. Denormalised from the
    #: package so an attempt taken against 1.2 content keeps 1.2 semantics even
    #: if the package row is later re-labelled.
    version = models.CharField(
        max_length=10,
        choices=[
            (cmi.SCORM_12, "SCORM 1.2"),
            (cmi.SCORM_2004, "SCORM 2004"),
            (cmi.CMI5, "cmi5"),
        ],
        default=cmi.SCORM_12,
    )

    #: ── the CMI record, version-neutral ──────────────────────────────────
    completion_status = models.CharField(max_length=20, default="unknown")
    success_status = models.CharField(max_length=20, default="unknown")
    score_raw = models.DecimalField(max_digits=8, decimal_places=3, null=True, blank=True)
    score_min = models.DecimalField(max_digits=8, decimal_places=3, null=True, blank=True)
    score_max = models.DecimalField(max_digits=8, decimal_places=3, null=True, blank=True)
    completion_threshold = models.DecimalField(
        max_digits=6, decimal_places=4, null=True, blank=True
    )
    progress_measure = models.DecimalField(max_digits=6, decimal_places=4, null=True, blank=True)
    location = models.CharField(max_length=1000, blank=True)
    suspend_data = models.TextField(blank=True)
    credit = models.CharField(max_length=10, default="credit")
    exit_choice = models.CharField(max_length=20, blank=True)
    entry = models.CharField(max_length=20, default="")
    mode = models.CharField(max_length=10, choices=Mode.choices, default=Mode.NORMAL)
    scorm_type = models.CharField(max_length=30, blank=True)

    #: ISO 8601 duration as SCORM encodes it: ``PT1H30M5S``, ``P1DT2H``.
    #: Kept as text because that *is* the wire format; a datetime column would
    #: force a lossy round-trip for content that reads it back verbatim.
    total_time = models.CharField(max_length=60, default="PT0S")
    session_seconds = models.PositiveIntegerField(default=0)

    #: Read-only-from-the-client identity fields the LMS is the source for.
    #: Named ``lms_student_id`` because ``student_id`` is already the FK's
    #: implicit column; the wire name stays ``cmi.core.student_id``.
    lms_student_id = models.CharField(max_length=255, blank=True)
    student_name = models.CharField(max_length=255, blank=True)
    data_from_lms = models.TextField(blank=True)

    #: Everything addressed by a content-invented id.
    extra = models.JSONField(default=dict, blank=True)

    initialized = models.BooleanField(default=False)
    last_error = models.CharField(max_length=10, default="0")
    last_error_at = models.DateTimeField(null=True, blank=True)

    started_at = models.DateTimeField(default=timezone.now)
    committed_at = models.DateTimeField(null=True, blank=True)
    exited_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["package", "student", "-attempt_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["package", "student", "attempt_number"],
                name="uniq_scorm_runtime_attempt",
            ),
        ]

    def __str__(self):
        return (
            f"{self.student} @ {self.package_id} "
            f"attempt {self.attempt_number} ({self.completion_status})"
        )

    # ── convenience ────────────────────────────────────────────────────────

    @property
    def is_complete(self) -> bool:
        return self.completion_status in ("completed", "passed")

    def interaction_key(self, index, suffix: str) -> str:
        return f"{cmi.interaction_prefix(self.version)}{index}.{suffix}"

    def activity_key(self, activity_id: str, suffix: str = "") -> str:
        prefix = cmi.activity_prefix(self.version)
        return f"{prefix}{activity_id}" + (f".{suffix}" if suffix else "")


class ScormInteraction(models.Model):
    """
    One ``cmi.interactions.n`` row, projected out of ``ScormRuntime.extra``.

    Stored as a table as well as in ``extra`` so the conformance suite and an
    instructor's report can ask "how did this learner answer question 3 across
    every attempt" without loading and parsing every runtime's JSON.
    """

    class Result(models.TextChoices):
        CORRECT = "correct", "Correct"
        INCORRECT = "incorrect", "Incorrect"
        UNANTICIPATED = "unanticipated", "Unanticipated"
        NEUTRAL = "neutral", "Neutral"

    runtime = models.ForeignKey(
        ScormRuntime,
        on_delete=models.CASCADE,
        related_name="interactions",
    )
    index = models.PositiveIntegerField()
    identifier = models.CharField(max_length=255, blank=True)
    student_response = models.TextField(blank=True)
    result = models.CharField(max_length=30, choices=Result.choices, blank=True)
    latency = models.CharField(max_length=60, blank=True)
    description = models.TextField(blank=True)
    #: Seconds, parsed from the ISO 8601 ``latency`` when it parses.
    latency_seconds = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["runtime", "index"]
        constraints = [
            models.UniqueConstraint(
                fields=["runtime", "index"],
                name="uniq_scorm_interaction_index",
            ),
        ]

    def __str__(self):
        return f"{self.runtime_id} interaction {self.index}"


# ── AICC ────────────────────────────────────────────────────────────────────


class AiccAttempt(models.Model):
    """
    One attempt at an **AICC** module — the pre-SCORM data model.

    AICC is not SCORM 1.2 with different field names. Its
    ``aicc.core.lesson_status`` is a letter string whose components are all
    optional and combinable (``CP``, ``CL``, ``CRL``, …): ``C`` completion,
    ``L`` a bookmark the learner can return to, ``P``/``F`` the outcome, ``S``
    the generic success flag, ``B`` browsed, ``R`` reserved. It carries
    ``aicc.core.student_data`` as the LMS-to-content channel, and it has no
    score of its own beyond a raw number on a 0-100 scale the content declares.
    Modelling it as SCORM is how content ends up silently broken, so it gets its
    own row.

    What *closes* an attempt is ``exit_lesson``, not the ``L`` in the status:
    ``L`` means there is a place to come back to, which is precisely what keeps
    an attempt open.
    """

    class Status(models.TextChoices):
        NOT_ATTEMPTED = "", "Not attempted"
        PASSED = "P", "Passed"
        FAILED = "F", "Failed"
        INCOMPLETE = "I", "Incomplete"
        BROWSE = "B", "Browsed"
        RESERVED = "R", "Reserved"

    package = models.ForeignKey(
        "academic.SCORMPackage",
        on_delete=models.CASCADE,
        related_name="aicc_attempts",
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="aicc_attempts",
    )
    attempt_number = models.PositiveIntegerField(default=1)

    #: The raw C/L/R string exactly as content set it, e.g. "CI" or "CRL".
    #: Kept verbatim because AICC content reads it back and compares literally.
    lesson_status = models.CharField(max_length=10, default="")
    completion = models.CharField(max_length=2, blank=True)  # C
    location_status = models.CharField(max_length=2, blank=True)  # L
    success_status = models.CharField(max_length=2, blank=True)  # S / R
    score_raw = models.DecimalField(max_digits=8, decimal_places=3, null=True, blank=True)
    lesson_location = models.CharField(max_length=1000, blank=True)
    #: The LMS-to-content channel. Reserved by the standard for the LMS, and
    #: the reason AICC is not merely SCORM-with-renamed-fields.
    student_data = models.TextField(blank=True)
    exit_lesson = models.CharField(max_length=20, blank=True)
    total_time = models.CharField(max_length=60, default="PT0S")
    session_seconds = models.PositiveIntegerField(default=0)

    #: AICC's own error vocabulary, tracked per attempt so ``GetLastError``
    #: has something to read. AICC numbers a few codes differently from SCORM,
    #: so this is not shared with ScormRuntime.last_error.
    last_error = models.CharField(max_length=10, default="0")

    started_at = models.DateTimeField(default=timezone.now)
    committed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["package", "student", "-attempt_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["package", "student", "attempt_number"],
                name="uniq_aicc_attempt",
            ),
        ]

    def __str__(self):
        return f"{self.student} @ AICC {self.package_id} ({self.lesson_status or '?'})"


# ── xAPI ────────────────────────────────────────────────────────────────────


class XapiActor(models.Model):
    """
    An xAPI actor, by ``objectType``: Agent, Group, or Anonymous.

    Deduplicated on the natural key rather than on the JSON, because the same
    agent arrives from many statements and re-creating a row per statement is
    how an LRS quietly grows without bound.
    """

    class ObjectType(models.TextChoices):
        AGENT = "Agent", "Agent"
        GROUP = "Group", "Group"
        ANONYMOUS = "Anonymous", "Anonymous"

    object_type = models.CharField(
        max_length=12, choices=ObjectType.choices, default=ObjectType.AGENT
    )
    #: Inverse-FQDN for an Agent; an opaque uuid for a Group.
    name = models.CharField(max_length=255, db_index=True)
    #: Display name, when the statement carried one.
    display_name = models.CharField(max_length=255, blank=True)
    #: For a Group: the agent names it contains.
    member_names = models.JSONField(default=list, blank=True)
    #: The platform user this actor maps to, when it maps to one. Statements
    #: from outside (a simulator POSTing directly) have no such link.
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="xapi_actors",
    )

    class Meta:
        ordering = ["object_type", "name"]
        constraints = [
            models.UniqueConstraint(fields=["object_type", "name"], name="uniq_xapi_actor"),
        ]

    def __str__(self):
        return f"{self.object_type}:{self.name}"


class XapiVerb(models.Model):
    """A verb, identified by its IRI — the part that makes it a vocabulary."""

    iri = models.CharField(max_length=500, unique=True)
    display_name = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["iri"]

    def __str__(self):
        return self.iri


class XapiActivity(models.Model):
    """
    An activity: the thing acted on.

    ``iri`` is the identity; ``object_type`` of ``Activity`` is the only value
    the 2nd edition allows for a verb's object, so it is not stored.
    """

    iri = models.CharField(max_length=500, unique=True)
    name = models.CharField(max_length=255, blank=True)
    #: Platform course this activity belongs to, for reporting. Optional: xAPI
    #: allows activities that belong to no course.
    course = models.ForeignKey(
        "academic.Course",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="xapi_activities",
    )
    definition = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["iri"]

    def __str__(self):
        return self.iri


class XapiStatement(models.Model):
    """
    One xAPI statement, stored near-verbatim.

    ``id`` is the statement UUID the sender minted and is **unique** — that is
    the whole idempotency mechanism. A client that retries a POST, or a network
    that delivers twice, must not produce two attempts of the same event; the
    2nd edition makes de-duplication the receiver's job and this is where it
    happens.

    ``payload`` keeps the original JSON so a query can return what was actually
    sent rather than a lossy re-projection of the columns.
    """

    statement_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    actor = models.ForeignKey(
        XapiActor,
        on_delete=models.PROTECT,
        related_name="statements",
    )
    verb = models.ForeignKey(
        XapiVerb,
        on_delete=models.PROTECT,
        related_name="statements",
    )
    activity = models.ForeignKey(
        XapiActivity,
        on_delete=models.PROTECT,
        related_name="statements",
    )
    timestamp = models.DateTimeField(default=timezone.now)
    #: Set for statements targeting a Sub-Statement or Agent.
    object_type = models.CharField(max_length=20, default="Activity")
    result = models.JSONField(null=True, blank=True)
    context = models.JSONField(default=dict, blank=True)
    payload = models.JSONField(default=dict, blank=True)
    received_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        ordering = ["-timestamp"]
        indexes = [
            models.Index(fields=["activity", "-timestamp"]),
            models.Index(fields=["actor", "-timestamp"]),
            models.Index(fields=["verb", "-timestamp"]),
        ]

    def __str__(self):
        return f"{self.actor_id} {self.verb_id} {self.activity_id} @{self.timestamp}"


class ToolConnector(models.Model):
    """
    A tenant's authorisation for one vendor connector, and its per-offering links.

    ``is_authorised`` is the whole point of the row. It is recorded by an
    administrator who completed the OAuth grant out of band; the platform never
    holds the vendor's refresh token — it is in the tenant's secret store, not
    here — so this row says *that* a grant exists, never *how* to use it. That
    keeps the same table safe to render in an admin list.

    ``links`` records which offerings a connector is available to, because an
    institution's Turnitin account is usually scoped to some faculties and not
    others, and a connector that silently applied everywhere would submit work
    to an account that cannot accept it.
    """

    class Kind(models.TextChoices):
        DOCUMENT_LIBRARY = "document_library", "Document library"
        VIDEO_LIBRARY = "video_library", "Video library"
        ORIGINALITY = "originality", "Originality checking"
        LTI_TOOL = "lti_tool", "LTI 1.3 tool"

    provider_key = models.CharField(max_length=40, db_index=True)
    label = models.CharField(max_length=100, blank=True)
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.DOCUMENT_LIBRARY)
    #: Set by the admin who completed the grant. Never stores a token.
    is_authorised = models.BooleanField(default=False)
    authorised_at = models.DateTimeField(null=True, blank=True)
    authorised_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="tool_connectors_authorised",
    )
    #: Non-secret configuration only — a Drive folder id, a Panopto playlist.
    settings = models.JSONField(default=dict, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["provider_key"]
        constraints = [
            models.UniqueConstraint(fields=["provider_key"], name="uniq_tool_connector_per_tenant"),
        ]

    def __str__(self):
        state = "authorised" if self.is_authorised else "not authorised"
        return f"{self.provider_key} ({state})"

    def mark_used(self) -> None:
        from django.utils import timezone

        self.last_used_at = timezone.now()
        self.save(update_fields=["last_used_at", "updated_at"])

    def is_available_to(self, offering) -> bool:
        """Authorised, and either unscoped or explicitly linked to ``offering``."""
        if not self.is_authorised:
            return False
        linked = self.offerings.filter(course_offering=offering)
        if linked.exists():
            return True
        return not self.offerings.exists()


class ToolConnectorLink(models.Model):
    """Which offerings a connector may be used from."""

    connector = models.ForeignKey(
        ToolConnector,
        on_delete=models.CASCADE,
        related_name="offerings",
    )
    course_offering = models.ForeignKey(
        "academic.CourseOffering",
        on_delete=models.CASCADE,
        related_name="tool_connector_links",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["connector", "course_offering"]
        constraints = [
            models.UniqueConstraint(
                fields=["connector", "course_offering"], name="uniq_tool_connector_link"
            ),
        ]

    def __str__(self):
        return f"{self.connector_id} → {self.course_offering_id}"


class XapiStateDocument(models.Model):
    """A State API document (activity state), keyed by stateId + activity."""

    actor = models.ForeignKey(
        XapiActor,
        on_delete=models.CASCADE,
        related_name="states",
    )
    activity = models.ForeignKey(
        XapiActivity,
        on_delete=models.CASCADE,
        related_name="states",
    )
    state_id = models.CharField(max_length=255)
    document = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["activity", "state_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["actor", "activity", "state_id"],
                name="uniq_xapi_state",
            ),
        ]

    def __str__(self):
        return f"{self.state_id} @ {self.activity_id}"
