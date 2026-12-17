"""
Shared fixtures for the Sprint 20 conformance suites.

The `enable_flags` fixture follows Sprint 19's pattern exactly, and for the same
reason: a suite that leaves every flag on can only ever test the happy path,
so "the flag off" — half the Definition of Done — would be untested.
"""

import uuid

import pytest

TEST_PASSWORD = "AviationTest123!"
TEST_DOMAIN = "test.localhost"

ALL_STATUSES = ("active", "completed")


def make_user(prefix, role, **extra):
    from accounts.models.custom_user import CustomUser

    return CustomUser.objects.create_user(
        email=f"{prefix}_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=extra.pop("first_name", prefix.title()),
        last_name=extra.pop("last_name", "Tester"),
        role=role,
        is_active=True,
        **extra,
    )


@pytest.fixture
def instructor():
    return make_user("instructor", "instructor")


@pytest.fixture
def student():
    return make_user("student", "student")


@pytest.fixture
def outsider():
    return make_user("outsider", "student")


@pytest.fixture
def institution():
    from academic.models.institution import Institution

    return Institution.objects.create(name="Standards Academy", short_name="SA")


@pytest.fixture
def term(institution):
    import datetime

    from academic.models.institution import AcademicSession, Term

    today = datetime.date.today()
    end = today.replace(year=today.year + 1)
    session = AcademicSession.objects.create(
        institution=institution,
        name="Autumn 2026",
        code="AUT2026",
        start_date=today,
        end_date=end,
    )
    return Term.objects.create(
        session=session,
        name="Term 1",
        code="T1",
        start_date=today,
        end_date=end,
        registration_open=today,
        registration_close=end,
        add_deadline=today,
        drop_deadline=end,
        grade_submission_deadline=end,
    )


@pytest.fixture
def course(institution):
    from academic.models.course import Course

    return Course.objects.create(
        institution=institution,
        code="AV101",
        title="Avionics",
    )


@pytest.fixture
def offering(course, term, instructor):
    from academic.models.course import CourseOffering

    return CourseOffering.objects.create(
        course=course,
        term=term,
        section="A",
        instructor=instructor,
    )


@pytest.fixture
def enrolled(student, offering):
    from academic.models.enrollment import Enrollment

    return Enrollment.objects.create(
        student=student,
        course_offering=offering,
        status="active",
    )


@pytest.fixture
def package(course):
    from academic.models.integrations import SCORMPackage

    return SCORMPackage.objects.create(
        course=course,
        title="Stall recognition",
        version="1.2",
        launch_file="index.html",
    )


@pytest.fixture
def package_2004(course):
    from academic.models.integrations import SCORMPackage

    return SCORMPackage.objects.create(
        course=course,
        title="Radio navigation (2004)",
        version="2004",
        launch_file="index.html",
    )


@pytest.fixture
def package_cmi5(course):
    from academic.models.integrations import SCORMPackage

    return SCORMPackage.objects.create(
        course=course,
        title="Instrument scan (cmi5)",
        version="cmi5",
        launch_file="index.html",
    )


@pytest.fixture
def connector():
    """
    A connector for ``provider_key``, owned by the calling test.

    This **upserts and resets** rather than inserting, and the reason is not
    tidiness. The ``test`` schema is the same physical schema the development
    tenant lives in: ``tests/conftest.py`` reuses it instead of creating a
    throwaway database, and ``manage.py seed_tenant_data --schema=test`` — the
    command the browser-verification pass runs — writes four authorised
    connectors into it. ``ToolConnector.provider_key`` is unique per tenant, so
    with that seed in place an ``INSERT`` here dies with ``UniqueViolation`` on
    a row the test has never seen.

    That is not hypothetical: it is how a clean ``-k tool_adapters`` run of 37
    passing tests became 16 failures inside the full suite. Worse than the
    crash, a *seeded* connector is authorised and scoped to a seeded offering,
    so the endpoint under test answers 404 where the test demanded 403 — the
    assertion fails for a reason that has nothing to do with the code path it
    is aiming at.

    So every test states the state it needs instead of inheriting it: kind,
    authorisation and scope are all written on every call.
    """

    def _make(provider_key="gdrive", *, authorised=True, kind=None, linked_to=None):
        from standards.models import ToolConnector, ToolConnectorLink

        row, _ = ToolConnector.objects.get_or_create(provider_key=provider_key)
        row.kind = kind or ToolConnector.Kind.DOCUMENT_LIBRARY
        row.is_authorised = authorised
        row.save(update_fields=["kind", "is_authorised", "updated_at"])

        row.offerings.all().delete()
        if linked_to is not None:
            ToolConnectorLink.objects.create(connector=row, course_offering=linked_to)
        return row

    return _make


@pytest.fixture
def enable_flags():
    """``enable_flags(scorm=True, cmi5=True, aicc=True, xapi=True, tools=True)``.

    Only the flags named are touched, so a test can leave the rest dark.
    """
    from ai.models import FeatureFlag

    def _enable(**flags):
        keys = {
            "scorm": "standards.scorm",
            "cmi5": "standards.cmi5",
            "aicc": "standards.aicc",
            "xapi": "standards.xapi",
            "tools": "standards.tools",
        }
        for name, key in keys.items():
            if name not in flags:
                continue
            FeatureFlag.objects.update_or_create(
                key=key,
                scope="global",
                defaults={
                    "enabled": bool(flags[name]),
                    "rollout_percentage": 100,
                    "roles": [],
                    "description": "Phase 4 Sprint 20",
                },
            )
        return None

    return _enable
