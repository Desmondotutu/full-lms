"""
Sprint 2 tests — User management, audited Login As, MCP discovery, GDPR.

Covers the Unified Upgrade Sprint 2 deliverables (PHASE-1-FOUNDATION.md):

1. User lifecycle: CSV bulk import, deactivation vs. permanent deletion,
   FERPA access logging on education-record views.
2. Login As with a MANDATORY reason, session switch/restore, and immutable
   audit-trail entries (who / whose account / when / why).
3. MCP-style read-only user discovery, permission-scoped and field-allowlisted.
4. GDPR: admin-captured consent (POST /students/{id}/consent/) and the
   legal-hold exception that blocks erasure while records must be retained.
"""

import uuid

from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

USERS_URL = "/api/admin/users/"
LOGIN_URL = "/api/auth/login/"
ME_URL = "/api/auth/me/"
LOGIN_AS_EXIT_URL = "/api/auth/login-as/exit/"
MCP_USERS_URL = "/api/mcp/users/"


def _user(prefix, role, **extra):
    suffix = uuid.uuid4().hex[:8]
    fields = dict(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=prefix.title(),
        last_name="Sprint2",
        role=role,
        is_active=True,
    )
    fields.update(extra)
    return CustomUser.objects.create_user(**fields)


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


def _session_client(user):
    """Real session-authenticated client (needed for Login As flows, which
    swap the session user — force_authenticate would mask that)."""
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    r = c.post(LOGIN_URL, {"email": user.email, "password": TEST_PASSWORD}, format="json")
    assert r.status_code == 200, r.data
    return c


def _last_audit(action, **filters):
    from communications.models import AuditEvent

    return AuditEvent.objects.filter(action=action, **filters).order_by("-id").first()


# ── 1. User lifecycle ────────────────────────────────────────────────────────


class TestUserLifecycle:
    def test_json_import_creates_users_with_unusable_password(self, db):
        admin = _user("ua", "institution_admin")
        r = _client(admin).post(
            USERS_URL + "import/",
            {
                "rows": [
                    {
                        "email": "one@example.edu",
                        "first_name": "One",
                        "last_name": "Row",
                        "role": "student",
                    },
                    {
                        "email": "two@example.edu",
                        "first_name": "Two",
                        "last_name": "Row",
                        "role": "examiner",
                    },
                ]
            },
            format="json",
        )
        assert r.status_code == 200, r.data
        assert r.data["created_count"] == 2 and r.data["error_count"] == 0
        user = CustomUser.objects.get(email="one@example.edu")
        assert user.role == "student" and user.is_active
        assert not user.has_usable_password(), "credentials must arrive via invite"

    def test_csv_multipart_import(self, db):
        admin = _user("ua", "institution_admin")
        csv_text = (
            "email,first_name,last_name,role\n"
            "csv1@example.edu,Csv,One,student\n"
            "csv2@example.edu,Csv,Two,instructor\n"
        )
        upload = SimpleUploadedFile("users.csv", csv_text.encode("utf-8"), content_type="text/csv")
        r = _client(admin).post(USERS_URL + "import/", {"file": upload}, format="multipart")
        assert r.status_code == 200, r.data
        assert r.data["created_count"] == 2
        assert CustomUser.objects.filter(email="csv1@example.edu").exists()

    def test_import_reports_invalid_rows_individually(self, db):
        admin = _user("ua", "institution_admin")
        _user("existing", "student")  # occupies a random email; dupe check via explicit insert
        CustomUser.objects.create_user(
            email="dup@example.edu",
            password=TEST_PASSWORD,
            first_name="Dup",
            last_name="User",
            role="student",
            is_active=True,
        )
        r = _client(admin).post(
            USERS_URL + "import/",
            {
                "rows": [
                    {"email": "not-an-email", "first_name": "Bad", "last_name": "Mail"},
                    {
                        "email": "ok@example.edu",
                        "first_name": "Good",
                        "last_name": "Row",
                        "role": "ninja",
                    },
                    {"email": "dup@example.edu", "first_name": "Dup", "last_name": "User"},
                    {
                        "email": "fine@example.edu",
                        "first_name": "Fine",
                        "last_name": "Row",
                        "role": "student",
                    },
                ]
            },
            format="json",
        )
        assert r.status_code == 200
        assert r.data["created_count"] == 1
        assert r.data["error_count"] == 3
        rows = {e["email"]: e["errors"] for e in r.data["errors"]}
        assert any("email" in msg for msg in rows["not-an-email"])
        assert any("role" in msg for msg in rows["ok@example.edu"])
        assert any("exists" in msg for msg in rows["dup@example.edu"])

    def test_import_requires_permission(self, db):
        instructor = _user("ui", "instructor")
        r = _client(instructor).post(USERS_URL + "import/", {"rows": []}, format="json")
        assert r.status_code in (403, 401)

    def test_import_is_audited(self, db):
        admin = _user("ua", "institution_admin")
        _client(admin).post(
            USERS_URL + "import/",
            {
                "rows": [
                    {
                        "email": "aud@example.edu",
                        "first_name": "Aud",
                        "last_name": "It",
                        "role": "student",
                    },
                ]
            },
            format="json",
        )
        event = _last_audit("user.bulk_imported", actor_id=admin.id)
        assert event is not None
        assert event.metadata.get("created") == 1

    def test_destroy_deactivates_by_default(self, db):
        admin = _user("adm", "institution_admin")
        student = _user("stu", "student")
        r = _client(admin).delete(USERS_URL + f"{student.id}/")
        assert r.status_code == 204
        student.refresh_from_db()
        assert student.is_active is False, "default DELETE must deactivate, not delete"
        assert CustomUser.objects.filter(id=student.id).exists()
        assert _last_audit("user.deactivated", actor_id=admin.id) is not None

    def test_deactivated_user_cannot_login(self, db):
        admin = _user("adm", "institution_admin")
        student = _user("stu", "student")
        _client(admin).delete(USERS_URL + f"{student.id}/")
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        r = c.post(LOGIN_URL, {"email": student.email, "password": TEST_PASSWORD}, format="json")
        assert r.status_code == 401

    def test_permanent_delete_is_platform_admin_only(self, db):
        institution_admin = _user("adm", "institution_admin")
        platform_admin = _user("pa", "platform_admin")
        s1 = _user("s1", "student")
        s2 = _user("s2", "student")

        r = _client(institution_admin).delete(USERS_URL + f"{s1.id}/?permanent=true")
        assert r.status_code == 403, "tenant admins must not hard-delete"
        assert CustomUser.objects.filter(id=s1.id).exists()

        r = _client(platform_admin).delete(USERS_URL + f"{s2.id}/?permanent=true")
        assert r.status_code == 204
        assert not CustomUser.objects.filter(id=s2.id).exists()
        assert _last_audit("user.deleted", actor_id=platform_admin.id) is not None

    def test_cannot_deactivate_or_delete_yourself(self, db):
        admin = _user("adm", "institution_admin")
        r = _client(admin).delete(USERS_URL + f"{admin.id}/")
        assert r.status_code == 400

    def test_retrieve_is_ferpa_audited(self, db):
        admin = _user("adm", "institution_admin")
        student = _user("stu", "student")
        r = _client(admin).get(USERS_URL + f"{student.id}/")
        assert r.status_code == 200
        event = _last_audit("user.record_accessed", actor_id=admin.id)
        assert event is not None and str(event.target_id) == str(student.id)

    def test_legal_hold_field_defaults_false_and_is_exposed(self, db):
        admin = _user("adm", "institution_admin")
        student = _user("stu", "student")
        assert student.legal_hold is False
        r = _client(admin).patch(USERS_URL + f"{student.id}/", {"legal_hold": True}, format="json")
        assert r.status_code == 200, r.data
        student.refresh_from_db()
        assert student.legal_hold is True


# ── 2. Login As ──────────────────────────────────────────────────────────────


class TestLoginAs:
    def test_reason_is_mandatory(self, db):
        admin = _user("adm", "institution_admin")
        student = _user("stu", "student")
        c = _session_client(admin)
        r = c.post(USERS_URL + f"{student.id}/login-as/", {}, format="json")
        assert r.status_code == 400 and "reason" in r.data
        r = c.post(USERS_URL + f"{student.id}/login-as/", {"reason": "hi"}, format="json")
        assert r.status_code == 400

    def test_requires_manage_users_permission(self, db):
        instructor = _user("ins", "instructor")
        student = _user("stu", "student")
        r = _client(instructor).post(
            USERS_URL + f"{student.id}/login-as/", {"reason": "curiosity"}, format="json"
        )
        assert r.status_code in (403, 401)

    def test_login_as_switches_session_and_me_reports_it(self, db):
        admin = _user("adm", "institution_admin")
        student = _user("stu", "student")
        c = _session_client(admin)
        r = c.post(
            USERS_URL + f"{student.id}/login-as/", {"reason": "support ticket #4711"}, format="json"
        )
        assert r.status_code == 200, r.data

        me = c.get(ME_URL)
        assert me.status_code == 200
        assert me.data["id"] == student.id, "session must now be the student"
        assert me.data["impersonation"]["original_email"] == admin.email
        assert me.data["impersonation"]["reason"] == "support ticket #4711"

    def test_login_as_is_audited_with_who_whose_when_why(self, db):
        admin = _user("adm", "institution_admin")
        student = _user("stu", "student")
        c = _session_client(admin)
        r = c.post(
            USERS_URL + f"{student.id}/login-as/",
            {"reason": "reproduce gradebook bug"},
            format="json",
        )
        assert r.status_code == 200

        event = _last_audit("auth.login_as", actor_id=admin.id)
        assert event is not None, "Login As MUST write an audit entry"
        assert str(event.target_id) == str(student.id)
        assert event.metadata["why"] == "reproduce gradebook bug"
        assert event.metadata["whose_account"] == student.email

    def test_exit_restores_original_session(self, db):
        admin = _user("adm", "institution_admin")
        student = _user("stu", "student")
        c = _session_client(admin)
        c.post(
            USERS_URL + f"{student.id}/login-as/", {"reason": "support ticket #8"}, format="json"
        )
        r = c.post(LOGIN_AS_EXIT_URL, format="json")
        assert r.status_code == 200, r.data

        me = c.get(ME_URL)
        assert me.data["id"] == admin.id, "exit must restore the admin session"
        assert "impersonation" not in me.data
        assert _last_audit("auth.login_as_exit", actor_id=admin.id) is not None

    def test_exit_without_active_session_is_400(self, db):
        admin = _user("adm", "institution_admin")
        c = _session_client(admin)
        r = c.post(LOGIN_AS_EXIT_URL, format="json")
        assert r.status_code == 400

    def test_cannot_target_yourself(self, db):
        admin = _user("adm", "institution_admin")
        c = _session_client(admin)
        r = c.post(USERS_URL + f"{admin.id}/login-as/", {"reason": "self loop"}, format="json")
        assert r.status_code == 400

    def test_cannot_nest_login_as(self, db):
        admin = _user("adm", "institution_admin")
        s1 = _user("s1", "student")
        s2 = _user("s2", "student")
        c = _session_client(admin)
        assert (
            c.post(
                USERS_URL + f"{s1.id}/login-as/", {"reason": "first hop"}, format="json"
            ).status_code
            == 200
        )
        r = c.post(USERS_URL + f"{s2.id}/login-as/", {"reason": "second hop"}, format="json")
        # The session now belongs to the impersonated student, so the RBAC
        # gate (403) fires before the nesting guard (400) — both are safe.
        assert r.status_code in (400, 403)

    def test_institution_admin_cannot_impersonate_platform_admin(self, db):
        institution_admin = _user("adm", "institution_admin")
        platform_admin = _user("pa", "platform_admin")
        c = _session_client(institution_admin)
        r = c.post(
            USERS_URL + f"{platform_admin.id}/login-as/",
            {"reason": "escalation attempt"},
            format="json",
        )
        assert r.status_code == 403

    def test_cannot_impersonate_inactive_user(self, db):
        admin = _user("adm", "institution_admin")
        ghost = _user("gh", "student", is_active=False)
        c = _session_client(admin)
        r = c.post(USERS_URL + f"{ghost.id}/login-as/", {"reason": "ghost hop"}, format="json")
        assert r.status_code == 400


# ── 3. MCP user discovery ────────────────────────────────────────────────────


class TestMcpUserDiscovery:
    def test_requires_view_users_permission(self, db):
        student = _user("stu", "student")
        r = _client(student).get(MCP_USERS_URL)
        assert r.status_code == 403

    def test_returns_allowlisted_fields_only(self, db):
        admin = _user("adm", "institution_admin")
        student = _user("stu", "student")
        r = _client(admin).get(MCP_USERS_URL)
        assert r.status_code == 200, r.data
        entry = next(u for u in r.data["results"] if u["id"] == student.id)
        assert set(entry.keys()) == {"id", "display_name", "email", "role", "is_active"}
        assert "phone" not in str(entry).lower()

    def test_query_and_limit(self, db):
        admin = _user("adm", "institution_admin")
        needle = _user("needle", "student", first_name="Zebra")
        _user("noise", "instructor", first_name="Horse")
        r = _client(admin).get(MCP_USERS_URL, {"q": "Zebra"})
        ids = [u["id"] for u in r.data["results"]]
        assert needle.id in ids
        r = _client(admin).get(MCP_USERS_URL, {"limit": "51"})
        assert r.data["limit"] == 50, "result cap must clamp to 50"

    def test_access_is_audited(self, db):
        admin = _user("adm", "institution_admin")
        _client(admin).get(MCP_USERS_URL, {"q": "anything"})
        event = _last_audit("directory.accessed", actor_id=admin.id)
        assert event is not None and event.metadata["q"] == "anything"


# ── 4. GDPR — captured consent + legal hold ─────────────────────────────────


class TestGdprSprint2:
    def test_admin_captures_consent_for_student(self, db):
        from accounts.models.privacy import ConsentRecord

        admin = _user("adm", "institution_admin")
        student = _user("stu", "student")
        r = _client(admin).post(
            f"/api/students/{student.id}/consent/",
            {"purpose": "third_party_sharing", "granted": True},
            format="json",
        )
        assert r.status_code == 200, r.data
        record = ConsentRecord.objects.get(user=student, purpose="third_party_sharing")
        assert record.granted is True and record.source == "admin"
        event = _last_audit("privacy.consent_changed", actor_id=admin.id)
        assert event is not None
        assert event.metadata["captured_for"] == student.email

    def test_captured_consent_requires_permission(self, db):
        student = _user("stu", "student")
        other = _user("oth", "student")
        r = _client(student).post(
            f"/api/students/{other.id}/consent/",
            {"purpose": "analytics", "granted": True},
            format="json",
        )
        assert r.status_code == 403

    def test_captured_consent_validates_purpose(self, db):
        admin = _user("adm", "institution_admin")
        student = _user("stu", "student")
        r = _client(admin).post(
            f"/api/students/{student.id}/consent/",
            {"purpose": "brain_upload", "granted": True},
            format="json",
        )
        assert r.status_code == 400

    def test_legal_hold_blocks_erasure(self, db):
        from accounts.models.privacy import PrivacyRequest

        admin = _user("adm", "institution_admin")
        student = _user("stu", "student", legal_hold=True)
        preq = PrivacyRequest.objects.create(
            user=student, request_type="erasure", reason="please forget me"
        )
        r = _client(admin).post(
            f"/api/privacy/requests/{preq.id}/review/",
            {"action": "approve", "note": "ok"},
            format="json",
        )
        assert r.status_code == 409, r.data
        preq.refresh_from_db()
        student.refresh_from_db()
        assert preq.status == "pending", "blocked request must return to the queue"
        assert student.first_name != "Redacted", "no anonymization under legal hold"
        assert CustomUser.objects.filter(id=student.id, email=student.email).exists()

    def test_erasure_without_legal_hold_still_completes(self, db):
        from accounts.models.privacy import PrivacyRequest

        admin = _user("adm", "institution_admin")
        student = _user("stu", "student")  # no legal hold
        preq = PrivacyRequest.objects.create(
            user=student, request_type="erasure", reason="please forget me"
        )
        r = _client(admin).post(
            f"/api/privacy/requests/{preq.id}/review/",
            {"action": "approve", "note": "ok"},
            format="json",
        )
        assert r.status_code == 200, r.data
        preq.refresh_from_db()
        assert preq.status == "completed"
        student.refresh_from_db()
        assert student.first_name == "Redacted"
        assert student.email.startswith("erased-")
