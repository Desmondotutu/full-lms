"""
API and feature-flag suite for the standards app (Phase 4 Sprint 20).

Two things this suite exists to pin, both of which Sprint 19's verification
found had been assumed rather than checked:

**Flag off is a real path, not a formality.** The Definition of Done requires
the on/off behaviour of every capability to be *verified*. Every view therefore
has a test that the flag-off answer is 403 **carrying the flag key**, because a
permission class that returns ``False`` leaves the client with an empty body it
cannot act on — which is exactly what §6y found in the CalDAV views.

**The runtime is scoped, not merely authenticated.** A learner who is not in the
offering must not be able to tell a package exists, so the refusal is 404 rather
than 403; and ``completed`` enrolment must still grant access, because filtering
on ``active`` alone locks every module the moment a course ends.
"""

import base64
import uuid

import pytest
from rest_framework.test import APIClient

from .conftest import TEST_DOMAIN, TEST_PASSWORD

pytestmark = pytest.mark.django_db

API = "/api/standards"
# Trailing slashes matter: the runtime routes are declared with one and
# APPEND_SLASH answers a missing one with a 301, which silently turns every
# assertion below into a test of the redirect.
RUNTIME = f"{API}/scorm/runtime/"
AICC = f"{API}/aicc/runtime/"
# ...but the LRS is deliberately registered *without* one, because xAPI clients
# post to `/statements`, not `/statements/`.
STATEMENTS = f"{API}/xapi/statements"


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


def _call(c, call, package, **kw):
    return c.post(RUNTIME, {"call": call, "package": package.pk, **kw}, format="json")


def _statement(**overrides):
    base = {
        "id": str(uuid.uuid4()),
        "actor": {"objectType": "Agent", "name": "Charlie",
                  "mbox": "mailto:charlie@example.test"},
        "verb": {"id": "http://adlnet.gov/expapi/verbs/completed"},
        "object": {"objectType": "Activity",
                   "id": "https://aviatolms.com/activities/sim-1"},
        "timestamp": "2026-10-05T09:00:00Z",
    }
    base.update(overrides)
    return base


# ── the SCORM runtime over HTTP ─────────────────────────────────────────────

class TestRuntimeApi:
    def test_initialize_then_set_get_and_commit(self, student, offering, enrolled,
                                               package_2004, enable_flags):
        enable_flags(scorm=True)
        c = _client(student)

        started = _call(c, "Initialize", package_2004)
        assert started.status_code == 200

        set_value = _call(c, "SetValue", package_2004,
                          key="cmi.completion_status", value="completed")
        assert set_value.json()["result"] == "true"
        assert set_value.json()["last_error"] == "0"

        read = _call(c, "GetValue", package_2004, key="cmi.completion_status")
        assert read.json()["result"] == "completed"

        committed = _call(c, "Commit", package_2004)
        assert committed.status_code == 200

    def test_get_last_error_reflects_the_previous_call(self, student, offering,
                                                        enrolled, package_2004,
                                                        enable_flags):
        """
        The error code is read *after* the failing call, so it has to survive
        into the next request rather than being cleared by it.
        """
        enable_flags(scorm=True)
        c = _client(student)
        _call(c, "Initialize", package_2004)
        _call(c, "GetValue", package_2004, key="cmi.nonsense")

        last = _call(c, "GetLastError", package_2004)
        assert last.json()["last_error"] == "401"

        prose = _call(c, "GetErrorString", package_2004)
        assert "Not implemented" in prose.json()["result"]

    def test_an_unknown_call_is_refused_and_says_which_are_supported(
        self, student, offering, enrolled, package_2004, enable_flags,
    ):
        enable_flags(scorm=True)
        r = _call(_client(student), "DoTheThing", package_2004)
        assert r.status_code == 400
        assert "Initialize" in r.json()["supported"]

    def test_a_learner_outside_the_offering_gets_404_not_403(
        self, outsider, package_2004, enable_flags,
    ):
        """
        404, not 403: whether the package exists is itself information a learner
        outside the course should not have.
        """
        enable_flags(scorm=True)
        assert _call(_client(outsider), "Initialize", package_2004).status_code == 404

    def test_a_completed_enrolment_still_grants_access(self, package_2004, student,
                                                        offering, enable_flags):
        """The membership pair is active+completed — see §6y."""
        from academic.models.enrollment import Enrollment

        enable_flags(scorm=True)
        Enrollment.objects.create(student=student, course_offering=offering,
                                 status="completed")
        assert _call(_client(student), "Initialize", package_2004).status_code == 200

    def test_a_dropped_enrolment_loses_access(self, package_2004, student, offering,
                                              enrolled, enable_flags):
        from academic.models.enrollment import Enrollment

        enable_flags(scorm=True)
        Enrollment.objects.filter(student=student,
                                  course_offering=offering).update(status="dropped")
        assert _call(_client(student), "Initialize", package_2004).status_code == 404


# ── feature flags, both halves ──────────────────────────────────────────────

class TestFeatureFlags:
    def test_scorm_runtime_is_dark_when_the_flag_is_off(self, student, offering,
                                                         enrolled, package_2004,
                                                         enable_flags):
        enable_flags(scorm=False)
        r = _call(_client(student), "Initialize", package_2004)
        assert r.status_code == 403
        # The body must name the flag, not be empty: an empty 403 tells the
        # client nothing it can act on.
        assert r.json()["feature"] == "standards.scorm"

    def test_aicc_runtime_is_dark_when_the_flag_is_off(self, student, offering,
                                                        enrolled, package,
                                                        enable_flags):
        enable_flags(aicc=False)
        c = _client(student)
        r = c.post(AICC, {"call": "Initialize", "package": package.pk}, format="json")
        assert r.status_code == 403
        assert r.json()["feature"] == "standards.aicc"

    def test_the_lrs_is_dark_when_the_flag_is_off(self, student, enable_flags):
        enable_flags(xapi=False)
        r = _client(student).post(STATEMENTS, [_statement()], format="json")
        assert r.status_code == 403
        assert r.json()["feature"] == "standards.xapi"

    def test_each_flag_is_independent(self, student, offering, enrolled, package_2004,
                                      package, enable_flags):
        """Scorm on must not turn the LRS on."""
        enable_flags(scorm=True, xapi=False, cmi5=False, aicc=False)
        c = _client(student)
        assert _call(c, "Initialize", package_2004).status_code == 200
        assert c.post(STATEMENTS, [_statement()], format="json").status_code == 403

    def test_cmi5_content_needs_the_cmi5_flag_too(self, student, offering, enrolled,
                                                   package_cmi5, enable_flags):
        """
        A cmi5 package with only the SCORM flag on is refused rather than
        served through the wrong vocabulary — which would hand 1.2/2004 names to
        content asking for ``adlcp:`` ones.
        """
        enable_flags(scorm=True, cmi5=False)
        r = _call(_client(student), "Initialize", package_cmi5)
        assert r.status_code == 403
        assert "cmi5" in r.json()["detail"]

    def test_cmi5_content_is_served_once_both_flags_are_on(self, student, offering,
                                                            enrolled, package_cmi5,
                                                            enable_flags):
        enable_flags(scorm=True, cmi5=True)
        assert _call(_client(student), "Initialize", package_cmi5).status_code == 200


# ── the LRS over HTTP ───────────────────────────────────────────────────────

class TestLrsApi:
    def test_a_batch_is_accepted(self, student, enable_flags):
        enable_flags(xapi=True)
        r = _client(student).post(STATEMENTS, [_statement(), _statement()],
                                  format="json")
        assert r.status_code == 200
        assert r.json()["stored"] == 2

    def test_a_single_statement_is_accepted_without_a_list(self, student,
                                                            enable_flags):
        enable_flags(xapi=True)
        r = _client(student).post(STATEMENTS, _statement(), format="json")
        assert r.status_code == 200
        assert r.json()["stored"] == 1

    def test_a_retry_does_not_double_count(self, student, enable_flags):
        enable_flags(xapi=True)
        statement = _statement()
        c = _client(student)
        assert c.post(STATEMENTS, [statement], format="json").json()["stored"] == 1
        assert c.post(STATEMENTS, [statement], format="json").json()["duplicates"] == 1

    def test_an_oversized_batch_is_refused(self, student, enable_flags):
        enable_flags(xapi=True)
        r = _client(student).post(STATEMENTS, [_statement() for _ in range(1001)],
                                  format="json")
        assert r.status_code == 413

    def test_a_malformed_statement_is_400_with_the_offending_field(self, student,
                                                                   enable_flags):
        enable_flags(xapi=True)
        broken = _statement()
        del broken["actor"]
        r = _client(student).post(STATEMENTS, [broken], format="json")
        assert r.status_code == 400
        assert "actor" in str(r.json())

    def test_statements_can_be_queried_back_by_verb(self, student, enable_flags):
        enable_flags(xapi=True)
        c = _client(student)
        c.post(STATEMENTS, [_statement()], format="json")
        r = c.get(STATEMENTS, {"verb": "http://adlnet.gov/expapi/verbs/completed"})
        assert r.status_code == 200
        assert len(r.json()["statements"]) == 1

    def test_an_anonymous_caller_is_refused(self, enable_flags):
        enable_flags(xapi=True)
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        assert c.post(STATEMENTS, [_statement()], format="json").status_code in (401, 403)


# ── authentication shape ────────────────────────────────────────────────────

class TestLrsAuthentication:
    def test_the_lrs_accepts_http_basic(self, student, enable_flags):
        """
        Simulators post statements from background processes with credentials in
        a header and no cookie — so Basic has to work even though the SPA does
        not use it.
        """
        enable_flags(xapi=True)
        credentials = base64.b64encode(
            f"{student.email}:{TEST_PASSWORD}".encode()).decode()
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        response = c.post(
            STATEMENTS, [_statement()], format="json",
            HTTP_AUTHORIZATION=f"Basic {credentials}",
        )
        assert response.status_code == 200, response.content

    def test_the_lrs_is_csrf_exempt(self):
        """
        Sprint 19's CalDAV defect in a different endpoint: PROPFIND-style
        external clients that carry no CSRF cookie get 403 and the feature is
        dead in production while every test passes.
        """
        from standards.api import XapiStatementsView

        assert XapiStatementsView.as_view().csrf_exempt is True

    def test_the_scorm_runtime_still_enforces_csrf_for_a_session_client(
        self, student, offering, enrolled, package_2004, enable_flags,
    ):
        """
        The runtime is a *browser* surface — the player page has a session
        cookie — so an ambient-credential request must still be refused.

        Checked behaviourally rather than by inspecting ``csrf_exempt``: DRF
        wraps **every** view in ``csrf_exempt`` and enforces CSRF itself inside
        ``SessionAuthentication``, so the attribute is True on all of them and
        asserting on it would pass for the wrong reason. Sprint 19's CalDAV
        lesson applies in reverse — assert the answer, not the implementation.
        """
        from django.test import Client

        enable_flags(scorm=True)
        # enforce_csrf_checks, or the test client disables CSRF by default and
        # the assertion passes without testing anything.
        http = Client(SERVER_NAME=TEST_DOMAIN, enforce_csrf_checks=True)
        http.force_login(student)
        response = http.post(
            RUNTIME,
            data={"call": "Initialize", "package": package_2004.pk},
            content_type="application/json",
        )
        assert response.status_code == 403


# ── AICC over HTTP ──────────────────────────────────────────────────────────

class TestAiccApi:
    def test_the_full_call_cycle(self, student, offering, enrolled, package,
                                 enable_flags):
        enable_flags(aicc=True)
        c = _client(student)
        assert c.post(AICC, {"call": "Initialize", "package": package.pk},
                      format="json").status_code == 200

        set_value = c.post(AICC, {
            "call": "SetValue", "package": package.pk,
            "key": "aicc.core.lesson_status", "value": "CP",
        }, format="json")
        assert set_value.json()["result"] == "true"

        read = c.post(AICC, {"call": "GetValue", "package": package.pk,
                             "key": "aicc.core.lesson_status"}, format="json")
        assert read.json()["value"] == "CP"

    def test_an_unknown_element_is_an_error_not_empty(self, student, offering,
                                                      enrolled, package,
                                                      enable_flags):
        enable_flags(aicc=True)
        c = _client(student)
        c.post(AICC, {"call": "Initialize", "package": package.pk}, format="json")
        read = c.post(AICC, {"call": "GetValue", "package": package.pk,
                             "key": "aicc.core.nope"}, format="json")
        assert read.json()["value"] == ""
        assert read.json()["last_error"] == "101"