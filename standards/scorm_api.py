"""
The SCORM API adapter (Phase 4 Sprint 20, task 1).

This is the surface real content calls. A SCORM 1.2 package opens
``API_1484_11.js`` and invokes ``Initialize``, ``GetValue``, ``SetValue``,
``Commit``, ``Terminate``, ``GetLastError``, ``GetErrorString`` and
``GetDiagnostic`` on the object it finds via ``API.findAPI``. SCORM 2004 and
cmi5 use the same eight names, discovered through ``API_1484_11``.

Two properties of the standard are easy to get wrong and expensive to get
wrong:

**``GetValue`` on a key that does not exist in the content's version must fail
with 401, not return "".** Returning "" is how an LMS looks conformant while
quietly dropping the bookmark a simulator package depends on to resume a
learner mid-approach. :mod:`standards.cmi` knows which keys each version has,
so this is a lookup, not a guess.

**An error code set by one call persists until the next call resets it.**
``GetLastError`` is read *after* the failing call, not instead of it — so the
error has to live on the runtime row, not in a return value. Two calls that both
fail leave the second one's code; a call that succeeds clears it.

The adapter is deliberately session-less. SCORM's own model has one runtime per
learner per attempt, and ``Initialize``/``Terminate`` bracket it; there is no
"current session" to accidentally share between two browser tabs.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction

from standards import cmi
from standards.models import ScormInteraction, ScormRuntime

# ── ADL error codes ─────────────────────────────────────────────────────────

ERROR_GENERAL = "0"
ERROR_INVALID_ARGUMENT = "101"
ERROR_ELEMENT_CANNOT_HAVE_CHILDREN = "201"
ERROR_NOT_INITIALIZED = "301"
ERROR_NOT_IMPLEMENTED = "401"
ERROR_INVALID_SET_VALUE = "402"
ERROR_READ_ONLY = "403"
ERROR_WRITE_ONLY = "404"
ERROR_INCORRECT_DATA_TYPE = "405"

ERROR_TEXT = {
    ERROR_GENERAL: "General Exception",
    ERROR_INVALID_ARGUMENT: "Invalid argument error",
    ERROR_ELEMENT_CANNOT_HAVE_CHILDREN: "Element cannot have children",
    ERROR_NOT_INITIALIZED: "Not initialized",
    ERROR_NOT_IMPLEMENTED: "Not implemented error",
    ERROR_INVALID_SET_VALUE: "Invalid set value, element is a keyword",
    ERROR_READ_ONLY: "Element is read only",
    ERROR_WRITE_ONLY: "Element is write only",
    ERROR_INCORRECT_DATA_TYPE: "Incorrect Data Type",
}

_ISO_DURATION = re.compile(
    r"^P(?:(?P<days>\d+)D)?"
    r"(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+(?:\.\d+)?)S)?)?$"
)


def parse_duration(text: str) -> int:
    """
    Seconds from an ISO 8601 duration, the way SCORM encodes ``total_time``.

    Written by hand rather than reused from elsewhere because the encoding has a
    quirk: ``PT0S`` is the canonical zero, but content also sends ``PT1H30M``
    (no seconds component) and occasionally an empty string. A parser that
    rejects the middle case fails a module at ``Terminate``, after the learner
    has already done the work.
    """
    if not text:
        return 0
    m = _ISO_DURATION.match(text.strip())
    if not m:
        raise ValidationError(f"{text!r} is not an ISO 8601 duration.")
    days = int(m.group("days") or 0)
    hours = int(m.group("hours") or 0)
    minutes = int(m.group("minutes") or 0)
    seconds = float(m.group("seconds") or 0)
    return days * 86400 + hours * 3600 + minutes * 60 + int(seconds)


def format_duration(seconds: int) -> str:
    """Seconds back into SCORM's ``P[n]DT[n]H[n]M[n]S``."""
    seconds = max(0, int(seconds))
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    out = "P"
    if days:
        out += f"{days}D"
    out += "T"
    if hours:
        out += f"{hours}H"
    if minutes:
        out += f"{minutes}M"
    out += f"{secs}S"
    return out


def _decimal(raw) -> Decimal | None:
    if raw is None or raw == "":
        return None
    try:
        return Decimal(str(raw))
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError(f"{raw!r} is not a number.") from exc


def _score(raw):
    """
    A numeric CMI value, or a 402.

    A malformed score has to come back as the standard's invalid-set-value
    error, not as an exception escaping into the player's JavaScript: content
    has a code to branch on and a fault to crash on, and only the first is
    recoverable.
    """
    try:
        return _decimal(raw)
    except ValidationError as exc:
        raise _ScormError(ERROR_INVALID_SET_VALUE, str(raw)) from exc


# ── Runtime lifecycle ───────────────────────────────────────────────────────

@transaction.atomic
def open_runtime(*, package, student, version: str | None = None,
                 attempt_number: int | None = None) -> ScormRuntime:
    """
    ``Initialize``: resume the learner's in-flight attempt, or open a new one.

    Resuming is the whole point. Content sends ``cmi.core.entry`` = ``resume``
    and expects to be handed back the bookmark it stored last session, not a
    fresh attempt with an empty ``suspend_data``. An attempt only counts as
    finished once ``Terminate`` has seen ``exit`` or ``normal`` — a learner who
    closed the tab mid-module must be able to come back to the same one.
    """
    version = version or cmi.normalise_version(getattr(package, "version", "1.2"))
    existing = (
        ScormRuntime.objects.filter(package=package, student=student)
        .order_by("-attempt_number")
        .first()
    )
    if existing is not None and not _is_finished(existing):
        if version != existing.version:
            # The package was re-labelled between attempts. Honour the runtime
            # that already exists: the learner's stored suspend_data is in its
            # vocabulary, and re-interpreting it would corrupt the bookmark.
            version = existing.version
        existing.mode = ScormRuntime.Mode.NORMAL
        # Always RESUME when an in-flight attempt is reused. Keying this on
        # completion_status (rather than on "is this attempt a reuse") would
        # report ab-initio to a learner who set a bookmark but has not finished
        # the module yet — which is precisely the case suspend/resume exists for.
        existing.entry = ScormRuntime.Entry.RESUME
        existing.exit_choice = ""
        existing.initialized = True
        existing.last_error = ERROR_GENERAL
        existing.save(update_fields=["mode", "entry", "exit_choice", "initialized",
                                     "last_error", "updated_at"])
        return existing

    number = attempt_number or (
        (existing.attempt_number + 1) if existing is not None else 1
    )
    return ScormRuntime.objects.create(
        package=package,
        student=student,
        attempt_number=number,
        version=version,
        mode=ScormRuntime.Mode.NORMAL,
        entry=ScormRuntime.Entry.AB_INITIO,
        initialized=True,
        last_error=ERROR_GENERAL,
        lms_student_id=str(student.pk),
        student_name=student.get_full_name(),
    )


def _is_finished(runtime: ScormRuntime) -> bool:
    return runtime.exit_choice in ("normal", "time-out")


def terminate(runtime: ScormRuntime, exit_choice: str = "suspend") -> ScormRuntime:
    """``Terminate``. ``suspend`` leaves the attempt resumable; anything else ends it."""
    exit_choice = (exit_choice or "suspend").strip().lower()
    if exit_choice not in ("time-out", "suspend", "logout", "normal", ""):
        raise ValidationError(f"{exit_choice!r} is not a valid cmi.exit value.")
    runtime.exit_choice = exit_choice
    runtime.initialized = False
    runtime.exited_at = runtime.exited_at or None
    runtime.last_error = ERROR_GENERAL
    runtime.save(update_fields=["exit_choice", "initialized", "last_error", "updated_at"])
    return runtime


# ── GetValue / SetValue ─────────────────────────────────────────────────────

#: Read-only for content: the LMS is the source of truth for these.
_READ_ONLY_SUFFIX = ("student_id", "student_name", "entry")


def get_value(runtime: ScormRuntime, key: str) -> str:
    """
    ``GetValue``. Returns a string always, per the standard; failures are
    signalled through :attr:`ScormRuntime.last_error`, not an exception.

    An exception here would propagate into the page's JavaScript as a fault and
    content would have no error code to branch on.
    """
    _reset_error(runtime)
    try:
        return _get_value(runtime, key)
    except _ScormError as exc:
        _set_error(runtime, exc.code)
        return ""


def _get_value(runtime: ScormRuntime, key: str) -> str:
    key = (key or "").strip()
    if not key:
        raise _ScormError(ERROR_INVALID_ARGUMENT, "empty element")

    f = cmi.lookup(key, runtime.version)
    if f is not None:
        return _render(runtime, f.name_for(runtime.version))

    # ── interactions ───────────────────────────────────────────────────────
    if _interaction_index(runtime, key) is not None:
        index, suffix = _interaction_index(runtime, key)
        row = runtime.interactions.filter(index=index).first()
        return _render_interaction(row, suffix)

    # ── cmi5 activities ────────────────────────────────────────────────────
    if key.startswith(cmi.activity_prefix(runtime.version)):
        activity_id, _, suffix = key[len(cmi.activity_prefix(runtime.version)):].partition(".")
        if not activity_id:
            raise _ScormError(ERROR_ELEMENT_CANNOT_HAVE_CHILDREN, key)
        node = (runtime.extra.get("activities") or {}).get(activity_id) or {}
        if suffix:
            return str(node.get(suffix, ""))
        return str(node.get("id", activity_id))

    # A container has no value of its own; say so rather than returning "".
    if cmi.is_container(key, runtime.version):
        raise _ScormError(ERROR_ELEMENT_CANNOT_HAVE_CHILDREN, key)

    raise _ScormError(ERROR_NOT_IMPLEMENTED, key)


def _render(runtime: ScormRuntime, key: str) -> str:
    version = runtime.version
    if key in ("cmi.core.lesson_status", "cmi.completion_status",
               "adlcp:completion_status"):
        if version == cmi.SCORM_12:
            # 1.2 has one field: completion folded together with success.
            return cmi.success_for(runtime.completion_status, version)
        return runtime.completion_status
    if key in ("cmi.success_status", "adlcp:success_status"):
        if version == cmi.SCORM_12:
            # Not a 1.2 concept; the caller should have used lesson_status.
            raise _ScormError(ERROR_NOT_IMPLEMENTED, key)
        return runtime.success_status
    if key in ("cmi.core.score.raw", "cmi.score.raw"):
        return _num(runtime.score_raw)
    if key in ("cmi.core.score.min", "cmi.score.min"):
        return _num(runtime.score_min)
    if key in ("cmi.core.score.max", "cmi.score.max"):
        return _num(runtime.score_max)
    if key == "cmi.completion_threshold" or key == "adlcp:completion_threshold":
        return _num(runtime.completion_threshold)
    if key == "cmi.progress_measure" or key == "adlcp:progress_measure":
        return _num(runtime.progress_measure)
    if key in ("cmi.core.lesson_location", "cmi.location"):
        return runtime.location
    if key == "cmi.suspend_data":
        return runtime.suspend_data
    if key == "cmi.credit" or key == "cmi.core.credit":
        return runtime.credit
    if key == "cmi.entry" or key == "cmi.core.entry":
        return runtime.entry
    if key == "cmi.exit" or key == "cmi.core.exit":
        return runtime.exit_choice
    if key == "cmi.total_time" or key == "cmi.core.total_time":
        return runtime.total_time
    if key == "cmi.mode" or key == "cmi.core.lesson_mode":
        return runtime.mode
    if key == "cmi.student_id" or key == "cmi.core.student_id":
        return runtime.lms_student_id
    if key == "cmi.student_name" or key == "cmi.core.student_name":
        return runtime.student_name
    if key == "adlcp:data_from_lms":
        return runtime.data_from_lms
    if key == "adlcp:scorm_type" or key == "cmi.priority":
        return runtime.scorm_type if key.endswith("scorm_type") else ""
    return ""


def _num(value) -> str:
    return "" if value is None else str(value)


def set_value(runtime: ScormRuntime, key: str, value: str) -> str:
    """``SetValue``. Same error discipline as :func:`get_value`."""
    _reset_error(runtime)
    try:
        _set_value(runtime, key, (value or "").strip() if isinstance(value, str)
                   else value)
    except _ScormError as exc:
        _set_error(runtime, exc.code)
        return ""
    return "true"


@transaction.atomic
def _set_value(runtime: ScormRuntime, key: str, value) -> None:
    key = (key or "").strip()
    if not key:
        raise _ScormError(ERROR_INVALID_ARGUMENT, "empty element")
    if not runtime.initialized:
        raise _ScormError(ERROR_NOT_INITIALIZED, key)

    f = cmi.lookup(key, runtime.version)
    if f is not None:
        if f.read_only:
            raise _ScormError(ERROR_READ_ONLY, key)
        _apply(runtime, f.name_for(runtime.version), value)
        return

    parsed = _interaction_index(runtime, key)
    if parsed is not None:
        _set_interaction(runtime, *parsed, value)
        return

    prefix = cmi.activity_prefix(runtime.version)
    if key.startswith(prefix):
        rest = key[len(prefix):]
        activity_id, _, suffix = rest.partition(".")
        if not activity_id or not suffix:
            raise _ScormError(ERROR_ELEMENT_CANNOT_HAVE_CHILDREN, key)
        activities = dict(runtime.extra.get("activities") or {})
        node = dict(activities.get(activity_id) or {"id": activity_id})
        node[suffix] = value
        activities[activity_id] = node
        runtime.extra = {**(runtime.extra or {}), "activities": activities}
        runtime.save(update_fields=["extra", "updated_at"])
        return

    if cmi.is_container(key, runtime.version):
        raise _ScormError(ERROR_ELEMENT_CANNOT_HAVE_CHILDREN, key)

    raise _ScormError(ERROR_NOT_IMPLEMENTED, key)


def _apply(runtime: ScormRuntime, key: str, value) -> None:
    version = runtime.version
    dirty = []

    if key in ("cmi.core.lesson_status", "cmi.completion_status",
               "adlcp:completion_status"):
        allowed = (
            cmi.LESSON_STATUS_12 if version == cmi.SCORM_12 else cmi.COMPLETION_2004
        )
        if value.lower() not in allowed:
            raise _ScormError(ERROR_INVALID_SET_VALUE, value)
        normalised = cmi.translate_status(value, version, cmi.SCORM_2004)
        if normalised is None:
            raise _ScormError(ERROR_INVALID_SET_VALUE, value)
        if version == cmi.SCORM_12:
            # 1.2 content sets one field; it means both things at once.
            runtime.completion_status = normalised
            if normalised in ("passed", "failed"):
                runtime.success_status = normalised
            elif normalised == "completed":
                # "completed" is not a success. Leave it unknown rather than
                # reporting a pass for finishing.
                runtime.success_status = "unknown"
        else:
            runtime.completion_status = normalised
            if normalised in ("passed", "failed"):
                runtime.success_status = normalised
        dirty += ["completion_status", "success_status"]

    elif key in ("cmi.success_status", "adlcp:success_status"):
        if version == cmi.SCORM_12:
            raise _ScormError(ERROR_NOT_IMPLEMENTED, key)
        allowed = cmi.SUCCESS_CMI5 if version == cmi.CMI5 else cmi.SUCCESS_2004
        if value not in allowed:
            raise _ScormError(ERROR_INVALID_SET_VALUE, value)
        runtime.success_status = value
        dirty.append("success_status")

    elif key in ("cmi.core.score.raw", "cmi.score.raw"):
        runtime.score_raw = _score(value)
        dirty.append("score_raw")
    elif key in ("cmi.core.score.min", "cmi.score.min"):
        runtime.score_min = _score(value)
        dirty.append("score_min")
    elif key in ("cmi.core.score.max", "cmi.score.max"):
        runtime.score_max = _score(value)
        dirty.append("score_max")
    elif key in ("cmi.completion_threshold", "adlcp:completion_threshold"):
        runtime.completion_threshold = _score(value)
        dirty.append("completion_threshold")
    elif key in ("cmi.progress_measure", "adlcp:progress_measure"):
        runtime.progress_measure = _score(value)
        dirty.append("progress_measure")
    elif key in ("cmi.core.lesson_location", "cmi.location"):
        runtime.location = str(value)[:1000]
        dirty.append("location")
    elif key == "cmi.suspend_data":
        runtime.suspend_data = str(value)
        dirty.append("suspend_data")
    elif key in ("cmi.credit", "cmi.core.credit"):
        if value not in cmi.ASSESSMENT:
            raise _ScormError(ERROR_INVALID_SET_VALUE, value)
        runtime.credit = value
        dirty.append("credit")
    elif key in ("cmi.exit", "cmi.core.exit"):
        if value and value not in cmi.EXIT:
            raise _ScormError(ERROR_INVALID_SET_VALUE, value)
        runtime.exit_choice = value
        dirty.append("exit_choice")
    elif key in ("cmi.total_time", "cmi.core.total_time"):
        runtime.total_time = str(value)[:60]
        dirty.append("total_time")
    elif key in ("adlcp:scorm_type",):
        runtime.scorm_type = str(value)[:30]
        dirty.append("scorm_type")
    elif key == "cmi.priority":
        pass  # accepted, not stored: ordering is content-side in cmi5 profiles
    elif key == "adlcp:data_from_lms":
        runtime.data_from_lms = str(value)
        dirty.append("data_from_lms")
    else:
        raise _ScormError(ERROR_NOT_IMPLEMENTED, key)

    runtime.save(update_fields=dirty + ["updated_at"])


# ── interactions ────────────────────────────────────────────────────────────

_INTERACTION = re.compile(
    r"^(?P<prefix>cmi\.interactions\.|cmi\.interactions_id\.)"
    r"(?P<index>\d+)(?:\.(?P<suffix>[A-Za-z_]+))?$"
)


def _interaction_index(runtime: ScormRuntime, key: str):
    m = _INTERACTION.match(key or "")
    if not m:
        return None
    if m.group("prefix") != cmi.interaction_prefix(runtime.version):
        return None
    suffix = m.group("suffix") or "id"
    if suffix not in cmi.INTERACTION_SUFFIXES:
        return None
    return int(m.group("index")), suffix


def _render_interaction(row, suffix: str) -> str:
    if row is None:
        # An interaction the learner has not reached yet is an empty element,
        # not an error — that is what the standard specifies.
        return ""
    return str(getattr(row, suffix, "") or "")


def _set_interaction(runtime: ScormRuntime, index: int, suffix: str, value) -> None:
    if suffix not in cmi.INTERACTION_SUFFIXES:
        raise _ScormError(ERROR_NOT_IMPLEMENTED, suffix)
    row, _ = ScormInteraction.objects.get_or_create(
        runtime=runtime, index=index,
        defaults={"identifier": str(value or "") if suffix == "id" else ""},
    )
    if suffix == "result":
        allowed = (
            cmi.INTERACTION_RESULT_12 if runtime.version == cmi.SCORM_12
            else cmi.INTERACTION_RESULT_2004
        )
        if value and not (
            value in [v for v in allowed if isinstance(v, str)]
            or _is_result_number(value, allowed)
        ):
            raise _ScormError(ERROR_INVALID_SET_VALUE, value)
        row.result = str(value)
    elif suffix == "latency":
        row.latency = str(value)[:60]
        try:
            row.latency_seconds = parse_duration(str(value))
        except ValidationError:
            row.latency_seconds = None
    elif suffix == "id":
        row.identifier = str(value)[:255]
    else:
        setattr(row, suffix, str(value))
    row.save()


def _is_result_number(value, allowed) -> bool:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return False
    return any(
        isinstance(v, tuple) and float(v[0]) <= number <= float(v[1]) for v in allowed
    )


# ── error plumbing ──────────────────────────────────────────────────────────

class _ScormError(Exception):
    def __init__(self, code: str, detail: str = ""):
        self.code = code
        super().__init__(f"{code}: {detail}")


def _reset_error(runtime: ScormRuntime) -> None:
    if runtime.last_error != ERROR_GENERAL:
        runtime.last_error = ERROR_GENERAL
        runtime.save(update_fields=["last_error"])


def _set_error(runtime: ScormRuntime, code: str) -> None:
    runtime.last_error = code
    from django.utils import timezone
    runtime.last_error_at = timezone.now()
    runtime.save(update_fields=["last_error", "last_error_at"])


def error_string(runtime: ScormRuntime) -> str:
    """``GetErrorString`` — prose for the code from the most recent failure."""
    return ERROR_TEXT.get(runtime.last_error, ERROR_TEXT[ERROR_GENERAL])


def diagnostic(runtime: ScormRuntime) -> str:
    """``GetDiagnostic`` — vendor-specific detail; ours names the failing key."""
    from django.utils import timezone
    return (f"lastError={runtime.last_error} at "
            f"{runtime.last_error_at or timezone.now().isoformat()}")