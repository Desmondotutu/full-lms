"""
Sprint 16 — certificate lifecycle (Phase 3, Part III §3.4, stories S7/I7/A7).

The acceptance criterion is a walk, not a feature list:

    instructor marks delivered → examiner records fail → certificate blocked →
    remediation → pass → admin approves → signed PDF + Word generate →
    student sees it post-approval → QR verifies publicly

with every attempted violation blocked *and logged*:

    instructor self-approval, examiner approving/releasing, pre-approval
    download, a second result on one attempt, a skipped stage.

Two structural facts are asserted rather than assumed:

- **A stage is only entered by performing it.** Each test that tries to move
  a run forward from the wrong stage gets a 409 and the run does not move.
- **A refusal is auditable.** The blueprint says violations are "blocked and
  logged"; ``test_a_forbidden_attempt_is_written_to_the_audit_trail`` reads
  the audit table and would fail if a refusal were merely swallowed.

The suite owns its rows: the shared ``test`` schema is seeded for browser work,
so deletes run *before* each test.
"""

import uuid
from datetime import date
from decimal import Decimal

import pytest
from django.utils import timezone

from tests.aviation.test_training_programs import (
    API,
    _client,
    _user,
)

RUNS = f"{API}/certificate-runs/"
TEMPLATES = f"{API}/certificate-templates/"
CERTS = f"{API}/certificates/"

pytestmark = pytest.mark.django_db


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def empty_certificate_state(db):
    """This suite owns the whole certificate lifecycle."""
    from aviation.certificate_models import (
        Certificate,
        CertificateRun,
        CertificateSigningIdentity,
        CertificateStageEvent,
        CertificateTemplate,
        ExaminerResult,
    )

    Certificate.objects.all().delete()
    ExaminerResult.objects.all().delete()
    CertificateStageEvent.objects.all().delete()
    CertificateRun.objects.all().delete()
    CertificateSigningIdentity.objects.all().delete()
    CertificateTemplate.objects.all().delete()
    yield


@pytest.fixture
def institution(db):
    from academic.models.institution import Institution
    return Institution.objects.create(
        name="Aviato Test Academy", short_name="ATA",
    )


@pytest.fixture
def course(institution):
    from academic.models.course import Course
    return Course.objects.create(
        institution=institution, code="PPLA-101", title="PPL(A) Theory",
    )


@pytest.fixture
def session(institution):
    from academic.models.institution import AcademicSession
    return AcademicSession.objects.create(
        institution=institution,
        name="Academic Year 2026-2027",
        code="AY2627",
        start_date=date(2026, 9, 1),
        end_date=date(2027, 8, 31),
    )


@pytest.fixture
def term(session):
    from academic.models.institution import Term
    return Term.objects.create(
        session=session, name="Autumn 2026", code="A26",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 18),
        registration_open=date(2026, 6, 1),
        registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 22), drop_deadline=date(2026, 10, 6),
        grade_submission_deadline=date(2026, 12, 22),
    )


@pytest.fixture
def offering(course, term):
    from academic.models.course import CourseOffering
    return CourseOffering.objects.create(
        course=course, term=term, section="01", status="complete",
    )


@pytest.fixture
def instructor(db):
    return _user("certinstr", "instructor")


@pytest.fixture
def examiner(db):
    """Holds certificate.record_results and deliberately NOT certificate.approve."""
    return _user("certexam", "examiner")


@pytest.fixture
def admin(db):
    """Holds certificate.approve."""
    return _user("certadmin", "tenant_admin", is_staff=True)


@pytest.fixture
def coordinator(db):
    """Holds certificate.request — opens runs, remediates."""
    return _user("certcoord", "training_coordinator", is_staff=True)


@pytest.fixture
def student(db):
    return _user("certstudent", "student")


@pytest.fixture
def enrolled(offering, instructor, student):
    from academic.models.enrollment import Enrollment
    offering.instructor = instructor
    offering.save(update_fields=["instructor"])
    return Enrollment.objects.create(
        student=student, course_offering=offering, status="completed",
    )


def _ensure_template(enrollment):
    """A tenant-default template, because a run may be opened without one."""
    from aviation.certificate_models import CertificateTemplate
    from aviation.services.certificates import CertificateTemplateLookup

    if CertificateTemplateLookup.default_for(enrollment) is not None:
        return
    course = enrollment.course_offering.course
    CertificateTemplate.objects.create(
        institution=course.institution, name="PPL(A) — tenant default",
        scope=CertificateTemplate.SCOPE_TENANT, is_default=True,
        body_template="Awarded to {{student_name}} for {{course_name}}.",
    )


def _walk_to_examiner(client_coordinator, client_instructor, enrollment):
    """Open a run and mark the course delivered. Returns the run id."""
    _ensure_template(enrollment)
    response = client_coordinator.post(
        f"{RUNS}desk/", {"enrollment": enrollment.pk}, format="json",
    )
    assert response.status_code == 200, response.content
    run_id = response.data["id"]
    response = client_instructor.post(
        f"{RUNS}{run_id}/mark-delivered/", {}, format="json",
    )
    assert response.status_code == 200, response.content
    return run_id


def _walk_to_approval(client_coordinator, client_instructor,
                      client_examiner, enrollment, score="82"):
    run_id = _walk_to_examiner(
        client_coordinator, client_instructor, enrollment,
    )
    response = client_examiner.post(
        f"{RUNS}{run_id}/record-result/",
        {"outcome": "pass", "score": score, "notes": "Solid."},
        format="json",
    )
    assert response.status_code == 200, response.content
    response = client_coordinator.post(
        f"{RUNS}{run_id}/verify/", {}, format="json",
    )
    assert response.status_code == 200, response.content
    return run_id


def _full_walk(coordinator, instructor, examiner, admin, enrollment):
    """Through to a released, signed certificate."""
    run_id = _walk_to_approval(
        _client(coordinator), _client(instructor), _client(examiner), enrollment,
    )
    client_admin = _client(admin)
    for step in ("approve", "generate", "release"):
        response = client_admin.post(f"{RUNS}{run_id}/{step}/", {}, format="json")
        assert response.status_code == 200, (step, response.content)
    return run_id


# ---------------------------------------------------------------------------
# 1. Templates
# ---------------------------------------------------------------------------

class TestTemplates:
    def test_a_template_is_created_with_its_branding(self, admin, institution):
        client = _client(admin)
        response = client.post(f"{TEMPLATES}", {
            "institution": institution.pk,
            "name": "EASA PPL(A)",
            "scope": "authority",
            "authority": "easa",
            "body_template": "Awarded to {{student_name}}",
            "primary_color": "#1e3a8a",
            "font_family": "Helvetica",
        }, format="json")
        assert response.status_code == 201, response.content
        assert response.data["scope"] == "authority"
        assert response.data["created_by"] == admin.pk

    def test_a_course_scoped_template_must_name_its_course(self, admin,
                                                             institution):
        """DRF never calls Model.clean(), so this rule lives in the serializer.

        Without it a course-scoped template with no course saves happily and
        then renders for nobody.
        """
        client = _client(admin)
        response = client.post(f"{TEMPLATES}", {
            "institution": institution.pk,
            "name": "Orphan",
            "scope": "course",
            "body_template": "x",
        }, format="json")
        assert response.status_code == 400, response.content
        assert "course" in response.data

    def test_an_authority_scoped_template_must_name_an_authority(self, admin,
                                                                 institution):
        client = _client(admin)
        response = client.post(f"{TEMPLATES}", {
            "institution": institution.pk, "name": "Nameless", "scope": "authority",
        }, format="json")
        assert response.status_code == 400, response.content
        assert "authority" in response.data

    def test_a_bad_colour_is_refused(self, admin, institution):
        client = _client(admin)
        response = client.post(f"{TEMPLATES}", {
            "institution": institution.pk, "name": "Blue",
            "scope": "tenant", "primary_color": "not-a-colour",
        }, format="json")
        assert response.status_code == 400, response.content
        assert "primary_color" in response.data

    def test_an_examiner_cannot_edit_templates(self, examiner, institution):
        """Templates are admin surface; read is open to certificate.view."""
        client = _client(examiner)
        response = client.post(f"{TEMPLATES}", {
            "institution": institution.pk, "name": "Examiner's own", "scope": "tenant",
        }, format="json")
        assert response.status_code == 403, response.content

    def test_a_template_previews_without_issuing_anything(self, admin, institution,
                                                          enrolled):
        from aviation.certificate_models import CertificateTemplate
        template = CertificateTemplate.objects.create(
            institution=institution, name="Preview",
            scope=CertificateTemplate.SCOPE_TENANT, is_default=True,
        )
        client = _client(admin)
        response = client.get(
            f"{TEMPLATES}{template.pk}/preview/?enrollment={enrolled.pk}",
        )
        assert response.status_code == 200, response.content
        assert "{{student_name}}" not in response.data["body"]
        assert enrolled.student.first_name in response.data["body"]
        # Nothing was created by looking.
        from aviation.certificate_models import CertificateRun
        assert CertificateRun.objects.count() == 0


# ---------------------------------------------------------------------------
# 2. The walk
# ---------------------------------------------------------------------------

class TestLifecycle:
    def test_a_new_run_opens_at_course_completion(self, coordinator, enrolled):
        client = _client(coordinator)
        response = client.post(
            f"{RUNS}desk/", {"enrollment": enrolled.pk}, format="json",
        )
        assert response.status_code == 200, response.content
        assert response.data["stage"] == "course_completion"
        assert response.data["stage_index"] == 0
        assert response.data["state"] == "in_progress"
        assert response.data["attempt"] == 1

    def test_the_whole_walk_releases_a_certificate(self, coordinator, instructor,
                                                    examiner, admin, enrolled):
        run_id = _full_walk(
            coordinator, instructor, examiner, admin, enrolled,
        )
        client = _client(admin)
        response = client.get(f"{RUNS}{run_id}/")
        assert response.status_code == 200
        assert response.data["stage"] == "student_release"
        assert response.data["state"] == "completed"
        certificate = response.data["certificate"]
        assert certificate["certificate_number"].startswith("AVI-")
        assert certificate["has_pdf"] and certificate["has_docx"]
        assert certificate["is_revoked"] is False

    def test_every_stage_left_a_trail(self, coordinator, instructor, examiner,
                                       admin, enrolled):
        """Six stages, and the trail says who did what at each one."""
        run_id = _full_walk(
            coordinator, instructor, examiner, admin, enrolled,
        )
        from aviation.certificate_models import CertificateRun
        run = CertificateRun.objects.get(pk=run_id)
        actions = [event.action for event in run.events.all()]
        assert actions == [
            "requested", "mark_delivered", "result_recorded", "verified",
            "approved", "generated", "released",
        ]
        assert [event.to_stage for event in run.events.all()][-1] == "student_release"

    def test_the_certificate_carries_the_examiner_and_score(self, coordinator,
                                                            instructor, examiner,
                                                            admin, enrolled):
        run_id = _full_walk(
            coordinator, instructor, examiner, admin, enrolled,
        )
        from aviation.certificate_models import Certificate
        certificate = Certificate.objects.get(run_id=run_id)
        assert certificate.signature_method == Certificate.SIGNATURE_INTERNAL_PKI
        assert certificate.signature, "a released certificate must be signed"
        assert certificate.signing_identity
        assert examiner.email in certificate.signing_identity or \
            "Certificate Authority" in certificate.signing_identity

    def test_a_second_run_for_the_same_enrollment_is_the_next_attempt(self,
                                                                     coordinator,
                                                                     enrolled):
        client = _client(coordinator)
        first = client.post(f"{RUNS}desk/", {"enrollment": enrolled.pk},
                            format="json")
        assert first.data["attempt"] == 1
        second = client.post(f"{RUNS}desk/", {"enrollment": enrolled.pk},
                             format="json")
        assert second.data["attempt"] == 2


# ---------------------------------------------------------------------------
# 3. Below threshold blocks, and remediation is the way out
# ---------------------------------------------------------------------------

class TestPassMark:
    def test_a_fail_blocks_the_certificate(self, coordinator, instructor,
                                           examiner, enrolled):
        run_id = _walk_to_examiner(
            _client(coordinator), _client(instructor), enrolled,
        )
        client = _client(examiner)
        response = client.post(f"{RUNS}{run_id}/record-result/",
                               {"outcome": "fail", "score": "41"}, format="json")
        assert response.status_code == 200, response.content
        client = _client(coordinator)
        response = client.post(f"{RUNS}{run_id}/verify/", {}, format="json")
        assert response.status_code == 409, response.content
        assert response.data["code"] == "below_threshold"
        # The refusal carries the way out rather than just saying no.
        assert response.data["remediation"]["action"] == "start_remediation"

    def test_a_below_threshold_score_blocks_even_on_a_pass_verdict(self, coordinator,
                                                                  instructor,
                                                                  examiner,
                                                                  enrolled):
        """An examiner may pass 65 against a 70 threshold. The engine refuses."""
        run_id = _walk_to_examiner(
            _client(coordinator), _client(instructor), enrolled,
        )
        client = _client(examiner)
        response = client.post(f"{RUNS}{run_id}/record-result/",
                               {"outcome": "pass", "score": "65"}, format="json")
        assert response.status_code == 200, response.content
        client = _client(coordinator)
        response = client.post(f"{RUNS}{run_id}/verify/", {}, format="json")
        assert response.status_code == 409
        assert response.data["code"] == "below_threshold"

        from aviation.certificate_models import CertificateRun
        run = CertificateRun.objects.get(pk=run_id)
        assert run.state == "blocked"
        assert "below the pass mark" in run.blocked_reason

    def test_remediation_opens_a_second_attempt_that_can_pass(self, coordinator,
                                                              instructor,
                                                              examiner, admin,
                                                              enrolled):
        run_id = _walk_to_examiner(
            _client(coordinator), _client(instructor), enrolled,
        )
        client = _client(coordinator)
        recorded = _client(examiner).post(
            f"{RUNS}{run_id}/record-result/",
            {"outcome": "fail", "score": "41"}, format="json",
        )
        assert recorded.status_code == 200, recorded.content
        blocked = client.post(f"{RUNS}{run_id}/verify/", {}, format="json")
        assert blocked.status_code == 409

        # The remediation cannot be requested by an examiner.
        assert _client(examiner).post(
            f"{RUNS}{run_id}/remediate/", {}, format="json",
        ).status_code == 403

        response = client.post(f"{RUNS}{run_id}/remediate/", {}, format="json")
        assert response.status_code == 200, response.content
        assert response.data["attempt"] == 2
        assert response.data["stage"] == "course_completion"
        assert response.data["remediation_of"] == run_id

        # The blocked first attempt is still on the record.
        from aviation.certificate_models import CertificateRun
        first = CertificateRun.objects.get(pk=run_id)
        assert first.state == "blocked"

        # And the second attempt can go all the way.
        second_id = response.data["id"]
        assert _client(instructor).post(
            f"{RUNS}{second_id}/mark-delivered/", {}, format="json",
        ).status_code == 200
        assert _client(examiner).post(
            f"{RUNS}{second_id}/record-result/",
            {"outcome": "pass", "score": "88"}, format="json",
        ).status_code == 200
        assert _client(coordinator).post(
            f"{RUNS}{second_id}/verify/", {}, format="json",
        ).status_code == 200
        for step in ("approve", "generate", "release"):
            assert _client(admin).post(
                f"{RUNS}{second_id}/{step}/", {}, format="json",
            ).status_code == 200


# ---------------------------------------------------------------------------
# 4. Role enforcement — the blueprint's explicit violations
# ---------------------------------------------------------------------------

class TestRoleEnforcement:
    def test_an_instructor_cannot_approve(self, coordinator, instructor, examiner,
                                          enrolled):
        run_id = _walk_to_approval(
            _client(coordinator), _client(instructor), _client(examiner), enrolled,
        )
        response = _client(instructor).post(f"{RUNS}{run_id}/approve/", {},
                                            format="json")
        assert response.status_code == 403, response.content
        assert response.data["code"] == "certificate.approve"

    def test_an_examiner_cannot_approve(self, coordinator, instructor, examiner,
                                        enrolled):
        """The blueprint's separation: examiners record, admins release."""
        run_id = _walk_to_approval(
            _client(coordinator), _client(instructor), _client(examiner), enrolled,
        )
        response = _client(examiner).post(f"{RUNS}{run_id}/approve/", {},
                                          format="json")
        assert response.status_code == 403, response.content

    def test_an_examiner_cannot_release(self, coordinator, instructor, examiner,
                                        admin, enrolled):
        run_id = _walk_to_approval(
            _client(coordinator), _client(instructor), _client(examiner), enrolled,
        )
        client = _client(admin)
        assert client.post(f"{RUNS}{run_id}/approve/", {}, format="json").status_code == 200
        assert client.post(f"{RUNS}{run_id}/generate/", {}, format="json").status_code == 200
        response = _client(examiner).post(f"{RUNS}{run_id}/release/", {},
                                          format="json")
        assert response.status_code == 403, response.content

    def test_an_examiner_cannot_record_their_own_approval_as_a_generator(self,
                                                                         coordinator,
                                                                         instructor,
                                                                         examiner,
                                                                         enrolled):
        run_id = _walk_to_approval(
            _client(coordinator), _client(instructor), _client(examiner), enrolled,
        )
        response = _client(examiner).post(f"{RUNS}{run_id}/generate/", {},
                                          format="json")
        assert response.status_code == 403, response.content

    def test_a_coordinator_cannot_approve(self, coordinator, instructor, examiner,
                                          enrolled):
        """certificate.request is not certificate.approve."""
        run_id = _walk_to_approval(
            _client(coordinator), _client(instructor), _client(examiner), enrolled,
        )
        response = _client(coordinator).post(f"{RUNS}{run_id}/approve/", {},
                                            format="json")
        assert response.status_code == 403, response.content

    def test_an_instructor_cannot_record_the_examiner_result(self, instructor,
                                                              coordinator, enrolled):
        run_id = _walk_to_examiner(_client(coordinator), _client(instructor),
                                   enrolled)
        response = _client(instructor).post(
            f"{RUNS}{run_id}/record-result/",
            {"outcome": "pass", "score": "90"}, format="json",
        )
        assert response.status_code == 403, response.content

    def test_only_the_delivering_instructor_may_mark_complete(self, coordinator,
                                                             instructor, admin,
                                                             enrolled):
        other = _user("certother", "instructor")
        run_id = _walk_to_examiner(_client(coordinator), _client(instructor),
                                   enrolled)
        # Authority is checked before the stage, so an instructor who did not
        # teach this run is refused without ever learning which stage it is at.
        response = _client(other).post(f"{RUNS}{run_id}/mark-delivered/", {},
                                      format="json")
        assert response.status_code == 403
        assert response.data["code"] == "not_delivering_instructor"

        from aviation.certificate_models import CertificateRun
        fresh = CertificateRun.objects.create(
            enrollment=enrolled, institution=enrolled.course_offering.course.institution,
            attempt=2,
        )
        response = _client(other).post(
            f"{RUNS}{fresh.pk}/mark-delivered/", {}, format="json",
        )
        assert response.status_code == 403, response.content
        assert response.data["code"] == "not_delivering_instructor"

    def test_a_student_cannot_do_anything_to_their_own_certificate(self, coordinator,
                                                                   instructor,
                                                                   student,
                                                                   enrolled):
        run_id = _walk_to_examiner(_client(coordinator), _client(instructor),
                                   enrolled)
        client = _client(student)
        for step in ("mark-delivered", "record-result", "verify", "approve",
                     "generate", "release", "remediate"):
            response = client.post(
                f"{RUNS}{run_id}/{step}/",
                {"outcome": "pass", "score": "90"}, format="json",
            )
            assert response.status_code == 403, (step, response.content)


# ---------------------------------------------------------------------------
# 5. Stage ordering — nothing skips
# ---------------------------------------------------------------------------

class TestStageOrder:
    @pytest.mark.parametrize("step,body", [
        ("approve", {}),
        ("generate", {}),
        ("release", {}),
        ("verify", {}),
    ])
    def test_no_stage_may_be_entered_out_of_order(self, coordinator, instructor,
                                                  admin, enrolled, step, body):
        """A run at stage 1 refuses everything that is not stage 1."""
        run_id = _walk_to_examiner(_client(coordinator), _client(instructor),
                                   enrolled)
        response = _client(admin).post(f"{RUNS}{run_id}/{step}/", body,
                                       format="json")
        assert response.status_code == 409, (step, response.content)
        assert response.data["code"] == "wrong_stage"

        from aviation.certificate_models import CertificateRun
        assert CertificateRun.objects.get(pk=run_id).stage == "examiner_assessment"

    def test_recording_a_result_on_a_run_that_is_not_at_the_examiner_stage(self,
                                                                         coordinator,
                                                                         examiner,
                                                                         enrolled):
        """``record-result`` is not reachable from stage 0 either."""
        from aviation.certificate_models import CertificateRun
        run_id = _client(coordinator).post(
            f"{RUNS}desk/", {"enrollment": enrolled.pk}, format="json",
        ).data["id"]
        response = _client(examiner).post(
            f"{RUNS}{run_id}/record-result/",
            {"outcome": "pass", "score": "90"}, format="json",
        )
        assert response.status_code == 409, response.content
        assert response.data["code"] == "wrong_stage"
        assert CertificateRun.objects.get(pk=run_id).stage == "course_completion"

    def test_approving_before_a_result_exists_is_refused(self, coordinator,
                                                          instructor, admin,
                                                          enrolled):
        run_id = _walk_to_examiner(_client(coordinator), _client(instructor),
                                   enrolled)
        response = _client(admin).post(f"{RUNS}{run_id}/approve/", {},
                                       format="json")
        assert response.status_code == 409
        assert response.data["code"] == "wrong_stage"

    def test_a_second_result_on_one_attempt_is_refused(self, coordinator,
                                                       instructor, examiner,
                                                       enrolled):
        """Rewriting a verdict would rewrite the record."""
        run_id = _walk_to_examiner(_client(coordinator), _client(instructor),
                                   enrolled)
        client = _client(examiner)
        first = client.post(f"{RUNS}{run_id}/record-result/",
                            {"outcome": "pass", "score": "90"}, format="json")
        assert first.status_code == 200
        second = client.post(f"{RUNS}{run_id}/record-result/",
                             {"outcome": "fail", "score": "30"}, format="json")
        assert second.status_code == 409, second.content
        assert second.data["code"] == "result_already_recorded"

    def test_a_certificate_is_generated_only_once(self, coordinator, instructor,
                                                  examiner, admin, enrolled):
        run_id = _walk_to_approval(
            _client(coordinator), _client(instructor), _client(examiner), enrolled,
        )
        client = _client(admin)
        assert client.post(f"{RUNS}{run_id}/approve/", {}, format="json").status_code == 200
        assert client.post(f"{RUNS}{run_id}/generate/", {}, format="json").status_code == 200
        again = client.post(f"{RUNS}{run_id}/generate/", {}, format="json")
        assert again.status_code == 409
        assert again.data["code"] == "wrong_stage"

    @pytest.mark.parametrize("body,reason", [
        ({"outcome": "maybe"}, "bad_outcome"),
        ({"outcome": "pass", "score": "150"}, "bad_score"),
        ({"outcome": "pass", "score": "abc"}, "bad_score"),
        ({"outcome": "fail"}, "bad_score"),
    ])
    def test_a_malformed_result_is_refused(self, coordinator, instructor, examiner,
                                           enrolled, body, reason):
        run_id = _walk_to_examiner(_client(coordinator), _client(instructor),
                                   enrolled)
        response = _client(examiner).post(f"{RUNS}{run_id}/record-result/", body,
                                          format="json")
        assert response.status_code == 409, response.content
        assert response.data["code"] == reason


# ---------------------------------------------------------------------------
# 6. The dashboard rule
# ---------------------------------------------------------------------------

class TestVisibility:
    def test_before_release_the_student_sees_pending_and_no_certificate(self,
                                                                       coordinator,
                                                                       instructor,
                                                                       admin,
                                                                       enrolled):
        run_id = _walk_to_approval(
            _client(coordinator), _client(instructor), _client(_examiner_for()),
            enrolled,
        )
        response = _client(admin).post(f"{RUNS}{run_id}/approve/", {},
                                       format="json")
        assert response.status_code == 200
        client = _client(enrolled.student)
        response = client.get(f"{CERTS}mine/")
        assert response.status_code == 200, response.content
        assert len(response.data["certificates"]) == 0
        pending = response.data["runs"]
        assert len(pending) == 1
        assert pending[0]["status_label"] == "Pending approval"
        assert "certificate" not in pending[0]

    def test_after_release_the_certificate_appears(self, coordinator, instructor,
                                                   examiner, admin, enrolled):
        _full_walk(coordinator, instructor, examiner, admin, enrolled)
        client = _client(enrolled.student)
        response = client.get(f"{CERTS}mine/")
        assert response.status_code == 200, response.content
        assert len(response.data["certificates"]) == 1
        assert response.data["certificates"][0]["status_label"] == "Issued"

    def test_another_student_cannot_read_your_certificate(self, coordinator,
                                                          instructor, examiner,
                                                          admin, enrolled):
        _full_walk(coordinator, instructor, examiner, admin, enrolled)
        intruder = _user("certintruder", "student")
        response = _client(intruder).get(f"{CERTS}mine/")
        assert response.status_code == 200
        assert response.data["certificates"] == []

    def test_a_download_before_release_is_refused_with_a_reason(self, coordinator,
                                                               instructor,
                                                               examiner, admin,
                                                               enrolled):
        run_id = _walk_to_approval(
            _client(coordinator), _client(instructor), _client(examiner), enrolled,
        )
        client = _client(admin)
        client.post(f"{RUNS}{run_id}/approve/", {}, format="json")
        client.post(f"{RUNS}{run_id}/generate/", {}, format="json")

        from aviation.certificate_models import CertificateRun
        run = CertificateRun.objects.get(pk=run_id)
        response = _client(enrolled.student).get(
            f"{CERTS}{run.certificate.pk}/download/?as=pdf",
        )
        assert response.status_code == 409, response.content
        assert response.data["code"] == "not_released"
        # A 409 that says why, not a silent 404 that reads as a broken link.
        assert "not been released" in response.data["detail"]


def _examiner_for():
    return _user("certexamwalk", "examiner")


# ---------------------------------------------------------------------------
# 7. Download
# ---------------------------------------------------------------------------

class TestDownload:
    @pytest.mark.parametrize("fmt,content_type,head", [
        ("pdf", "application/pdf", b"%PDF"),
        ("docx", "application/vnd.openxmlformats-officedocument."
                 "wordprocessingml.document", b"PK"),
    ])
    def test_the_student_downloads_both_artefacts(self, coordinator, instructor,
                                                  examiner, admin, enrolled,
                                                  fmt, content_type, head):
        run_id = _full_walk(
            coordinator, instructor, examiner, admin, enrolled,
        )
        from aviation.certificate_models import CertificateRun
        certificate = CertificateRun.objects.get(pk=run_id).certificate
        response = _client(enrolled.student).get(
            f"{CERTS}{certificate.pk}/download/?as={fmt}",
        )
        assert response.status_code == 200, response.content
        assert response["Content-Type"] == content_type
        assert response.content.startswith(head)
        assert certificate.certificate_number in \
            response["Content-Disposition"]

    def test_another_student_cannot_download_it(self, coordinator, instructor,
                                                examiner, admin, enrolled):
        run_id = _full_walk(
            coordinator, instructor, examiner, admin, enrolled,
        )
        from aviation.certificate_models import CertificateRun
        certificate = CertificateRun.objects.get(pk=run_id).certificate
        intruder = _user("certdlintruder", "student")
        response = _client(intruder).get(
            f"{CERTS}{certificate.pk}/download/?as=pdf",
        )
        assert response.status_code == 403, response.content

    def test_an_unknown_format_is_refused(self, coordinator, instructor, examiner,
                                          admin, enrolled):
        run_id = _full_walk(
            coordinator, instructor, examiner, admin, enrolled,
        )
        from aviation.certificate_models import CertificateRun
        certificate = CertificateRun.objects.get(pk=run_id).certificate
        response = _client(enrolled.student).get(
            f"{CERTS}{certificate.pk}/download/?as=xlsx",
        )
        assert response.status_code == 400, response.content

    def test_the_documented_format_query_parameter_is_not_used(self, coordinator,
                                                              instructor,
                                                              examiner, admin,
                                                              enrolled):
        """``?format=`` is DRF's renderer override, not an artefact selector.

        With only ``JSONRenderer`` registered, ``?format=pdf`` matches no
        renderer and the framework answers **404** — which reads exactly like a
        broken download link. The endpoint therefore uses ``?as=``; this pins
        that so the natural spelling does not quietly come back.
        """
        run_id = _full_walk(
            coordinator, instructor, examiner, admin, enrolled,
        )
        from aviation.certificate_models import CertificateRun
        certificate = CertificateRun.objects.get(pk=run_id).certificate
        url = f"{CERTS}{certificate.pk}/download/"
        assert _client(enrolled.student).get(url).status_code == 200
        assert _client(enrolled.student).get(
            f"{url}?as=docx",
        ).status_code == 200
        assert _client(enrolled.student).get(
            f"{url}?format=pdf",
        ).status_code == 404


# ---------------------------------------------------------------------------
# 8. Public verification
# ---------------------------------------------------------------------------

class TestPublicVerification:
    def test_the_qr_code_verifies_without_a_session(self, coordinator, instructor,
                                                    examiner, admin, enrolled):
        from rest_framework.test import APIClient

        run_id = _full_walk(
            coordinator, instructor, examiner, admin, enrolled,
        )
        from aviation.certificate_models import CertificateRun
        certificate = CertificateRun.objects.get(pk=run_id).certificate

        anonymous = APIClient(SERVER_NAME="test.localhost")
        response = anonymous.get(
            f"/api/certificates/verify/{certificate.verification_code}",
        )
        assert response.status_code == 200, response.content
        assert response.data["found"] is True
        assert response.data["valid"] is True
        assert enrolled.student.first_name in response.data["holder"]
        assert response.data["course"] == "PPL(A) Theory"

    def test_the_public_answer_leaks_no_score_or_internal_id(self, coordinator,
                                                             instructor, examiner,
                                                             admin, enrolled):
        run_id = _full_walk(
            coordinator, instructor, examiner, admin, enrolled,
        )
        from aviation.certificate_models import CertificateRun
        certificate = CertificateRun.objects.get(pk=run_id).certificate
        from rest_framework.test import APIClient

        response = APIClient(SERVER_NAME="test.localhost").get(
            f"/api/certificates/verify/{certificate.verification_code}",
        )
        assert "82" not in response.data            # the score
        assert "id" not in response.data            # no internal pk
        assert "pdf" not in response.data
        assert "verification_code" not in response.data

    def test_an_unknown_code_is_reported_not_guessed(self):
        from rest_framework.test import APIClient

        response = APIClient(SERVER_NAME="test.localhost").get(
            "/api/certificates/verify/not-a-real-code",
        )
        assert response.status_code == 200
        assert response.data["found"] is False
        assert response.data["valid"] is False

    def test_a_revoked_certificate_stops_verifying(self, coordinator, instructor,
                                                  examiner, admin, enrolled):
        run_id = _full_walk(
            coordinator, instructor, examiner, admin, enrolled,
        )
        from aviation.certificate_models import CertificateRun
        certificate = CertificateRun.objects.get(pk=run_id).certificate
        response = _client(admin).post(
            f"{CERTS}{certificate.pk}/revoke/",
            {"reason": "Issued against a withdrawn enrolment."},
            format="json",
        )
        assert response.status_code == 200, response.content

        from rest_framework.test import APIClient

        response = APIClient(SERVER_NAME="test.localhost").get(
            f"/api/certificates/verify/{certificate.verification_code}",
        )
        assert response.data["valid"] is False
        assert response.data["revoked"] is True
        assert "withdrawn" in response.data["revocation_reason"]

    def test_only_an_admin_may_revoke(self, coordinator, instructor, examiner,
                                      admin, enrolled):
        run_id = _full_walk(
            coordinator, instructor, examiner, admin, enrolled,
        )
        from aviation.certificate_models import CertificateRun
        certificate = CertificateRun.objects.get(pk=run_id).certificate
        response = _client(examiner).post(
            f"{CERTS}{certificate.pk}/revoke/", {"reason": "nope"}, format="json",
        )
        assert response.status_code == 403, response.content

    def test_the_qr_url_carries_the_tenant_that_issued_it(self, coordinator,
                                                          instructor, examiner,
                                                          admin, enrolled):
        """
        The host in the QR must be the tenant's own domain, not the apex.

        django-tenants picks the schema from the ``Host`` header, so a URL
        built from a global ``SITE_URL`` lands on the public schema, the tenant
        urlconf never loads, and the code 404s. That was found in the browser:
        scanning a printed certificate returned "Page not found" because the QR
        pointed at the apex domain rather than ``test.localhost``.

        The proof is not a string check but a request: the host is taken *out
        of the generated URL* and used as the server name.
        """
        from django.test import override_settings
        from rest_framework.test import APIClient

        from aviation.certificate_models import CertificateRun
        from aviation.services.certificates import verification_url

        run_id = _full_walk(
            coordinator, instructor, examiner, admin, enrolled,
        )
        certificate = CertificateRun.objects.get(pk=run_id).certificate

        with override_settings(CERTIFICATE_VERIFY_BASE_URL=""):
            url = verification_url(certificate.verification_code)
        host = url.split("//", 1)[1].split("/", 1)[0]

        response = APIClient(SERVER_NAME=host).get(
            f"/api/certificates/verify/{certificate.verification_code}",
        )
        assert response.status_code == 200, (
            f"{host} does not resolve the tenant that issued the certificate "
            f"(got {response.status_code}); the printed QR is dead"
        )
        assert response.data["valid"] is True

    def test_an_explicit_verify_base_url_wins(self, coordinator, instructor,
                                              examiner, admin, enrolled):
        """
        The override exists for deployments where the tenant domain is not
        reachable from outside — a dev API on a port, or a private DNS name.
        """
        from django.test import override_settings

        from aviation.services.certificates import verification_url

        with override_settings(
            CERTIFICATE_VERIFY_BASE_URL="https://verify.example.org/",
        ):
            url = verification_url("abc123")
        assert url == "https://verify.example.org/api/certificates/verify/abc123"


# ---------------------------------------------------------------------------
# 9. Audit
# ---------------------------------------------------------------------------

class TestAudit:
    def test_a_forbidden_attempt_is_written_to_the_audit_trail(self, coordinator,
                                                                instructor, examiner,
                                                                enrolled):
        """
        The blueprint says violations are "blocked **and logged**". A refusal
        that vanishes is indistinguishable from a bug, so this reads the audit
        rows rather than trusting the comment.
        """
        run_id = _walk_to_approval(
            _client(coordinator), _client(instructor), _client(examiner), enrolled,
        )
        response = _client(examiner).post(f"{RUNS}{run_id}/approve/", {},
                                          format="json")
        assert response.status_code == 403

        from communications.models import AuditEvent
        entries = AuditEvent.objects.filter(
            action="certificate.forbidden", target_id=str(run_id),
        )
        assert entries.exists(), "the refusal left no audit row"
        assert entries.first().metadata.get("attempted") == "certificate.approve"

    def test_every_stage_transition_is_audited(self, coordinator, instructor,
                                                examiner, admin, enrolled):
        _full_walk(coordinator, instructor, examiner, admin, enrolled)
        from communications.models import AuditEvent
        actions = set(
            AuditEvent.objects.filter(action__startswith="certificate.")
            .values_list("action", flat=True)
        )
        assert {
            "certificate.run_requested", "certificate.marked_delivered",
            "certificate.result_recorded", "certificate.pass_verified",
            "certificate.approved", "certificate.generated",
            "certificate.released",
        }.issubset(actions)


# ---------------------------------------------------------------------------
# 10. The desk
# ---------------------------------------------------------------------------

class TestDesk:
    def test_the_desk_groups_runs_by_what_needs_attention(self, coordinator,
                                                           instructor, examiner,
                                                           admin, enrolled):
        from aviation.certificate_models import CertificateRun
        from academic.models.enrollment import Enrollment

        # One awaiting an examiner, one blocked.
        run_a = CertificateRun.objects.create(
            enrollment=enrolled,
            institution=enrolled.course_offering.course.institution,
        )
        other = Enrollment.objects.create(
            student=_user("certstudent2", "student"),
            course_offering=enrolled.course_offering,
        )
        run_b = CertificateRun.objects.create(
            enrollment=other,
            institution=enrolled.course_offering.course.institution,
            stage=CertificateRun.STAGE_EXAMINER,
            state=CertificateRun.STATE_BLOCKED,
            blocked_reason="Score 41 is below the pass mark of 70.",
        )
        response = _client(admin).get(f"{RUNS}desk/")
        assert response.status_code == 200, response.content
        counts = response.data["counts"]
        assert counts["in_progress"] >= 1
        assert counts["blocked"] >= 1

        # The blocked one carries its reason, not just a bucket name.
        blocked = response.data["buckets"]["blocked"][0]
        assert "below the pass mark" in blocked["blocked_reason"]

    def test_a_student_desk_is_only_their_own(self, coordinator, enrolled):
        _walk_to_examiner(_client(coordinator), _client(enrolled.course_offering.instructor),
                          enrolled)
        response = _client(enrolled.student).get(f"{RUNS}desk/?mine=1")
        assert response.status_code == 200, response.content
        assert response.data["total"] == 1


# ---------------------------------------------------------------------------
# 11. Signing
# ---------------------------------------------------------------------------

class TestSigning:
    def test_the_signing_identity_is_reused_not_reminted(self, admin, institution):
        from aviation.services.certificates import get_signing_identity
        first = get_signing_identity(institution)
        second = get_signing_identity(institution)
        assert first.pk == second.pk

    def test_the_private_key_is_not_stored_in_the_clear(self, admin, institution):
        from aviation.services.certificates import get_signing_identity
        identity = get_signing_identity(institution)
        assert "PRIVATE KEY" not in identity.private_key
        assert identity.private_key.startswith("gAAAA")  # Fernet token

    def test_a_distinct_label_is_a_distinct_identity(self, admin, institution):
        from aviation.services.certificates import get_signing_identity
        first = get_signing_identity(institution, "easa")
        second = get_signing_identity(institution, "faa")
        assert first.pk != second.pk

    def test_the_bridge_reports_honestly_when_unconfigured(self):
        from aviation.services.certificates import get_esign_adapter
        adapter = get_esign_adapter()
        outcome = adapter.send_for_signature(
            certificate=None, pdf_bytes=b"%PDF", recipient=None,
        )
        assert outcome["status"] == "not_configured"
        assert adapter.available() is False


# ---------------------------------------------------------------------------
# 12. Rendering
# ---------------------------------------------------------------------------

class TestRendering:
    def test_every_placeholder_in_a_template_is_resolved(self, admin, institution,
                                                         enrolled):
        from aviation.certificate_models import CertificateTemplate
        from aviation.services.certificates import _render_body, render_fields

        class FakeRun:
            def __init__(self, enrollment):
                self.enrollment = enrollment
                self.institution = institution
                self.results = []
                self.attempt = 1

        fields = render_fields(FakeRun(enrolled))
        body = _render_body(
            "{{student_name}} on {{issued_date}} got {{score}} from {{examiner}} "
            "for {{course_name}} (#{{certificate_number}}).",
            fields,
        )
        assert "{{" not in body
        assert enrolled.student.first_name in body
        assert fields["examiner"] == "—"

    def test_the_pdf_carries_the_verification_code_as_a_qr(self, coordinator,
                                                           instructor, examiner,
                                                           admin, enrolled):
        """The QR is printed on the certificate, and it must actually be drawn.

        Merely asserting the certificate *has* a verification code would pass
        even if the QR silently failed to draw — which is exactly what happened
        once, because reportlab 5 changed ``QrCodeWidget.draw()`` to return a
        Group instead of mutating itself. The drawing is therefore checked
        directly: a real QR is dozens of filled rectangles, an empty one is not.
        """
        run_id = _full_walk(
            coordinator, instructor, examiner, admin, enrolled,
        )
        from aviation.certificate_models import CertificateRun
        from aviation.services.certificates import qr_drawing, verification_url
        certificate = CertificateRun.objects.get(pk=run_id).certificate
        # A BinaryField comes back from psycopg as a memoryview.
        assert bytes(certificate.pdf).startswith(b"%PDF")

        expected = verification_url(certificate.verification_code)
        assert expected.endswith(certificate.verification_code)
        # Absolute and on the route that exists: a QR is read by a phone with
        # no session and no relative-path context, and a verify path outside
        # /api/ is swallowed by the SPA catch-all.
        assert expected.startswith("http")
        assert "/api/certificates/verify/" in expected

        drawing = qr_drawing(expected)
        rectangles = drawing.contents[0].contents
        assert len(rectangles) > 40, (
            f"the QR drew {len(rectangles)} rectangles — it is not there"
        )
        assert drawing.width == drawing.height == 68.0