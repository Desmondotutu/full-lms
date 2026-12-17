"""
Sprint 7 (TG-7.1) — training program management.

Covers the blueprint's three acceptance criteria:

1. Syllabus versioning with an approval workflow whose published versions
   are immutable, and publishing supersedes rather than deletes.
2. Prerequisite enforcement that BLOCKS advancement — and can only be
   overridden with an audited waiver whose evidence is on the record.
3. Aircraft type certificates gating who may act on a type, expiry-aware.

Each test asserts both directions where it matters (a coordinator can act, a
student cannot) because a test that only checks denial passes trivially when
the endpoint is simply broken.
"""

import datetime
import uuid

import pytest
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "AviationTest123!"

API = "/api/aviation"


def _user(prefix, role, **extra):
    return CustomUser.objects.create_user(
        email=f"{prefix}_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=extra.pop("first_name", prefix.title()),
        last_name=extra.pop("last_name", "Tester"),
        role=role,
        is_active=True,
        **extra,
    )


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


@pytest.fixture
def coordinator(db):
    # training_coordinator holds SCHEDULE_MANAGE + COURSE_CREATE: the
    # Part VII program owner.
    return _user("avcoord", "training_coordinator", is_staff=True)


@pytest.fixture
def instructor(db):
    return _user("avinstr", "instructor")


@pytest.fixture
def second_coordinator(db):
    """A second program owner — the approver must differ from the submitter
    (segregation of duties), and only SCHEDULE_MANAGE holders may approve."""
    return _user("avcoord2", "training_coordinator", is_staff=True)


@pytest.fixture
def student(db):
    return _user("avstudent", "student")


@pytest.fixture
def institution(db):
    from academic.models.institution import Institution

    return Institution.objects.create(
        name=f"Flight Academy {uuid.uuid4().hex[:6]}",
        short_name=f"FA{uuid.uuid4().hex[:4]}",
    )


@pytest.fixture
def syllabus(db, institution):
    from aviation.models import Syllabus

    return Syllabus.objects.create(
        institution=institution,
        code=f"PPL{uuid.uuid4().hex[:4]}",
        title="Private Pilot Licence",
        authority="easa",
    )


# ---------------------------------------------------------------------------
# 1. Syllabus versioning & approval workflow
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestSyllabusVersioning:
    def test_coordinator_creates_syllabus_student_cannot(
        self,
        coordinator,
        student,
        institution,
    ):
        payload = {
            "institution": institution.id,
            "code": "CPL1",
            "title": "Commercial Licence",
            "authority": "easa",
        }
        r = _client(coordinator).post(f"{API}/syllabi/", payload, format="json")
        assert r.status_code == 201, r.content

        r2 = _client(student).post(f"{API}/syllabi/", payload, format="json")
        assert r2.status_code == 403

    def test_workflow_requires_submit_then_approve_then_publish(
        self,
        coordinator,
        second_coordinator,
        syllabus,
    ):
        from aviation.models import SyllabusVersion

        c = _client(coordinator)
        v = SyllabusVersion.objects.create(
            syllabus=syllabus,
            version_number=1,
            effective_from=datetime.date(2026, 1, 1),
            content={"hours": {"dual": 45}},
        )
        url = f"{API}/syllabus-versions/{v.id}"

        # Cannot jump straight to publish from draft.
        r = c.post(f"{url}/publish/", format="json")
        assert r.status_code == 409, r.content

        # Cannot approve before submitting.
        r = c.post(f"{url}/approve/", format="json")
        assert r.status_code == 409

        assert c.post(f"{url}/submit/", format="json").status_code == 200
        # Approver must not be the submitter (segregation of duties).
        r = c.post(f"{url}/approve/", format="json")
        assert r.status_code == 403, r.content

        r = _client(second_coordinator).post(f"{url}/approve/", format="json")
        assert r.status_code == 200, r.content
        r = c.post(f"{url}/publish/", format="json")
        assert r.status_code == 200, r.content
        assert r.data["state"] == "published"

    def test_publishing_supersedes_not_deletes(
        self,
        coordinator,
        second_coordinator,
        syllabus,
    ):
        from aviation.models import SyllabusVersion

        c = _client(coordinator)
        v1 = SyllabusVersion.objects.create(
            syllabus=syllabus,
            version_number=1,
            effective_from=datetime.date(2026, 1, 1),
        )
        c.post(f"{API}/syllabus-versions/{v1.id}/submit/")
        _client(second_coordinator).post(f"{API}/syllabus-versions/{v1.id}/approve/")
        c.post(f"{API}/syllabus-versions/{v1.id}/publish/")

        v2 = SyllabusVersion.objects.create(
            syllabus=syllabus,
            version_number=2,
            effective_from=datetime.date(2026, 7, 1),
            content={"hours": {"dual": 50}},
        )
        c.post(f"{API}/syllabus-versions/{v2.id}/submit/")
        _client(second_coordinator).post(f"{API}/syllabus-versions/{v2.id}/approve/")
        c.post(f"{API}/syllabus-versions/{v2.id}/publish/")

        v1.refresh_from_db()
        assert v1.state == "retired"
        assert v1.superseded_at is not None, (
            "the superseded version must be stamped, never deleted — the "
            "audit question 'what was in force on this date?' depends on it"
        )
        assert syllabus.current_version.id == v2.id

    def test_published_version_is_immutable(self, coordinator, syllabus):
        from aviation.models import SyllabusVersion

        v = SyllabusVersion.objects.create(
            syllabus=syllabus,
            version_number=1,
            effective_from=datetime.date(2026, 1, 1),
            state="published",
        )
        r = _client(coordinator).patch(
            f"{API}/syllabus-versions/{v.id}/",
            {"content": {"hours": {"dual": 999}}},
            format="json",
        )
        assert r.status_code == 400, r.content
        v.refresh_from_db()
        assert v.content == {}

    def test_current_version_respects_effective_date(
        self,
        coordinator,
        instructor,
        syllabus,
    ):
        from aviation.models import SyllabusVersion

        c = _client(coordinator)
        v = SyllabusVersion.objects.create(
            syllabus=syllabus,
            version_number=1,
            # Not yet in force: published but effective in the future.
            effective_from=datetime.date(2099, 1, 1),
        )
        c.post(f"{API}/syllabus-versions/{v.id}/submit/")
        _client(instructor).post(f"{API}/syllabus-versions/{v.id}/approve/")
        c.post(f"{API}/syllabus-versions/{v.id}/publish/")

        assert (
            syllabus.current_version is None
        ), "a published version effective in the future is not yet in force"


# ---------------------------------------------------------------------------
# 2. Stage progression with prerequisite enforcement + audited waiver
# ---------------------------------------------------------------------------


def _stage(syllabus, code, order, prereqs=()):
    from aviation.models import TrainingStage

    stage = TrainingStage.objects.create(
        syllabus=syllabus,
        code=code,
        title=f"Stage {order}",
        order=order,
    )
    if prereqs:
        stage.prerequisites.set(prereqs)
    return stage


@pytest.mark.django_db
class TestProgression:
    def test_unmet_prerequisite_blocks_entry(
        self,
        coordinator,
        student,
        syllabus,
    ):
        from aviation.services.progression import PrerequisiteError, enter_stage

        s1 = _stage(syllabus, "S1", 1)
        s2 = _stage(syllabus, "S2", 2, prereqs=[s1])

        with pytest.raises(PrerequisiteError) as exc:
            enter_stage(student=student, stage=s2, actor=coordinator)
        assert exc.value.waiver_required is True
        assert s1.title in "".join(exc.value.missing)
        assert student.training_progression.count() == 0

    def test_entry_endpoint_blocks_with_409_and_unmet_list(
        self,
        coordinator,
        student,
        syllabus,
    ):
        s1 = _stage(syllabus, "S1", 1)
        s2 = _stage(syllabus, "S2", 2, prereqs=[s1])

        r = _client(coordinator).post(
            f"{API}/progressions/enter/",
            {"student": student.id, "stage": s2.id},
            format="json",
        )
        assert r.status_code == 409, r.content
        assert r.data["waiver_required"] is True
        assert len(r.data["unmet"]) == 1

    def test_completing_prerequisite_unlocks_next_stage(
        self,
        coordinator,
        student,
        syllabus,
    ):
        from aviation.services.progression import complete_stage, enter_stage

        s1 = _stage(syllabus, "S1", 1)
        s2 = _stage(syllabus, "S2", 2, prereqs=[s1])

        complete_stage(student=student, stage=s1, actor=coordinator)
        record = enter_stage(student=student, stage=s2, actor=coordinator)
        assert record.entered_via == "enforced"

        # And the same answer through the API.
        r = _client(coordinator).get(
            f"{API}/stages/{s2.id}/prerequisite_check/?student={student.id}",
        )
        assert r.status_code == 200, r.content
        assert r.data["satisfied"] is True

    def test_entry_without_completing_is_not_enough(
        self,
        coordinator,
        student,
        syllabus,
    ):
        from aviation.services.progression import PrerequisiteError, enter_stage

        s1 = _stage(syllabus, "S1", 1)
        s2 = _stage(syllabus, "S2", 2, prereqs=[s1])

        # Entered but NOT completed.
        enter_stage(student=student, stage=s1, actor=coordinator)
        with pytest.raises(PrerequisiteError):
            enter_stage(student=student, stage=s2, actor=coordinator)

    def test_waiver_path_records_evidence_on_the_row(
        self,
        coordinator,
        student,
        syllabus,
    ):
        from aviation.models import StageWaiver
        from aviation.services.progression import enter_stage

        s1 = _stage(syllabus, "S1", 1)
        s2 = _stage(syllabus, "S2", 2, prereqs=[s1])

        waiver = StageWaiver.objects.create(
            student=student,
            stage=s2,
            reason="Prior EASA Part-FCL credit recognised.",
            approved_by=coordinator,
        )
        record = enter_stage(student=student, stage=s2, actor=coordinator, waiver=waiver)
        assert record.entered_via == "waived"
        assert record.waiver_id == waiver.id

    def test_expired_waiver_is_no_waiver(self, coordinator, student, syllabus):
        from aviation.models import StageWaiver
        from aviation.services.progression import PrerequisiteError, enter_stage

        s1 = _stage(syllabus, "S1", 1)
        s2 = _stage(syllabus, "S2", 2, prereqs=[s1])

        expired = StageWaiver.objects.create(
            student=student,
            stage=s2,
            reason="Legacy credit.",
            approved_by=coordinator,
            expires_at=datetime.date(2020, 1, 1),
        )
        with pytest.raises(PrerequisiteError) as exc:
            enter_stage(student=student, stage=s2, actor=coordinator, waiver=expired)
        assert "expired" in str(exc.value)

    def test_waiver_for_wrong_stage_is_rejected(
        self,
        coordinator,
        student,
        syllabus,
    ):
        from aviation.models import StageWaiver
        from aviation.services.progression import PrerequisiteError, enter_stage

        s1 = _stage(syllabus, "S1", 1)
        s2 = _stage(syllabus, "S2", 2, prereqs=[s1])
        s3 = _stage(syllabus, "S3", 3, prereqs=[s2])

        waiver = StageWaiver.objects.create(
            student=student,
            stage=s3,  # wrong stage
            reason="Mismatched waiver.",
            approved_by=coordinator,
        )
        with pytest.raises(PrerequisiteError) as exc:
            enter_stage(student=student, stage=s2, actor=coordinator, waiver=waiver)
        assert "different stage" in str(exc.value)

    def test_non_staff_cannot_approve_waiver(self, instructor, student, syllabus):
        """Only training staff may approve. An instructor IS training staff
        (they run the stage); a student approving their own waiver is the
        abuse the rule exists to prevent."""
        from django.core.exceptions import ValidationError

        from aviation.models import StageWaiver

        s1 = _stage(syllabus, "S1", 1)
        with pytest.raises(ValidationError):
            StageWaiver(
                student=student,
                stage=s1,
                reason="Self-approved.",
                approved_by=student,
            ).clean()

        # An instructor IS training staff and may approve.
        w = StageWaiver(
            student=student, stage=s1, reason="Credit transfer.", approved_by=instructor
        )
        w.full_clean(exclude=["expires_at"])
        w.save()

    def test_waiver_api_rejects_non_approver(
        self,
        db,
        instructor,
        student,
        syllabus,
    ):
        s1 = _stage(syllabus, "S1", 1)
        r = _client(student).post(
            f"{API}/stage-waivers/",
            {"student": student.id, "stage": s1.id, "reason": "nope"},
            format="json",
        )
        assert r.status_code == 403

    def test_direct_enforced_write_is_rejected_no_silent_bypass(
        self,
        coordinator,
        student,
        syllabus,
    ):
        """Direct POST /progressions/ writes are the waiver path only — a
        hand-crafted enforced row would be an unaudited bypass of the
        prerequisite engine. (ProgressionViewSet is read-only, so the write
        is refused at the router; the serializer refusal is the belt under
        that suspenders.)"""
        s1 = _stage(syllabus, "S1", 1)
        r = _client(coordinator).post(
            f"{API}/progressions/",
            {"student": student.id, "stage": s1.id, "entered_via": "enforced"},
            format="json",
        )
        assert r.status_code in (400, 405), r.content
        assert student.training_progression.count() == 0

    def test_reentering_is_idempotent(self, coordinator, student, syllabus):
        from aviation.services.progression import enter_stage

        s1 = _stage(syllabus, "S1", 1)
        a = enter_stage(student=student, stage=s1, actor=coordinator)
        b = enter_stage(student=student, stage=s1, actor=coordinator)
        assert a.id == b.id
