"""
The AICC data model (Phase 4 Sprint 20, task 1, third item).

AICC is the standard that predates SCORM and the one this tenant's legacy
aviation CBT archive actually speaks. It is routinely described as "SCORM 1.2
before it was finished", which is exactly why treating it as SCORM breaks it.

The differences that matter:

* ``aicc.core.lesson_status`` is a **C/L/R string**, not an enumeration.
  ``C`` (completion), ``L`` (location — the learner has a bookmark to return
  to), ``S`` (success), ``R`` (retaken). Content sets and reads it *literally*,
  comparing the string, so it is stored verbatim and never normalised.
* ``aicc.core.student_data`` is the **LMS-to-content channel**: the LMS sets
  it, the content reads it. This has no SCORM equivalent at all, and it is why
  "just map AICC onto SCORM" cannot be made to work.
* There is no score *scale*. AICC declares ``aicc.core.score.raw`` against an
  implicit 0–100, with no min/max — a module authored against a 10-point scale
  reports its 10 and every consumer has to guess.
* ``aicc.core.exit_lesson`` ends an attempt when it contains ``L``, because
  ``L`` means "there is a place to come back to".

AICC's error codes are a separate vocabulary from SCORM's, so a content package
cannot share a handler between the two even where the field names look
familiar. :data:`SETS` and :data:`GETS` are therefore explicit rather than
generated from the CMI registry, and the codes raised here are AICC's own.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError

#: The letters a ``lesson_status`` may legally contain.
#:
#: ``C`` completion, ``L`` a bookmark to return to, ``P`` passed, ``F`` failed,
#: ``S`` the generic success indicator, ``B`` browsed, ``R`` reserved. Getting
#: this list wrong is not a cosmetic slip: ``P`` and ``F`` are how *any* passing
#: AICC module reports its result, so omitting them makes every scored module
#: fail to set its status at all — which is what happened the first time.
VALID_STATUS_LETTERS = ("C", "L", "P", "F", "S", "B", "R")

#: Success letters, most specific first. ``P``/``F`` are explicit outcomes and
#: win over the generic ``S``.
SUCCESS_LETTERS = ("P", "F", "S")


class AiccVocabularyError(ValidationError):
    """
    The value is outside a field's permitted vocabulary.

    Its own class rather than a ``ValidationError`` so the service layer can map
    it to AICC's invalid-set-value code without substring-matching the message —
    a check that silently reclassifies every error the day a message is reworded.
    """

#: Codes. AICC 101 is "invalid argument" as in SCORM, but its 401-equivalent
#: does not exist: AICC's answer to an unknown element is 101.
ERR_GENERAL = "0"
ERR_INVALID_ARGUMENT = "101"
ERR_INVALID_SET = "402"
ERR_ELEMENT_CANNOT_HAVE_CHILDREN = "201"


def validate_status(value: str) -> str:
    """
    A lesson_status string, upper-cased and validated.

    Order is preserved as given rather than sorted, because content compares
    the string it set against what it reads back; reordering it would be a
    silent, invisible corruption. Duplicates are dropped.
    """
    raw = (value or "").strip().upper()
    seen = set()
    out = []
    for letter in raw:
        if letter not in VALID_STATUS_LETTERS:
            raise AiccVocabularyError(
                f"{letter!r} is not an AICC status letter "
                f"(one of {''.join(VALID_STATUS_LETTERS)})."
            )
        if letter in seen:
            continue
        seen.add(letter)
        out.append(letter)
    return "".join(out)


def split_status(value: str) -> dict:
    """
    The parsed components, keyed by **model column name** so the caller can
    ``setattr`` straight onto the row.

    Keyed this way rather than by letter because the columns are named for what
    they mean (``location_status``, not ``L``) and a mapping that returned the
    letter would silently ``setattr`` a stray attribute that Django never saves.
    """
    raw = (value or "").strip().upper()
    success = next((letter for letter in SUCCESS_LETTERS if letter in raw), "")
    return {
        "completion": "C" if "C" in raw else "",
        "location_status": "L" if "L" in raw else "",
        "success_status": success,
    }


def _decimal(raw) -> Decimal | None:
    if raw is None or raw == "":
        return None
    try:
        return Decimal(str(raw))
    except (InvalidOperation, ValueError) as exc:
        # A malformed number is an invalid *argument* rather than an
        # out-of-vocabulary value, so it maps to AICC's 101 rather than 402.
        raise ValidationError(f"{raw!r} is not a number.") from exc


# ── setters ─────────────────────────────────────────────────────────────────

def _set_lesson_status(attempt, value: str) -> None:
    attempt.lesson_status = validate_status(value)
    for column, letter in split_status(attempt.lesson_status).items():
        setattr(attempt, column, letter)


def _set_student_data(attempt, value: str) -> None:
    attempt.student_data = str(value)


def _set_score(attempt, value: str) -> None:
    attempt.score_raw = _decimal(value)


def _set_location(attempt, value: str) -> None:
    attempt.lesson_location = str(value)[:1000]


def _set_exit(attempt, value: str) -> None:
    value = (value or "").strip().lower()
    if value and value not in ("time-out", "suspend", "logout", "normal", ""):
        raise AiccVocabularyError(
            f"{value!r} is not a valid aicc.core.exit_lesson value.")
    attempt.exit_lesson = value


def _set_total_time(attempt, value: str) -> None:
    from standards import scorm_api
    # Parsed, not merely stored: AICC's duration encoding is ISO 8601, the
    # same as SCORM's, so one parser serves both and a malformed value is
    # caught here rather than at the instructor's rollup a week later.
    scorm_api.parse_duration(str(value))
    attempt.total_time = str(value)[:60]


# ── getters ─────────────────────────────────────────────────────────────────

def _get_lesson_status(attempt) -> str:
    return attempt.lesson_status


def _get_student_data(attempt) -> str:
    return attempt.student_data


def _get_score(attempt) -> str:
    return "" if attempt.score_raw is None else str(attempt.score_raw)


def _get_location(attempt) -> str:
    return attempt.lesson_location


def _get_exit(attempt) -> str:
    return attempt.exit_lesson


def _get_total_time(attempt) -> str:
    return attempt.total_time


#: key -> callable. Unknown keys are an error (101), never an empty string.
SETS = {
    "aicc.core.lesson_status": _set_lesson_status,
    "aicc.core.student_data": _set_student_data,
    "aicc.core.score.raw": _set_score,
    "aicc.core.lesson_location": _set_location,
    "aicc.core.exit_lesson": _set_exit,
    "aicc.core.total_time": _set_total_time,
    "aicc.core.credit": _set_student_data,   # credit is advisory; store, ignore
}

GETS = {
    "aicc.core.lesson_status": _get_lesson_status,
    "aicc.core.student_data": _get_student_data,
    "aicc.core.score.raw": _get_score,
    "aicc.core.lesson_location": _get_location,
    "aicc.core.exit_lesson": _get_exit,
    "aicc.core.total_time": _get_total_time,
    "aicc.core.credit": lambda a: "credit",
}


def supports_element(key: str) -> bool:
    return key in SETS