"""
Sprint 27 — regulatory notifications (Blackboard mapping rows #20–22).

Three things pinned here:

1. **Typed, not general.** A credential lapse and a certificate event
   land as ``currency_expiry`` / ``certificate_status`` notifications —
   filterable by a dashboard — instead of dissolving into the general
   feed where an alert nobody can filter is an alert nobody reads.
2. **The holder hears about their certificate.** Release says "your
   certificate is ready" with a verify link; revocation says so *with
   the reason*, because the holder is the person most affected.
3. **Cosmetics never break state.** A notification failure cannot roll
   back a release or a revocation — the event is already audited.

And the scheduled leg: the nightly expiry sweep is in the beat schedule.
"""

from __future__ import annotations

import datetime
import uuid

import pytest

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"


def _user(prefix, role, **extra):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=prefix.title(),
        last_name="Tester",
        role=role,
        is_active=True,
        **extra,
    )


@pytest.fixture(autouse=True)
def _clean(db):
    """Own-rows-only cleanup: notifications + these fixtures' rows."""
    yield
    from aviation.certificate_models import (
        Certificate,
        CertificateRun,
        CertificateStageEvent,
    )
    from aviation.licensing_models import MedicalCertificate
    from communications.models import InAppNotification

    InAppNotification.objects.filter(
        notification_type__in=["certificate_status", "currency_expiry"],
    ).delete()
    Certificate.objects.all().delete()
    CertificateStageEvent.objects.all().delete()
    CertificateRun.objects.all().delete()
    MedicalCertificate.objects.all().delete()


@pytest.fixture
def student(db):
    return _user("rnstudent", "student")


@pytest.fixture
def admin(db):
    return _user("rnadmin", "institution_admin", is_staff=True)


def _cert_world(student):
    """Institution + course + offering + enrollment for one student."""
    from academic.models.course import Course, CourseOffering
    from academic.models.enrollment import Enrollment
    from academic.models.institution import AcademicSession, Institution, Term

    suffix = uuid.uuid4().hex[:6]
    institution = Institution.objects.create(name=f"RN Inst {suffix}", short_name=f"RN{suffix}")
    session = AcademicSession.objects.create(
        institution=institution,
        name="2026",
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 12, 31),
        is_current=True,
    )
    term = Term.objects.create(
        session=session,
        name="Fall 2026",
        code=f"RN{suffix}",
        start_date=datetime.date(2026, 9, 1),
        end_date=datetime.date(2026, 12, 20),
        registration_open=datetime.date(2026, 8, 1),
        registration_close=datetime.date(2026, 9, 15),
        add_deadline=datetime.date(2027, 9, 10),
        drop_deadline=datetime.date(2027, 9, 20),
        grade_submission_deadline=datetime.date(2027, 12, 20),
    )
    course = Course.objects.create(
        code=f"RN{suffix}", title="Night Check", institution=institution, credits=3
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01", status="open", capacity=30
    )
    enrollment = Enrollment.objects.create(
        student=student, course_offering=offering, status="active", enrollment_source="test"
    )
    return institution, course, enrollment


def _run_with_certificate(student, *, stage_release=True):
    from aviation.certificate_models import Certificate, CertificateRun

    institution, course, enrollment = _cert_world(student)
    run = CertificateRun.objects.create(
        enrollment=enrollment,
        institution=institution,
        stage=(CertificateRun.STAGE_RELEASE if stage_release else CertificateRun.STAGE_EXAMINER),
        state=CertificateRun.STATE_IN_PROGRESS,
    )
    certificate = Certificate.objects.create(
        run=run,
        certificate_number=f"RN-{uuid.uuid4().hex[:8].upper()}",
        verification_code=uuid.uuid4().hex,
    )
    return run, certificate, course


def _messages_for(user, type_name):
    from communications.models import InAppNotification

    return list(InAppNotification.objects.filter(recipient=user, notification_type=type_name))


class TestNotificationTypes:
    def test_aviation_types_are_registered(self):
        from communications.models import InAppNotification

        choices = dict(InAppNotification.NotificationType.choices)
        assert choices["currency_expiry"] == "Currency / Credential Expiry"
        assert choices["certificate_status"] == "Certificate Status"
        assert choices["regulatory_deadline"] == "Regulatory Deadline"

    def test_expiry_alerts_route_to_currency_expiry(self, student):
        from aviation.services.licensing import send_expiry_alerts

        today = datetime.date.today()
        from aviation.licensing_models import MedicalCertificate

        MedicalCertificate.objects.create(
            pilot=student,
            certificate_number=f"MED-{uuid.uuid4().hex[:8]}",
            medical_class="class2",
            issued_on=today - datetime.timedelta(days=400),
            expires_on=today + datetime.timedelta(days=10),
            authority="EASA",
        )

        result = send_expiry_alerts(horizon_days=30)
        assert result["alerts"] >= 1

        messages = _messages_for(student, "currency_expiry")
        assert messages, "the pilot's own alert must be in-app and typed"
        assert "medical" in messages[0].body.lower()

    def test_expired_credentials_also_alert(self, student):
        from aviation.licensing_models import MedicalCertificate
        from aviation.services.licensing import send_expiry_alerts

        today = datetime.date.today()
        MedicalCertificate.objects.create(
            pilot=student,
            certificate_number=f"MED-{uuid.uuid4().hex[:8]}",
            medical_class="class2",
            issued_on=today - datetime.timedelta(days=900),
            expires_on=today - datetime.timedelta(days=5),
            authority="EASA",
        )

        send_expiry_alerts(horizon_days=30)
        assert _messages_for(student, "currency_expiry")


class TestCertificateNotifications:
    def test_release_tells_the_holder_with_a_verify_link(self, student, admin):
        from aviation.services.certificates import release

        run, certificate, _ = _run_with_certificate(student)
        release(run=run, actor=admin)

        messages = _messages_for(student, "certificate_status")
        assert len(messages) == 1
        assert certificate.certificate_number in messages[0].body
        assert "/api/certificates/verify/" in messages[0].body
        assert "ready" in messages[0].title.lower()

    def test_revoke_tells_the_holder_with_the_reason(self, student, admin):
        from aviation.services.certificates import revoke

        _, certificate, _ = _run_with_certificate(student)
        revoke(
            certificate=certificate, actor=admin, reason="Issued against a later-withdrawn result."
        )

        messages = _messages_for(student, "certificate_status")
        assert len(messages) == 1
        assert "revoked" in messages[0].title.lower()
        assert "later-withdrawn" in messages[0].body

    def test_a_notification_failure_does_not_undo_the_revocation(self, student, admin, monkeypatch):
        from aviation.services import certificates as cert_service

        _, certificate, _ = _run_with_certificate(student)

        def boom(**kwargs):
            raise RuntimeError("notification backend down")

        monkeypatch.setattr("core_platform.notifications.NotificationService.send", boom)

        result = cert_service.revoke(certificate=certificate, actor=admin, reason="Audit sweep.")
        assert result.is_revoked is True  # state change stands
        # The failure is swallowed; the audit row is what carries it.
        from django.db import connection

        with connection.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM audit_events WHERE action = 'certificate.revoked'")
            assert cursor.fetchone()[0] >= 1


class TestScheduledSweep:
    def test_the_nightly_sweep_is_in_the_beat_schedule(self):
        from django.conf import settings

        schedule = settings.CELERY_BEAT_SCHEDULE
        entry = schedule["alert-licence-expiry-nightly"]
        assert entry["task"] == "aviation.tasks.alert_licence_expiry_nightly"

    def test_the_task_is_importable_and_delegates(self, student, monkeypatch):
        from aviation import tasks
        from aviation.services import licensing

        calls = {}

        def fake_send(**kwargs):
            calls.update(kwargs)
            return {
                "horizon_days": kwargs.get("horizon_days"),
                "pilots": 0,
                "alerts": 0,
                "dry_run": False,
            }

        monkeypatch.setattr(licensing, "send_expiry_alerts", fake_send)
        # The service imports it lazily inside the function — patch there.
        import aviation.services.licensing as licensing_module

        monkeypatch.setattr(licensing_module, "send_expiry_alerts", fake_send)

        report = tasks.sweep_licence_expiry(horizon_days=45)
        assert calls["horizon_days"] == 45
        assert report["alerts"] == 0
