"""
Sprint 3 tests — Identity hardening & security baseline (Unified Upgrade).

Covers PHASE-1-FOUNDATION.md Sprint 3 deliverables implemented here:

1. Audit-trail viewer API (AUDIT_VIEW) with filters.
2. Tamper-evidence verification: chained-hash linkage + payload integrity
   (acceptance criterion: "audit entries tamper-evident").
3. SIEM export (AUDIT_EXPORT, NDJSON, audited).
4. Login lockout: repeated failures lock the account even for correct
   passwords; recovery after the window / on success. All four auth paths
   (success, failure, lockout, recovery) exercised.
5. Zero-trust pipeline: deny-by-default for anonymous API access, public
   allowlist stays open, authenticated authorization denials (403) land in
   the immutable audit trail as `security.access_denied`.
"""
import json
import time
import uuid

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

AUDIT_URL = "/api/audit/events/"
VERIFY_URL = "/api/audit/events/verify/"
EXPORT_URL = "/api/audit/export/"
LOGIN_URL = "/api/auth/login/"


def _user(prefix, role, **extra):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=prefix.title(),
        last_name="Sprint3",
        role=role,
        is_active=True,
        **extra,
    )


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


def _write_audit(action, actor=None, **meta):
    from core_platform.audit import AuditLogger, AuditEventSeverity

    actor = actor or _user("aud", "student")
    event = AuditLogger().log(
        actor=actor,
        action=action,
        target_type="test",
        target_id=actor.id,
        severity=AuditEventSeverity.INFO,
        metadata=meta or None,
    )
    return event


def _clear_login_rate_limit():
    """Reset the RATE LIMITERS between attempts — but NOT the lockout counter,
    which must persist across attempts. Exact keys (verified against Redis):
    - fixed-window decorator bucket for login = login + path + user
      ("anonymous" for anonymous) + ip, wrapped as rl:<bucket>:<window_start>
    - DRF AnonRateThrottle history: throttle_anon_<ip>
    The lockout counter (login-fail:public:<email>[:locked]) is left alone.
    Note: the per-test autouse cache.clear() would also reset lockout counters,
    so this helper only runs *inside* a single test to keep lockout state."""
    window = 300
    window_start = int(time.time()) // window * window
    cache.delete(f"rl:login:/api/auth/login/:anonymous:127.0.0.1:{window_start}")
    cache.delete("throttle_anon_127.0.0.1")


def _locked_key(email):
    return f"login-fail:public:{email}"


# ── 1. Audit-trail viewer ────────────────────────────────────────────────────

class TestAuditViewer:
    def test_institution_admin_can_view_student_cannot(self, db):
        student = _user("stu", "student")
        admin = _user("adm", "institution_admin")
        assert _client(student).get(AUDIT_URL).status_code == 403
        r = _client(admin).get(AUDIT_URL)
        assert r.status_code == 200, r.data
        assert "results" in r.data

    def test_events_listed_newest_first_and_filterable(self, db):
        from communications.models import AuditEvent

        admin = _user("adm", "institution_admin")
        _write_audit("test.alpha", actor=admin)
        _write_audit("test.beta", actor=admin)
        _write_audit("test.alpha", actor=admin)

        r = _client(admin).get(AUDIT_URL)
        actions = [row["action"] for row in r.data["results"]]
        assert actions.count("test.alpha") == 2 and "test.beta" in actions

        r = _client(admin).get(AUDIT_URL, {"action": "test.beta"})
        assert [row["action"] for row in r.data["results"]] == ["test.beta"]

        r = _client(admin).get(AUDIT_URL, {"actor_email": admin.email[:8]})
        assert all(row["actor_email"] == admin.email for row in r.data["results"])
        assert AuditEvent.objects.count() >= 3

    def test_anonymous_is_rejected(self, db):
        # DRF SessionAuthentication answers 403 (no WWW-Authenticate) for
        # anonymous requests — either 401/403 is a valid rejection.
        assert APIClient(SERVER_NAME=TEST_DOMAIN).get(AUDIT_URL).status_code in (401, 403)


# ── 2. Tamper-evidence verification ────────────────────────────────────────

class TestAuditChainVerification:
    def test_intact_chain_verifies(self, db):
        admin = _user("adm", "institution_admin")
        for i in range(3):
            _write_audit(f"test.chain.{i}", actor=admin)

        r = _client(admin).get(VERIFY_URL)
        assert r.status_code == 200, r.data
        assert r.data["valid"] is True, r.data
        assert r.data["checked"] >= 3
        assert r.data["broken_linkage"] == []
        assert r.data["unverified_payload"] == []

    def test_tampered_payload_detected(self, db):
        from communications.models import AuditEvent

        admin = _user("adm", "institution_admin")
        _write_audit("test.tamper.me", actor=admin)
        victim = AuditEvent.objects.order_by("-id").first()

        # In-place edit behind the audit layer's back — must be detected.
        AuditEvent.objects.filter(id=victim.id).update(metadata={"evil": True})

        r = _client(admin).get(VERIFY_URL)
        assert r.data["valid"] is False
        assert victim.id in r.data["unverified_payload"]

    def test_broken_linkage_detected(self, db):
        from communications.models import AuditEvent

        admin = _user("adm", "institution_admin")
        _write_audit("test.link.one", actor=admin)
        _write_audit("test.link.two", actor=admin)
        later = AuditEvent.objects.order_by("-id").first()

        AuditEvent.objects.filter(id=later.id).update(previous_hash="genesis")

        r = _client(admin).get(VERIFY_URL)
        assert r.data["valid"] is False
        assert later.id in r.data["broken_linkage"]

    def test_verify_is_itself_audited(self, db):
        from communications.models import AuditEvent

        admin = _user("adm", "institution_admin")
        _client(admin).get(VERIFY_URL)
        assert AuditEvent.objects.filter(
            action="audit.trail_verified", actor_id=admin.id
        ).exists()


# ── 3. SIEM export ──────────────────────────────────────────────────────────

class TestSiemExport:
    def test_export_requires_audit_export_permission(self, db):
        # institution_admin holds audit.view but NOT audit.export.
        institution_admin = _user("adm", "institution_admin")
        platform_admin = _user("pa", "platform_admin")
        student = _user("stu", "student")

        assert _client(student).get(EXPORT_URL).status_code == 403
        assert _client(institution_admin).get(EXPORT_URL).status_code == 403
        assert _client(platform_admin).get(EXPORT_URL).status_code == 200

    def test_export_streams_parseable_ndjson(self, db):
        admin = _user("pa", "platform_admin")
        _write_audit("test.export.row", actor=admin)

        r = _client(admin).get(EXPORT_URL)
        assert r.status_code == 200
        assert r["Content-Type"].startswith("application/x-ndjson")
        lines = [line for line in r.content.decode().splitlines() if line.strip()]
        assert lines, "export must contain at least one event"
        parsed = [json.loads(line) for line in lines]
        assert any(p["action"] == "test.export.row" for p in parsed)
        assert all("event_hash" in p for p in parsed)

    def test_export_is_itself_audited(self, db):
        from communications.models import AuditEvent

        admin = _user("pa", "platform_admin")
        _client(admin).get(EXPORT_URL)
        assert AuditEvent.objects.filter(
            action="audit.trail_exported", actor_id=admin.id
        ).exists()


# ── 4. Login lockout — all four auth paths ────────────────────────────────

class TestLoginLockout:
    def _attempt(self, email, password):
        _clear_login_rate_limit()
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        return c.post(LOGIN_URL, {"email": email, "password": password},
                      format="json")

    def test_login_success(self, db):
        from communications.models import AuditEvent

        user = _user("locky", "student")
        r = self._attempt(user.email, TEST_PASSWORD)
        assert r.status_code == 200, r.data
        assert AuditEvent.objects.filter(
            action="auth.login_success", actor_id=user.id
        ).exists()

    def test_login_failure_is_401_and_audited(self, db):
        from communications.models import AuditEvent

        user = _user("locky", "student")
        r = self._attempt(user.email, "WrongPassword1!")
        assert r.status_code == 401
        assert AuditEvent.objects.filter(
            action="auth.login_failure", actor_email=user.email
        ).exists()

    def test_lockout_after_five_failures_even_with_correct_password(self, db):
        user = _user("locky", "student")

        # Four wrong attempts → plain 401s.
        for _ in range(4):
            r = self._attempt(user.email, "WrongPassword1!")
            assert r.status_code == 401

        # Fifth failure crosses the threshold → locked.
        r = self._attempt(user.email, "WrongPassword1!")
        assert r.status_code == 423, r.data

        # Correct credentials are refused while the lockout is active.
        r = self._attempt(user.email, TEST_PASSWORD)
        assert r.status_code == 423, "lockout must refuse correct passwords too"

    def test_recovery_after_lockout_window(self, db):
        from communications.models import AuditEvent

        user = _user("locky", "student")
        for _ in range(5):
            self._attempt(user.email, "WrongPassword1!")
        assert self._attempt(user.email, TEST_PASSWORD).status_code == 423

        # Simulate the lockout window elapsing.
        cache.delete(f"{_locked_key(user.email)}:locked")

        r = self._attempt(user.email, TEST_PASSWORD)
        assert r.status_code == 200, r.data
        assert AuditEvent.objects.filter(
            action="auth.login_success", actor_id=user.id
        ).exists()

        # Success cleared the counter — a fresh failure starts from scratch.
        r = self._attempt(user.email, "WrongPassword1!")
        assert r.status_code == 401
        from django.core.cache import cache as c2
        assert c2.get(_locked_key(user.email)) == 1, "counter must reset after success"

    def test_lockout_is_per_account(self, db):
        victim = _user("victim", "student")
        bystander = _user("bystander", "student")
        for _ in range(5):
            self._attempt(victim.email, "WrongPassword1!")
        # A different account on the same IP is unaffected.
        assert self._attempt(bystander.email, TEST_PASSWORD).status_code == 200


# ── 5. Zero-trust pipeline ────────────────────────────────────────────────

class TestZeroTrustPipeline:
    def test_public_endpoints_stay_open_anonymously(self, db):
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        assert c.get("/api/auth/csrf/").status_code == 200
        assert c.get("/api/platform-info/").status_code == 200

    def test_protected_endpoints_deny_anonymous(self, db):
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        assert c.get("/api/auth/me/").status_code in (401, 403)
        assert c.get("/api/courses/").status_code in (401, 403)

    def test_authenticated_denials_are_audited(self, db):
        from communications.models import AuditEvent

        student = _user("stu", "student")
        r = _client(student).get("/api/admin/users/")
        assert r.status_code == 403

        event = AuditEvent.objects.filter(
            action="security.access_denied", actor_id=student.id
        ).order_by("-id").first()
        assert event is not None, "403 deny decisions must be audited"
        assert event.target_id == "/api/admin/users/"
        assert event.metadata["method"] == "GET"

    def test_allowlisted_login_is_not_blocked_by_the_gate(self, db):
        # Wrong credentials still reach the view (401 from the view itself,
        # with the login-failure audit) — the middleware never hides it.
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        r = c.post(LOGIN_URL, {"email": "ghost@example.edu", "password": "nope"},
                   format="json")
        assert r.status_code == 401
