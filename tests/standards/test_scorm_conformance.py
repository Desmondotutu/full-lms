"""
SCORM 1.2 / 2004 conformance suite (Phase 4 Sprint 20, task 4).

The properties a conformant LMS has and a plausible one usually lacks. Each
test names the behaviour, because "SCORM works" is not a testable claim and
"GetValue on a key the content's version does not have returns 401 rather than
an empty string" is.

The three that matter most, and are the ones implementations get wrong:

- **Unknown key ⇒ 401, not "".** Returning "" is how an LMS looks conformant
  while dropping the bookmark content depends on.
- **A read-only element ⇒ 403 on write.** ``cmi.core.entry`` is LMS-owned;
  content that sets it is buggy, and silently accepting corrupts the next
  resume.
- **total_time accumulates.** Content reports *session* time. A learner who
  takes three sittings must not end up with only the last one, or the
  completion-time estimate the instructor reads is wrong by two thirds.
"""

import pytest
from django.core.exceptions import ValidationError

from standards import cmi, scorm_api
from standards.models import ScormRuntime

pytestmark = pytest.mark.django_db


@pytest.fixture
def runtime12(package, enrolled, student):
    return scorm_api.open_runtime(
        package=package, student=student, version=cmi.SCORM_12)


@pytest.fixture
def runtime2004(package_2004, offering, student, enrolled):
    # `enrolled` is requested for its side effect and ignored: the same student
    # and offering as `runtime12`, and enrolment is unique on that pair.
    return scorm_api.open_runtime(
        package=package_2004, student=student, version=cmi.SCORM_2004)


# ── the data model registry ─────────────────────────────────────────────────

class TestDataModel:
    def test_each_field_exists_only_in_the_versions_that_declare_it(self):
        assert cmi.lookup("cmi.core.lesson_status", cmi.SCORM_12) is not None
        assert cmi.lookup("cmi.completion_status", cmi.SCORM_2004) is not None
        # progress_measure is 2004/cmi5, never 1.2
        assert cmi.lookup("cmi.progress_measure", cmi.SCORM_12) is None
        assert cmi.lookup("cmi.progress_measure", cmi.SCORM_2004) is not None
        assert cmi.lookup("adlcp:completion_status", cmi.CMI5) is not None
        assert cmi.lookup("adlcp:completion_status", cmi.SCORM_12) is None

    def test_a_1_2_package_cannot_set_a_2004_only_key(self, runtime12):
        scorm_api.set_value(runtime12, "cmi.progress_measure", "0.5")
        assert runtime12.last_error == scorm_api.ERROR_NOT_IMPLEMENTED

    def test_the_same_concept_has_three_names(self):
        lesson = cmi.lookup("cmi.core.lesson_status", cmi.SCORM_12)
        completion = cmi.lookup("cmi.completion_status", cmi.SCORM_2004)
        cmi5 = cmi.lookup("adlcp:completion_status", cmi.CMI5)
        assert lesson is completion is cmi5


# ── GetValue ────────────────────────────────────────────────────────────────

class TestGetValue:
    def test_reads_the_lesson_status_under_each_versions_own_name(self, runtime12,
                                                                  runtime2004):
        scorm_api.set_value(runtime12, "cmi.core.lesson_status", "completed")
        scorm_api.set_value(runtime2004, "cmi.completion_status", "completed")
        assert scorm_api.get_value(runtime12, "cmi.core.lesson_status") == "completed"
        assert scorm_api.get_value(runtime2004, "cmi.completion_status") == "completed"

    def test_an_unknown_element_is_401_not_an_empty_string(self, runtime2004):
        value = scorm_api.get_value(runtime2004, "cmi.nonsense.value")
        assert value == ""
        assert runtime2004.last_error == scorm_api.ERROR_NOT_IMPLEMENTED

    def test_a_1_2_learner_asking_for_success_status_is_401(self, runtime12):
        """1.2 has no success_status — it is folded into lesson_status."""
        scorm_api.get_value(runtime12, "cmi.success_status")
        assert runtime12.last_error == scorm_api.ERROR_NOT_IMPLEMENTED

    def test_an_empty_element_is_an_invalid_argument(self, runtime2004):
        scorm_api.get_value(runtime2004, "")
        assert runtime2004.last_error == scorm_api.ERROR_INVALID_ARGUMENT

    def test_a_container_has_no_value_of_its_own(self, runtime12, runtime2004):
        """
        201, not 401 and not "".

        1.2 nests under ``cmi.core.*`` and 2004 flattened it to ``cmi.*``, so
        each version has a different container — which is the reason the check
        cannot simply be "is the parent a namespace".
        """
        scorm_api.get_value(runtime12, "cmi.core")
        assert runtime12.last_error == scorm_api.ERROR_ELEMENT_CANNOT_HAVE_CHILDREN

        scorm_api.get_value(runtime2004, "cmi")
        assert runtime2004.last_error == scorm_api.ERROR_ELEMENT_CANNOT_HAVE_CHILDREN

        # ...and the other version's container genuinely does not exist here.
        scorm_api.get_value(runtime2004, "cmi.core")
        assert runtime2004.last_error == scorm_api.ERROR_NOT_IMPLEMENTED

    def test_suspend_data_round_trips_exactly(self, runtime2004):
        payload = '{"bookmark":"approach","page":7}'
        scorm_api.set_value(runtime2004, "cmi.suspend_data", payload)
        assert scorm_api.get_value(runtime2004, "cmi.suspend_data") == payload

    def test_the_error_code_persists_until_the_next_call(self, runtime2004):
        """GetLastError is read *after* the failing call, so it must survive."""
        scorm_api.get_value(runtime2004, "cmi.nonsense")
        assert runtime2004.last_error == "401"
        assert scorm_api.error_string(runtime2004) == "Not implemented error"
        scorm_api.get_value(runtime2004, "cmi.completion_status")
        assert runtime2004.last_error == "0"


# ── SetValue ────────────────────────────────────────────────────────────────

class TestSetValue:
    def test_a_read_only_element_is_403(self, runtime2004):
        scorm_api.set_value(runtime2004, "cmi.entry", "resume")
        assert runtime2004.last_error == scorm_api.ERROR_READ_ONLY

    def test_a_value_outside_the_vocabulary_is_402(self, runtime2004):
        scorm_api.set_value(runtime2004, "cmi.completion_status", "sort-of-done")
        assert runtime2004.last_error == scorm_api.ERROR_INVALID_SET_VALUE

    def test_a_non_numeric_score_is_refused(self, runtime2004):
        """
        402, and no exception.

        Content has a code to branch on and a fault to crash on; a malformed
        score must be the recoverable one.
        """
        assert scorm_api.set_value(
            runtime2004, "cmi.score.raw", "not-a-number") == ""
        assert runtime2004.last_error == scorm_api.ERROR_INVALID_SET_VALUE
        assert runtime2004.score_raw is None

    def test_completed_is_not_passed(self, runtime2004):
        """
        The bug that makes an LMS report a pass for finishing a module.

        1.2 collapses the two fields; 2004 splits them. A learner who completes
        without passing is "completed / unknown", never "passed".
        """
        scorm_api.set_value(runtime2004, "cmi.completion_status", "completed")
        assert runtime2004.completion_status == "completed"
        assert runtime2004.success_status == "unknown"

    def test_1_2_folds_success_into_the_one_field(self, runtime12):
        scorm_api.set_value(runtime12, "cmi.core.lesson_status", "passed")
        assert scorm_api.get_value(runtime12, "cmi.core.lesson_status") == "passed"

    def test_set_value_returns_true_on_success(self, runtime2004):
        assert scorm_api.set_value(
            runtime2004, "cmi.completion_status", "completed") == "true"


# ── interactions ────────────────────────────────────────────────────────────

class TestInteractions:
    def test_1_2_uses_the_cmi_interactions_prefix(self, runtime12):
        scorm_api.set_value(runtime12, "cmi.interactions.0.id", "q1")
        scorm_api.set_value(runtime12, "cmi.interactions.0.student_response", "A")
        scorm_api.set_value(runtime12, "cmi.interactions.0.result", "correct")
        assert runtime12.interactions.count() == 1
        assert runtime12.interactions.get().result == "correct"

    def test_2004_uses_the_interactions_id_prefix(self, runtime2004):
        scorm_api.set_value(runtime2004, "cmi.interactions_id.0.id", "q1")
        assert runtime2004.interactions.count() == 1

    def test_the_wrong_prefix_for_the_version_is_401(self, runtime2004):
        scorm_api.set_value(runtime2004, "cmi.interactions.0.id", "q1")
        assert runtime2004.last_error == scorm_api.ERROR_NOT_IMPLEMENTED

    def test_an_unreached_interaction_reads_empty_not_error(self, runtime2004):
        assert scorm_api.get_value(runtime2004, "cmi.interactions_id.9.id") == ""
        assert runtime2004.last_error == "0"

    def test_a_numeric_result_is_accepted(self, runtime2004):
        scorm_api.set_value(runtime2004, "cmi.interactions_id.0.result", "0.5")
        assert runtime2004.interactions.get().result == "0.5"

    def test_latency_parses_to_seconds(self, runtime2004):
        scorm_api.set_value(runtime2004, "cmi.interactions_id.0.latency", "PT1M30S")
        assert runtime2004.interactions.get().latency_seconds == 90


# ── lifecycle ───────────────────────────────────────────────────────────────

class TestLifecycle:
    def test_reinitializing_resumes_rather_than_restarting(self, runtime12):
        scorm_api.set_value(runtime12, "cmi.suspend_data", "halfway")
        scorm_api.terminate(runtime12, "suspend")

        again = scorm_api.open_runtime(package=runtime12.package,
                                       student=runtime12.student)
        assert again.pk == runtime12.pk
        assert again.entry == "resume"
        assert scorm_api.get_value(again, "cmi.suspend_data") == "halfway"

    def test_a_finished_attempt_opens_a_new_one(self, runtime12):
        scorm_api.terminate(runtime12, "normal")
        second = scorm_api.open_runtime(package=runtime12.package,
                                        student=runtime12.student)
        assert second.pk != runtime12.pk
        assert second.attempt_number == 2

    def test_a_reattempt_keeps_the_first_attempts_history(self, runtime12):
        scorm_api.set_value(runtime12, "cmi.core.lesson_status", "failed")
        scorm_api.terminate(runtime12, "normal")
        second = scorm_api.open_runtime(package=runtime12.package,
                                        student=runtime12.student)
        assert ScormRuntime.objects.filter(
            package=runtime12.package, student=runtime12.student).count() == 2
        assert ScormRuntime.objects.get(
            pk=runtime12.pk).completion_status == "failed"
        assert second.attempt_number == 2

    def test_relabelling_the_package_does_not_reinterpret_a_live_bookmark(
        self, package, enrolled, student,
    ):
        """
        A package re-uploaded as 2004 must not silently change the meaning of
        an in-flight attempt's stored state.
        """
        runtime = scorm_api.open_runtime(
            package=package, student=student, version=cmi.SCORM_12)
        scorm_api.set_value(runtime, "cmi.suspend_data", "old-vocabulary")
        package.version = "2004"
        package.save(update_fields=["version"])

        again = scorm_api.open_runtime(package=package, student=student)
        assert again.version == cmi.SCORM_12
        assert again.suspend_data == "old-vocabulary"


# ── durations ───────────────────────────────────────────────────────────────

class TestDurations:
    @pytest.mark.parametrize("text,seconds", [
        ("PT0S", 0), ("PT1H", 3600), ("PT1H30M", 5400),
        ("PT1H30M5S", 5405), ("P1DT2H", 93600), ("PT45M", 2700),
    ])
    def test_parses_the_forms_content_actually_sends(self, text, seconds):
        assert scorm_api.parse_duration(text) == seconds

    def test_round_trips(self):
        for seconds in (0, 1, 59, 60, 3600, 5405, 93600):
            assert scorm_api.parse_duration(
                scorm_api.format_duration(seconds)) == seconds

    def test_rejects_nonsense(self):
        with pytest.raises(ValidationError):
            scorm_api.parse_duration("about an hour")

    def test_total_time_accumulates_across_sessions(self, runtime12):
        from standards import services

        runtime12.session_seconds = 600
        services.commit_runtime(runtime12)
        assert scorm_api.parse_duration(runtime12.total_time) == 600

        runtime12.session_seconds = 900
        services.commit_runtime(runtime12)
        assert scorm_api.parse_duration(runtime12.total_time) == 1500


# ── write-through to the existing rollup ────────────────────────────────────

class TestWriteThrough:
    def test_commit_updates_the_academic_scorm_attempt(self, runtime2004, package_2004,
                                                      student):
        from academic.models.integrations import SCORMAttempt
        from standards import services

        scorm_api.set_value(runtime2004, "cmi.completion_status", "completed")
        scorm_api.set_value(runtime2004, "cmi.success_status", "passed")
        scorm_api.set_value(runtime2004, "cmi.score.raw", "88")
        services.commit_runtime(runtime2004)

        attempt = SCORMAttempt.objects.get(package=package_2004, student=student)
        assert attempt.completion_status == "completed"
        assert attempt.success_status == "passed"
        assert float(attempt.score_raw) == 88.0

    def test_a_score_is_normalised_to_the_gradebooks_zero_to_hundred(
        self, runtime2004, package_2004, student,
    ):
        """
        SCORM's score.min/max are content-declared. A module scoring 0-10 must
        not land in the gradebook as 8% after a perfect run.
        """
        from academic.models.integrations import SCORMAttempt
        from standards import services

        scorm_api.set_value(runtime2004, "cmi.score.min", "0")
        scorm_api.set_value(runtime2004, "cmi.score.max", "10")
        scorm_api.set_value(runtime2004, "cmi.score.raw", "8")
        services.commit_runtime(runtime2004)

        attempt = SCORMAttempt.objects.get(package=package_2004, student=student)
        assert float(attempt.score_raw) == 80.0

    def test_the_rollup_reports_the_best_attempt_not_the_last(
        self, runtime2004, package_2004, student,
    ):
        from academic.models.integrations import SCORMAttempt
        from standards import services

        scorm_api.set_value(runtime2004, "cmi.success_status", "passed")
        scorm_api.set_value(runtime2004, "cmi.score.raw", "90")
        services.commit_runtime(runtime2004)
        scorm_api.terminate(runtime2004, "normal")

        second = scorm_api.open_runtime(package=package_2004, student=student)
        scorm_api.set_value(second, "cmi.success_status", "failed")
        scorm_api.set_value(second, "cmi.score.raw", "20")
        services.commit_runtime(second)

        attempt = SCORMAttempt.objects.get(package=package_2004, student=student)
        assert attempt.success_status == "passed"
        assert float(attempt.score_raw) == 90.0


# ── cmi5 ────────────────────────────────────────────────────────────────────

class TestCmi5:
    @pytest.fixture
    def cmi5(self, package_cmi5, offering, student, enrolled):
        return scorm_api.open_runtime(
            package=package_cmi5, student=student, version=cmi.CMI5)

    def test_the_adlcp_prefix_is_what_cmi5_content_uses(self, cmi5):
        scorm_api.set_value(cmi5, "adlcp:completion_status", "completed")
        assert scorm_api.get_value(cmi5, "adlcp:completion_status") == "completed"

    def test_2004_names_are_not_implemented_in_cmi5(self, cmi5):
        """cmi5 dropped the bare cmi.completion_status name."""
        scorm_api.get_value(cmi5, "cmi.completion_status")
        assert cmi5.last_error == scorm_api.ERROR_NOT_IMPLEMENTED

    def test_an_activity_tree_round_trips(self, cmi5):
        scorm_api.set_value(cmi5, "cmi.activities.sub1.completion_status", "completed")
        scorm_api.set_value(cmi5, "cmi.activities.sub1.success_status", "passed")
        assert scorm_api.get_value(
            cmi5, "cmi.activities.sub1.completion_status") == "completed"
        assert scorm_api.get_value(
            cmi5, "cmi.activities.sub1.success_status") == "passed"

    def test_an_activity_without_a_leaf_may_not_have_children(self, cmi5):
        scorm_api.set_value(cmi5, "cmi.activities.sub1", "x")
        assert cmi5.last_error == scorm_api.ERROR_ELEMENT_CANNOT_HAVE_CHILDREN

    def test_an_unreached_activity_reads_empty(self, cmi5):
        assert scorm_api.get_value(cmi5, "cmi.activities.nope.id") == ""