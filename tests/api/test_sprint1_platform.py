"""
Sprint 1 tests — Platform skeleton, RBAC, flags, AI provider registry.

Covers the Unified Upgrade Sprint 1 deliverables that touch this codebase:

1. RBAC: the dedicated examiner role with the certificate separation of
   duties (examiners record results, admins alone approve certificates).
2. Feature flags: scope precedence (tenant > institution > global), global
   kill switch, role restriction, deterministic percentage rollout, and the
   fail-closed default (no flag row = dark).
3. AI provider registry: AES-256-GCM key encryption at rest, write-only key
   semantics via the API, fingerprint exposure, RBAC gating (403 for
   non-admins), and audit logging.
4. API versioning: /api/schema/ publishes OpenAPI 3.1 for the new endpoints.
"""

import uuid

import pytest
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

PROVIDERS_URL = "/api/ai-providers/"
FLAGS_URL = "/api/feature-flags/"


def _user(prefix, role, **extra):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=prefix.title(),
        last_name="Sprint1",
        role=role,
        is_active=True,
        **extra,
    )


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


# ── 1. RBAC — examiner role & certificate separation of duties ──────────────


class TestExaminerRole:
    def test_examiner_role_is_recognized(self, db):
        user = _user("examiner", "examiner")
        assert user.role == "examiner"

    def test_examiner_can_record_results_but_never_approve(self, db):
        from core_platform.rbac import Permission, has_permission

        user = _user("examiner", "examiner")
        assert has_permission(user, Permission.CERTIFICATE_RECORD_RESULTS)
        assert has_permission(user, Permission.CERTIFICATE_VIEW)
        assert not has_permission(
            user, Permission.CERTIFICATE_APPROVE
        ), "Examiners must never release certificates (master plan §7)"

    def test_only_admins_hold_certificate_approve(self, db):
        from core_platform.rbac import Permission, has_permission

        admin = _user("certadmin", "institution_admin")
        instructor = _user("certinstr", "instructor")
        student = _user("certstud", "student")
        examiner = _user("certexam", "examiner")

        assert has_permission(admin, Permission.CERTIFICATE_APPROVE)
        for user in (instructor, student, examiner):
            assert not has_permission(
                user, Permission.CERTIFICATE_APPROVE
            ), f"{user.role} must not hold certificate.approve"

    def test_certificate_permissions_are_additive_only(self, db):
        """Existing grants must not have been disturbed by Sprint 1 additions."""
        from core_platform.rbac import Permission, has_permission

        instructor = _user("addinstr", "instructor")
        student = _user("addstud", "student")
        assert has_permission(instructor, Permission.COURSE_EDIT)
        assert has_permission(instructor, Permission.ASSESSMENT_GRADE)
        assert has_permission(student, Permission.GRADEBOOK_VIEW)
        assert not has_permission(student, Permission.COURSE_EDIT)

    def test_permission_matrix_includes_examiner(self):
        from core_platform.rbac import permission_matrix

        matrix = permission_matrix()
        assert "examiner" in matrix
        assert "certificate.record_results" in matrix["examiner"]
        assert "certificate.approve" not in matrix["examiner"]


# ── 2. Feature flags — engine + API ─────────────────────────────────────────


@pytest.fixture
def flags_setup(db):
    """A tenant-scope identifier for feature-flag precedence tests.

    Single-app install: there is no Tenant model. The flag engine treats the
    tenant scope as an opaque id, so a simple stand-in object with a ``pk``
    is all these tests need."""
    from types import SimpleNamespace

    return {"tenant": SimpleNamespace(pk=1001)}


class TestFeatureFlagEngine:
    KEY = "sprint1.dummy_capability"

    def _flag(self, key, **kwargs):
        from ai.models import FeatureFlag

        return FeatureFlag.objects.create(key=key, **kwargs)

    def test_no_flag_row_is_dark(self, db, flags_setup):
        from ai.flags import flag_decision

        user = _user("flaguser", "student")
        decision = flag_decision(self.KEY, user=user, tenant=flags_setup["tenant"])
        assert decision.enabled is False
        assert decision.reason == "no_flag_row"

    def test_global_enabled_flag_lights_up(self, db, flags_setup):
        from ai.flags import flag_decision

        user = _user("flaguser", "student")
        self._flag(self.KEY, scope="global", enabled=True)
        decision = flag_decision(self.KEY, user=user, tenant=flags_setup["tenant"])
        assert decision.enabled is True
        assert decision.reason == "enabled"

    def test_global_kill_switch_overrides_tenant_enable(self, db, flags_setup):
        from ai.flags import flag_decision

        user = _user("flaguser", "student")
        self._flag(self.KEY, scope="global", enabled=False)
        self._flag(
            self.KEY,
            scope="tenant",
            scope_id=flags_setup["tenant"].pk,
            enabled=True,
        )
        decision = flag_decision(self.KEY, user=user, tenant=flags_setup["tenant"])
        assert decision.enabled is False
        assert decision.reason == "global_kill_switch"

    def test_tenant_scope_wins_over_global(self, db, flags_setup):
        from ai.flags import flag_decision

        user = _user("flaguser", "student")
        self._flag(self.KEY, scope="global", enabled=True)
        self._flag(
            self.KEY,
            scope="tenant",
            scope_id=flags_setup["tenant"].pk,
            enabled=True,
        )
        decision = flag_decision(self.KEY, user=user, tenant=flags_setup["tenant"])
        assert decision.enabled is True
        assert decision.matched_scope == "tenant"

    def test_tenant_disable_masks_global_enable(self, db, flags_setup):
        """A specific disabled row masks a broader enabled row (flags.py #3)."""
        from ai.flags import flag_decision

        user = _user("flaguser", "student")
        self._flag(self.KEY, scope="global", enabled=True)
        self._flag(
            self.KEY,
            scope="tenant",
            scope_id=flags_setup["tenant"].pk,
            enabled=False,
        )
        decision = flag_decision(self.KEY, user=user, tenant=flags_setup["tenant"])
        assert decision.enabled is False
        assert decision.matched_scope == "tenant"

    def test_role_restriction(self, db, flags_setup):
        from ai.flags import flag_decision

        student = _user("flagstud", "student")
        admin = _user("flagadmin", "institution_admin")
        self._flag(self.KEY, scope="global", enabled=True, roles=["institution_admin"])

        assert flag_decision(self.KEY, user=student, tenant=flags_setup["tenant"]).enabled is False
        assert flag_decision(self.KEY, user=admin, tenant=flags_setup["tenant"]).enabled is True

    def test_percentage_rollout_is_deterministic(self, db, flags_setup):
        from ai.flags import flag_decision

        user = _user("flagstud", "student")
        flag = self._flag(self.KEY, scope="global", enabled=True, rollout_percentage=0)

        assert flag_decision(self.KEY, user=user).enabled is False

        # Full rollout flips the SAME row — the per-user bucket stays stable.
        flag.rollout_percentage = 100
        flag.save()
        first = flag_decision(self.KEY, user=user)
        second = flag_decision(self.KEY, user=user)
        assert first.enabled and second.enabled
        assert (
            first.percentage_bucket == second.percentage_bucket
        ), "bucket must be stable across calls"

    def test_is_enabled_convenience(self, db, flags_setup):
        from ai.flags import is_enabled

        user = _user("flaguser", "student")
        assert is_enabled(self.KEY, user=user) is False
        self._flag(self.KEY, scope="global", enabled=True)
        assert is_enabled(self.KEY, user=user) is True


class TestFeatureFlagAPI:
    def test_evaluate_endpoint_explains_decision(self, db, flags_setup):
        from ai.models import FeatureFlag

        user = _user("flagstud", "student")
        FeatureFlag.objects.create(key="sprint1.demo", scope="global", enabled=True)
        r = _client(user).get(FLAGS_URL + "evaluate/", {"key": "sprint1.demo"})
        assert r.status_code == 200, r.data
        assert r.data["enabled"] is True
        assert r.data["reason"] == "enabled"

    def test_student_cannot_create_flag(self, db, flags_setup):
        user = _user("flagstud", "student")
        r = _client(user).post(
            FLAGS_URL,
            {
                "key": "sprint1.sneaky",
                "scope": "global",
                "enabled": True,
            },
            format="json",
        )
        assert r.status_code in (403, 401)

    def test_admin_can_create_and_toggle_flag(self, db, flags_setup):
        admin = _user("flagadmin", "institution_admin")
        c = _client(admin)

        r = c.post(
            FLAGS_URL,
            {
                "key": "sprint1.admin_demo",
                "scope": "global",
                "enabled": True,
                "description": "dark-deploy dummy",
            },
            format="json",
        )
        assert r.status_code == 201, r.data
        flag_id = r.data["id"]

        off = c.patch(FLAGS_URL + f"{flag_id}/", {"enabled": False}, format="json")
        assert off.status_code == 200 and off.data["enabled"] is False

    def test_unknown_role_rejected(self, db, flags_setup):
        admin = _user("flagadmin", "institution_admin")
        r = _client(admin).post(
            FLAGS_URL,
            {
                "key": "sprint1.badroles",
                "scope": "global",
                "enabled": True,
                "roles": ["ninja"],
            },
            format="json",
        )
        assert r.status_code == 400 and "roles" in r.data

    def test_tenant_flag_requires_scope_id(self, db, flags_setup):
        admin = _user("flagadmin", "institution_admin")
        r = _client(admin).post(
            FLAGS_URL,
            {
                "key": "sprint1.noscope",
                "scope": "tenant",
                "enabled": True,
            },
            format="json",
        )
        assert r.status_code == 400


# ── 3. AI provider registry ────────────────────────────────────────────────


class TestAIProviderRegistry:
    def test_key_encrypted_at_rest(self, db):
        from ai.crypto import key_fingerprint
        from ai.models import AIProviderCredential

        provider = AIProviderCredential(
            provider_type="openai",
            display_name="OpenAI (test)",
        )
        provider.set_api_key("sk-super-secret-value")
        provider.save()

        row = AIProviderCredential.objects.get(pk=provider.pk)
        # Ciphertext is opaque bytes, not the plaintext
        assert b"sk-super-secret-value" not in bytes(row.api_key_ciphertext)
        # Round trip works for outbound calls
        assert row.get_api_key() == "sk-super-secret-value"
        # Fingerprint identifies the key without exposing it
        assert row.api_key_fingerprint == key_fingerprint("sk-super-secret-value")

    def test_fingerprint_distinguishes_keys(self, db):
        from ai.crypto import key_fingerprint

        assert key_fingerprint("sk-one") != key_fingerprint("sk-two")

    def test_decrypt_garbage_returns_empty(self):
        from ai.crypto import decrypt_value

        assert decrypt_value(b"") == ""
        assert decrypt_value(b"short") == ""

    def test_api_never_returns_the_key(self, db):
        from ai.models import AIProviderCredential

        admin = _user("aiadmin", "institution_admin")
        provider = AIProviderCredential(
            provider_type="anthropic",
            display_name="Anthropic (test)",
        )
        provider.set_api_key("sk-ant-live-credentials")
        provider.save()

        r = _client(admin).get(PROVIDERS_URL)
        assert r.status_code == 200, r.data
        assert "sk-ant-live-credentials" not in str(r.content)
        # Global DRF pagination wraps lists in an envelope.
        results = r.data["results"] if isinstance(r.data, dict) else r.data
        row = [p for p in results if p["provider_type"] == "anthropic"][0]
        assert row["api_key_fingerprint"] and row["key_configured"] is True

    def test_create_with_key_via_api(self, db):
        admin = _user("aiadmin", "institution_admin")
        r = _client(admin).post(
            PROVIDERS_URL,
            {
                "provider_type": "azure_openai",
                "display_name": "Azure (test)",
                "api_key": "sk-azure-new-key",
                "default_model": "gpt-4o",
                "enabled": True,
            },
            format="json",
        )
        assert r.status_code == 201, r.data
        assert "api_key" not in r.data  # write-only field is never echoed
        assert r.data["api_key_fingerprint"]

        # Rotation replaces the ciphertext
        r2 = _client(admin).patch(
            PROVIDERS_URL + f"{r.data['id']}/",
            {
                "api_key": "sk-azure-rotated",
            },
            format="json",
        )
        assert r2.status_code == 200
        assert r2.data["api_key_fingerprint"] != r.data["api_key_fingerprint"]

    def test_non_admin_gets_403(self, db):
        instructor = _user("aiinstr", "instructor")
        r = _client(instructor).get(PROVIDERS_URL)
        assert r.status_code == 403, r.data

    def test_check_endpoint_reports_masked_health(self, db):
        from ai.models import AIProviderCredential

        admin = _user("aiadmin", "institution_admin")
        provider = AIProviderCredential(
            provider_type="openai",
            display_name="OpenAI (check)",
        )
        provider.set_api_key("sk-check-me")
        provider.enabled = True
        provider.save()

        r = _client(admin).post(PROVIDERS_URL + f"{provider.id}/check/")
        assert r.status_code == 200 and r.data["ok"] is True
        assert "sk-check-me" not in str(r.content)

    def test_audit_event_written_for_key_set(self, db):
        from communications.models import AuditEvent

        admin = _user("aiadmin", "institution_admin")
        _client(admin).post(
            PROVIDERS_URL,
            {
                "provider_type": "custom",
                "display_name": "Local vLLM",
                "api_key": "sk-local-000",
            },
            format="json",
        )
        assert AuditEvent.objects.filter(
            action="ai.provider_key_set",
            actor_id=admin.id,
        ).exists()


# ── 4. API versioning / schema ──────────────────────────────────────────────


class TestApiContractSurface:
    def test_openapi_schema_includes_new_endpoints(self, db):
        user = _user("schemafetch", "student")
        r = _client(user).get("/api/schema/")
        assert r.status_code == 200
        body = r.content.decode("utf-8")
        assert "/api/feature-flags" in body
        assert "/api/ai-providers" in body
