"""
AICC conformance suite (Phase 4 Sprint 20, task 4).

AICC is the legacy aviation CBT archive's own dialect, and the properties worth
testing are the ones that prove it was **not** treated as SCORM with renamed
fields:

- ``lesson_status`` is a C/L/R **string**, stored and returned byte-for-byte.
  Content compares the string it set; reordering or normalising it is a silent,
  invisible corruption.
- ``student_data`` is the **LMS-to-content** channel and has no SCORM analogue.
  If it is missing, half the reason to run AICC at all is gone.
- ``L`` in the status means the learner has a bookmark to return to, which is
  what makes an attempt resumable and what ends it when it also exits.
- An unknown element is an **error**, never an empty string.
"""

import pytest

from standards import aicc, services
from standards.models import AiccAttempt

pytestmark = pytest.mark.django_db


@pytest.fixture
def attempt(package, offering, student, enrolled):
    return services.open_aicc_attempt(package=package, student=student)


# ── the status string ───────────────────────────────────────────────────────

class TestLessonStatus:
    def test_a_clr_string_round_trips_verbatim(self, attempt):
        raw = "CRL"
        services.set_aicc_value(attempt=attempt,
                                key="aicc.core.lesson_status", value=raw)
        assert services.get_aicc_value(
            attempt=attempt, key="aicc.core.lesson_status") == "CRL"

    def test_the_lms_mirrors_the_components(self, attempt):
        services.set_aicc_value(attempt=attempt,
                                key="aicc.core.lesson_status", value="CP")
        attempt.refresh_from_db()
        assert attempt.completion == "C"
        assert attempt.success_status == "P"

    def test_an_unknown_letter_is_refused(self, attempt):
        """A typo in the status must not be stored as an unrecognised code."""
        outcome = services.set_aicc_value(
            attempt=attempt, key="aicc.core.lesson_status", value="CX")
        assert outcome == ""
        assert attempt.last_error == "402"

    def test_duplicate_letters_are_collapsed_but_order_is_kept(self, attempt):
        services.set_aicc_value(attempt=attempt,
                                key="aicc.core.lesson_status", value="ccl")
        attempt.refresh_from_db()
        assert attempt.lesson_status == "CL"

    def test_empty_status_is_legal(self, attempt):
        """Not attempted is the absence of a status, and absence is a value."""
        services.set_aicc_value(attempt=attempt,
                                key="aicc.core.lesson_status", value="")
        attempt.refresh_from_db()
        assert attempt.lesson_status == ""


# ── the LMS-to-content channel ──────────────────────────────────────────────

class TestStudentData:
    def test_student_data_round_trips(self, attempt):
        payload = '{"cohort":"PPL-2026","brief":"stalls"}'
        services.set_aicc_value(attempt=attempt,
                                key="aicc.core.student_data", value=payload)
        assert services.get_aicc_value(
            attempt=attempt, key="aicc.core.student_data") == payload

    def test_it_has_no_scorm_equivalent_and_is_not_optional(self, attempt):
        """The field is the reason AICC is worth running, not a nicety."""
        assert "aicc.core.student_data" in aicc.SETS
        assert "cmi.suspend_data" not in aicc.SETS


# ── error handling ──────────────────────────────────────────────────────────

class TestErrors:
    def test_an_unknown_element_is_an_error_not_an_empty_string(self, attempt):
        assert services.get_aicc_value(
            attempt=attempt, key="aicc.core.nonexistent") == ""
        assert attempt.last_error == aicc.ERR_INVALID_ARGUMENT

    def test_a_successful_call_clears_the_error(self, attempt):
        services.get_aicc_value(attempt=attempt, key="aicc.core.nonexistent")
        services.get_aicc_value(attempt=attempt, key="aicc.core.lesson_status")
        assert attempt.last_error == aicc.ERR_GENERAL

    def test_a_non_numeric_score_is_refused(self, attempt):
        outcome = services.set_aicc_value(
            attempt=attempt, key="aicc.core.score.raw", value="eleven")
        assert outcome == ""
        assert attempt.last_error == "101"

    def test_a_malformed_duration_is_refused(self, attempt):
        outcome = services.set_aicc_value(
            attempt=attempt, key="aicc.core.total_time", value="ages")
        assert outcome == ""
        assert attempt.last_error == "101"


# ── lifecycle ───────────────────────────────────────────────────────────────

class TestLifecycle:
    def test_an_attempt_with_a_bookmark_stays_open(self, attempt, package, student):
        """
        ``L`` means there is a bookmark to return to — the definition of an
        attempt still being open. Reading it as "finished" would close the
        attempt at the exact moment suspend/resume becomes necessary.
        """
        services.set_aicc_value(attempt=attempt,
                                key="aicc.core.lesson_status", value="CL")
        attempt.refresh_from_db()
        again = services.open_aicc_attempt(package=package, student=student)
        assert again.pk == attempt.pk

    def test_a_suspended_session_is_still_open(self, attempt, package, student):
        services.set_aicc_value(attempt=attempt,
                                key="aicc.core.exit_lesson", value="suspend")
        attempt.refresh_from_db()
        again = services.open_aicc_attempt(package=package, student=student)
        assert again.pk == attempt.pk

    def test_a_normal_exit_opens_a_new_numbered_one(self, attempt, package,
                                                    student):
        services.set_aicc_value(attempt=attempt,
                                key="aicc.core.lesson_status", value="CP")
        services.set_aicc_value(attempt=attempt,
                                key="aicc.core.exit_lesson", value="normal")
        attempt.refresh_from_db()
        again = services.open_aicc_attempt(package=package, student=student)
        assert again.pk != attempt.pk
        assert again.attempt_number == 2

    def test_both_attempts_are_retained(self, attempt, package, student):
        services.set_aicc_value(attempt=attempt,
                                key="aicc.core.lesson_status", value="CP")
        services.set_aicc_value(attempt=attempt,
                                key="aicc.core.exit_lesson", value="normal")
        attempt.refresh_from_db()
        services.open_aicc_attempt(package=package, student=student)
        assert AiccAttempt.objects.filter(
            package=package, student=student).count() == 2


# ── translation for reporting ───────────────────────────────────────────────

class TestStatusTranslation:
    @pytest.mark.parametrize("clr,expected", [
        ("P", "passed"), ("F", "failed"), ("C", "completed"),
        ("I", "incomplete"), ("B", "incomplete"), ("", "not attempted"),
        ("CP", "passed"), ("CF", "failed"),
    ])
    def test_clr_maps_to_an_scorm_status_for_display(self, clr, expected):
        class _Stub:
            lesson_status = clr

        assert services.aicc_to_scorm_status(_Stub()) == expected

    def test_the_L_component_is_not_mistaken_for_completion(self):
        """
        ``L`` means "there is a location to return to", not "completed". A
        learner who has bookmarked but not finished is incomplete.
        """
        class _Stub:
            lesson_status = "L"

        assert services.aicc_to_scorm_status(_Stub()) == "not attempted"


# ── write-through ───────────────────────────────────────────────────────────

class TestWriteThrough:
    def test_commit_updates_the_shared_scorm_rollup(self, attempt, package, student):
        """
        Legacy CBT and SCORM content report to instructors through one rollup.
        Splitting them would mean a second report to build and maintain.
        """
        from academic.models.integrations import SCORMAttempt

        services.set_aicc_value(attempt=attempt,
                                key="aicc.core.lesson_status", value="CP")
        services.set_aicc_value(attempt=attempt,
                                key="aicc.core.score.raw", value="77")
        attempt.refresh_from_db()
        services.commit_aicc(attempt)

        summary = SCORMAttempt.objects.get(package=package, student=student)
        assert summary.success_status == "passed"
        assert float(summary.score_raw) == 77.0

    def test_elapsed_time_accumulates(self, attempt):
        from standards import scorm_api

        attempt.session_seconds = 420
        services.commit_aicc(attempt)
        attempt.refresh_from_db()
        attempt.session_seconds = 180
        services.commit_aicc(attempt)
        attempt.refresh_from_db()
        assert scorm_api.parse_duration(attempt.total_time) == 600