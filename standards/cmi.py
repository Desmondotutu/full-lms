"""
The CMI data models, as data (Phase 4 Sprint 20, task 1).

SCORM is not one standard. 1.2, 2004 and cmi5 are three *different key
vocabularies* for the same handful of ideas, and the same concept has a
different name in each:

    lesson status     cmi.core.lesson_status        (1.2)
                      cmi.completion_status         (2004)
                      adlcp:completion_status       (cmi5)

An LMS that stores "completion" and exposes it under whichever name the client
asks for is conformant. One that stores a dict and returns whatever is in it is
not, because it cannot tell the difference between *this content wants the
bookmark* and *this content asks for a key that does not exist in its own
version*.

So each field is declared here with the versions it exists in, its data type,
whether it is writable, and the vocabulary it is allowed to take. ``SetValue``
looks the key up in that registry for the *content's* version; a miss is
error **401 (not implemented)**, which is what the standard asks for and what
a conformant content package is prepared to handle.

The declaration also carries the translation between vocabularies, so the
stored record is version-neutral: one row, three names. ``ALL_VERSIONS`` means
the key exists everywhere but is spelled differently.

Value vocabularies differ in a way that matters. 1.2's ``lesson_status`` is
``passed|completed|failed|incomplete|browsed`` — note **browsed**, which 2004
does not have. 2004 splits completion from success and adds ``unknown`` and
``not attempted``. cmi5 keeps 2004's split and adds ``not attempted``. cmi5
alone has ``progress_measure`` and per-activity trees. Translating a status
between versions is therefore a *lossy-or-refusing* operation, not a lookup —
:func:`translate_status` returns ``None`` when the value has no equivalent, and
callers refuse rather than guess.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

# ── Versions ────────────────────────────────────────────────────────────────

SCORM_12 = "1.2"
SCORM_2004 = "2004"
CMI5 = "cmi5"

ALL_VERSIONS = (SCORM_12, SCORM_2004, CMI5)
RUNTIME_VERSIONS = (SCORM_12, SCORM_2004)

#: What ``SCORMPackage.version`` holds, mapped onto this app's vocabulary.
VERSION_FOR_PACKAGE = {
    "1.2": SCORM_12,
    "2004": SCORM_2004,
    "1.2 ": SCORM_12,
    "2004 4th Ed": SCORM_2004,
    "cmi5": CMI5,
}


def normalise_version(raw: str) -> str:
    """Map a package's stored version string onto a vocabulary name."""
    return VERSION_FOR_PACKAGE.get((raw or "").strip(), SCORM_12)


# ── Vocabularies ────────────────────────────────────────────────────────────

#: 1.2 collapsed completion and success into one field, and had "browsed".
LESSON_STATUS_12 = ("passed", "completed", "failed", "incomplete", "browsed")
#: 2004 split them. "browsed" has no equivalent and is refused, not invented.
COMPLETION_2004 = ("completed", "incomplete", "not attempted", "unknown")
SUCCESS_2004 = ("passed", "failed", "unknown")
#: cmi5 adds "not attempted" to success as well.
SUCCESS_CMI5 = ("passed", "failed", "unknown", "not attempted")
ENTRY = ("ab-initio", "resume", "")
EXIT = ("time-out", "suspend", "logout", "normal", "")
ASSESSMENT = ("true", "false")


# ── The registry ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Field:
    """One element of the runtime data model, in one or more SCORM versions."""

    #: version -> the name this concept has *in that version*. A version
    #: missing from this mapping does not have the field at all. This is the
    #: only mapping that matters: the same concept has a different key in each
    #: vocabulary, so a name alone cannot identify a field.
    key: dict
    data_type: str = "string"  # string | boolean | real | integer | state
    writable: bool = True
    read_only: bool = False
    vocabulary: tuple = ()

    def names(self) -> set:
        return set(self.key.values())

    def exists_in(self, version: str) -> bool:
        return version in self.key

    def name_for(self, version: str) -> str | None:
        return self.key.get(version)


def _f(*args, **kw) -> Field:
    return Field(*args, **kw)


#: The canonical fields. Ordered roughly as the standards present them.
FIELDS: tuple = (
    # ── common across 1.2 and 2004, different names ────────────────────────
    _f(
        {
            SCORM_12: "cmi.core.lesson_status",
            SCORM_2004: "cmi.completion_status",
            CMI5: "adlcp:completion_status",
        },
        vocabulary=COMPLETION_2004 + ("browsed",),
    ),
    _f(
        {SCORM_2004: "cmi.success_status", CMI5: "adlcp:success_status"},
        vocabulary=SUCCESS_2004 + ("not attempted",),
    ),
    _f(
        {SCORM_12: "cmi.core.score.raw", SCORM_2004: "cmi.score.raw", CMI5: "cmi.score.raw"},
        data_type="real",
    ),
    _f(
        {SCORM_12: "cmi.core.score.min", SCORM_2004: "cmi.score.min", CMI5: "cmi.score.min"},
        data_type="real",
    ),
    _f(
        {SCORM_12: "cmi.core.score.max", SCORM_2004: "cmi.score.max", CMI5: "cmi.score.max"},
        data_type="real",
    ),
    _f({SCORM_12: "cmi.core.lesson_location", SCORM_2004: "cmi.location", CMI5: "cmi.location"}),
    _f(
        {SCORM_12: "cmi.core.student_id", SCORM_2004: "cmi.student_id", CMI5: "cmi.student_id"},
        read_only=True,
    ),
    _f(
        {
            SCORM_12: "cmi.core.student_name",
            SCORM_2004: "cmi.student_name",
            CMI5: "cmi.student_name",
        },
        read_only=True,
    ),
    _f(
        {SCORM_12: "cmi.core.credit", SCORM_2004: "cmi.credit", CMI5: "cmi.credit"},
        vocabulary=ASSESSMENT,
    ),
    _f(
        {SCORM_12: "cmi.core.entry", SCORM_2004: "cmi.entry", CMI5: "cmi.entry"},
        read_only=True,
        vocabulary=ENTRY,
    ),
    _f(
        {SCORM_12: "cmi.core.total_time", SCORM_2004: "cmi.total_time", CMI5: "cmi.total_time"},
        data_type="state",
    ),
    _f(
        {SCORM_12: "cmi.core.lesson_mode", SCORM_2004: "cmi.mode", CMI5: "cmi.mode"},
        read_only=True,
        vocabulary=("browse", "normal", "review"),
    ),
    _f({SCORM_12: "cmi.core.exit", SCORM_2004: "cmi.exit", CMI5: "cmi.exit"}, vocabulary=EXIT),
    _f({SCORM_12: "cmi.suspend_data", SCORM_2004: "cmi.suspend_data", CMI5: "cmi.suspend_data"}),
    _f(
        {SCORM_2004: "cmi.completion_threshold", CMI5: "adlcp:completion_threshold"},
        data_type="real",
    ),
    _f({SCORM_2004: "cmi.progress_measure", CMI5: "adlcp:progress_measure"}, data_type="real"),
    _f({CMI5: "adlcp:data_from_lms"}),
    _f({CMI5: "adlcp:completion_amount"}),
    _f(
        {CMI5: "adlcp:scorm_type"},
        vocabulary=(
            "assignment",
            "reference",
            "choice",
            "fill-in",
            "long-filler",
            "matching",
            "performance",
            "sequencing",
            "numeric",
            "other",
        ),
    ),
    _f({CMI5: "cmi.priority"}),
    _f({CMI5: "adlcp:completion_without_score"}),
)

#: Interaction sub-elements, shared by 1.2 (cmi.interactions.n) and
#: 2004/cmi5 (cmi.interactions_id). The prefix differs per version, so these
#: are declared as *suffixes* and joined by :mod:`standards.scorm_api`.
INTERACTION_SUFFIXES: tuple = (
    "id",
    "student_response",
    "result",
    "latency",
    "description",
)

INTERACTION_RESULT_12 = ("correct", "wrong", "unanticipated", "neutral", (-1.0, 1.0))
INTERACTION_RESULT_2004 = ("correct", "incorrect", "unanticipated", "neutral", (-1.0, 1.0))

#: cmi5 activities are addressed by id supplied at launch, so they cannot be
#: enumerated in advance — this is the prefix their sub-elements hang off.
ACTIVITY_PREFIX_12 = "cmi.activities."
ACTIVITY_PREFIX_2004 = "cmi.activities."
ACTIVITY_PREFIX_CMI5 = "cmi.activities."


def _index() -> dict:
    """
    ``(version, name) -> Field``.

    Keyed by *both*. Keying on the name alone loses the version dimension and
    then every name resolves to its field in every version — which is how
    ``adlcp:completion_status`` (a cmi5-only spelling) ends up looking valid to
    1.2 content, and how a 1.2 package silently starts receiving 2004 values.
    """
    out: dict = {}
    for f in FIELDS:
        for version, name in f.key.items():
            out[(version, name)] = f
    return out


BY_KEY: dict = _index()


def lookup(key: str, version: str):
    """
    The :class:`Field` that ``key`` names *in that version*, or ``None``.

    The version argument is load-bearing. ``cmi.progress_measure`` exists in
    2004 and cmi5 but is not part of 1.2, and ``adlcp:completion_status`` is
    cmi5-only: content asking for either under the wrong version must be told
    "not implemented" rather than served from a row that happens to hold a
    similar-looking value.
    """
    return BY_KEY.get((version, key))


def canonical_name(key: str, version: str) -> str | None:
    f = lookup(key, version)
    return None if f is None else f.name_for(version)


def writable_keys(version: str) -> Iterable[str]:
    for f in FIELDS:
        if f.writable and f.exists_in(version):
            yield f.name_for(version)


def interaction_prefix(version: str) -> str:
    return "cmi.interactions." if version == SCORM_12 else "cmi.interactions_id."


#: Container names per version. These have children and no value of their own,
#: so reading one is **201 (element cannot have children)** rather than 401.
#:
#: Version-specific on purpose: 1.2 nests everything under ``cmi.core.*`` and so
#: has no ``cmi`` container, while 2004 flattened it to ``cmi.*``. Treating the
#: *parent* of any key as a container instead would answer 201 for
#: ``cmi.progress_measure`` under 1.2 — telling content "that is a container"
#: about an element it has never heard of, when the honest answer is 401.
CONTAINERS = {
    SCORM_12: frozenset({"cmi.core", "cmi.interactions"}),
    SCORM_2004: frozenset({"cmi", "cmi.interactions_id"}),
    CMI5: frozenset({"cmi", "cmi.interactions_id"}),
}


def is_container(key: str, version: str) -> bool:
    """Is ``key`` itself a container in ``version`` (rather than a leaf)?"""
    if key in CONTAINERS.get(version, frozenset()):
        return True
    prefix = activity_prefix(version)
    return key.startswith(prefix)


def activity_prefix(version: str) -> str:
    return ACTIVITY_PREFIX_12 if version in (SCORM_12, SCORM_2004) else ACTIVITY_PREFIX_CMI5


# ── Status translation ──────────────────────────────────────────────────────


def translate_status(value: str, from_version: str, to_version: str) -> str | None:
    """
    A completion/success value in ``to_version``, or ``None`` if it has none.

    ``None`` is a real answer, not a failure to think of one: 1.2's ``browsed``
    has no 2004 equivalent (2004 expresses it as ``incomplete`` with no
    success status), and refusing is correct where inventing is not.
    """
    value = (value or "").strip().lower()
    if not value:
        return value
    if from_version == to_version:
        return value

    if value == "browsed":
        # The nearest honest 2004 answer: incomplete, success unknown.
        return "incomplete" if to_version != SCORM_12 else value

    if to_version == SCORM_12:
        # 1.2 folds success into one field; only pass/fail-style values survive.
        return value if value in LESSON_STATUS_12 else None

    if value in COMPLETION_2004 or value in SUCCESS_2004:
        return value
    return None


def success_for(status: str, version: str) -> str:
    """
    Derive the paired field: 1.2 has one field, 2004/cmi5 have two.

    ``completed`` is not a success status, and this is the trap that makes an
    LMS report "passed" for every module a learner merely finished.
    """
    status = (status or "").strip().lower()
    if version == SCORM_12:
        return status
    if status in ("passed", "failed"):
        return status
    return "unknown"
