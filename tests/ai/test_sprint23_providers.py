"""
Sprint 23 — multi-provider adapters, key vault and health.

Three layers are pinned here:

1. **The factory.** ``create_backend`` must return the right adapter for
   every new provider — Gemini/Cohere/Bedrock get their own wire formats,
   the OpenAI-compatible ones ride ``OpenAIBackend`` *only* with a
   ``base_url`` (a compatible endpoint without an URL is a config error,
   not something to default).
2. **The key vault.** Keys are encrypted at rest, refused on duplicate
   fingerprints, load-balanced by priority with round-robin inside a
   priority, and rotated in one transaction with a zero-failed-requests
   gate recorded from the incident log.
3. **The health panel.** ``health_snapshot`` aggregates the 24h probe
   window, and the API surfaces it to staff and refuses students.
"""

from __future__ import annotations

import uuid

import pytest
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db

TEST_PASSWORD = "Str0ngPass!2345"
TEST_DOMAIN = "test.localhost"


def _make_user(prefix, role):
    from accounts.models import CustomUser

    return CustomUser.objects.create_user(
        email=f"{prefix}_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password=TEST_PASSWORD, first_name=prefix.title(), last_name="Tester",
        role=role, is_active=True,
    )


def _client_for(user) -> APIClient:
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user=user)
    return client


@pytest.fixture(autouse=True)
def clean_keys():
    """The key tables are Sprint 23's own — keep tests independent."""
    from ai.keys_models import KeyRotationEvent, ProviderHealthCheck
    from ai.keys_service import _RR

    KeyRotationEvent.objects.all().delete()
    ProviderHealthCheck.objects.all().delete()
    _RR.clear()
    yield


@pytest.fixture
def staff_user():
    # Provider health is ai.audit.view / ai.providers.manage (28 Dec 2026).
    return _make_user("admin", "institution_admin")


# ── 1. The factory ──────────────────────────────────────────────────────────


class TestBackendFactory:
    """Each provider resolves to the adapter that speaks its wire format."""

    CASES = [
        ("google_gemini", "gemini/gemini-1.5-pro", "GeminiBackend"),
        ("cohere", "cohere/command-r-plus", "CohereBackend"),
        ("aws_bedrock", "bedrock/nova-pro", "BedrockBackend"),
        ("azure_openai", "azure/gpt-4o", "OpenAIBackend"),
        ("mistral", "mistral/mistral-large", "OpenAIBackend"),
        ("meta_llama", "llama/llama-3.1-405b", "OpenAIBackend"),
    ]

    @pytest.mark.parametrize("provider,model_key,backend_name", CASES)
    def test_provider_resolves_to_its_adapter(
            self, monkeypatch, provider, model_key, backend_name):
        from ai.provider_config import PROVIDER_CONFIGS, get_model_info
        from ai.services import create_backend

        info = get_model_info(model_key)
        assert info is not None, f"{model_key} missing from MODEL_REGISTRY"
        assert info.provider == provider

        cfg = PROVIDER_CONFIGS[provider]
        monkeypatch.setattr(cfg, "api_key", "test-key-123")
        monkeypatch.setattr(cfg, "base_url",
                            f"https://{provider}.example.com/v1")

        backend = create_backend(provider, model_key)
        assert backend is not None
        assert type(backend).__name__ == backend_name

    def test_custom_openai_without_base_url_is_refused(self, monkeypatch):
        from ai.provider_config import PROVIDER_CONFIGS
        from ai.services import create_backend

        cfg = PROVIDER_CONFIGS["custom_openai"]
        monkeypatch.setattr(cfg, "api_key", "test-key-123")
        monkeypatch.setattr(cfg, "base_url", "")

        # A compatible endpoint without an URL would silently post to a
        # vendor default that does not exist — refuse loudly instead.
        assert create_backend("custom_openai", "custom/default") is None

    def test_custom_openai_with_base_url_rides_openai_backend(
            self, monkeypatch):
        from ai.provider_config import PROVIDER_CONFIGS
        from ai.services import OpenAIBackend, create_backend

        cfg = PROVIDER_CONFIGS["custom_openai"]
        monkeypatch.setattr(cfg, "api_key", "test-key-123")
        monkeypatch.setattr(cfg, "base_url", "https://llm.intra.example.com/v1")

        backend = create_backend("custom_openai", "custom/default")
        assert isinstance(backend, OpenAIBackend)

    def test_missing_api_key_is_refused(self, monkeypatch):
        from ai.provider_config import PROVIDER_CONFIGS
        from ai.services import create_backend

        cfg = PROVIDER_CONFIGS["google_gemini"]
        monkeypatch.setattr(cfg, "api_key", "")

        assert create_backend("google_gemini", "gemini/gemini-1.5-pro") is None

    def test_unknown_provider_and_model_still_refused(self):
        from ai.services import create_backend

        assert create_backend("not_a_provider", "gpt-4o") is None
        assert create_backend("openai", "not-a-model") is None


# ── 2. The key vault ────────────────────────────────────────────────────────


class TestKeyVault:
    def test_key_is_encrypted_at_rest_and_round_trips(self):
        from ai.keys_models import ProviderKey
        from ai.keys_service import add_key, plaintext_for

        key = add_key(provider="openai", plaintext="sk-super-secret-42",
                      label="primary")
        assert isinstance(key, ProviderKey)
        # The ciphertext column must not contain the plaintext...
        assert b"sk-super-secret-42" not in bytes(key._ciphertext)
        # ...but decrypts back for outbound calls.
        assert plaintext_for(key) == "sk-super-secret-42"

    def test_duplicate_fingerprint_is_refused_not_merged(self):
        from ai.keys_service import add_key

        add_key(provider="openai", plaintext="sk-same-key", label="first")
        with pytest.raises(ValueError, match="already registered"):
            add_key(provider="openai", plaintext="sk-same-key", label="second")

    def test_same_key_on_another_provider_is_fine(self):
        from ai.keys_service import add_key

        add_key(provider="openai", plaintext="sk-shared-value")
        add_key(provider="anthropic", plaintext="sk-shared-value")

    def test_pick_key_prefers_top_priority(self):
        from ai.keys_service import add_key, pick_key

        low = add_key(provider="cohere", plaintext="k-low", priority=5)
        top = add_key(provider="cohere", plaintext="k-top", priority=1)
        for _ in range(3):
            assert pick_key("cohere").pk == top.pk
        assert low.pk != top.pk

    def test_pick_key_round_robins_within_a_priority(self):
        from ai.keys_service import add_key, pick_key

        a = add_key(provider="mistral", plaintext="k-a", priority=1)
        b = add_key(provider="mistral", plaintext="k-b", priority=1)
        seen = {pick_key("mistral").pk for _ in range(4)}
        assert seen == {a.pk, b.pk}

    def test_priority_zero_sits_out(self):
        from ai.keys_service import add_key, mark_exhausted, pick_key

        dead = add_key(provider="openai", plaintext="k-dead", priority=1)
        live = add_key(provider="openai", plaintext="k-live", priority=2)
        mark_exhausted(dead)
        dead.refresh_from_db()
        assert dead.priority == 0
        for _ in range(3):
            assert pick_key("openai").pk == live.pk

    def test_pick_key_raises_when_nothing_is_active(self):
        from ai.keys_service import pick_key

        with pytest.raises(KeyError):
            pick_key("openai")


# ── 3. Rotation ─────────────────────────────────────────────────────────────


class TestRotation:
    def test_rotation_retires_old_keys_and_records_the_event(self):
        from ai.keys_models import KeyRotationEvent, ProviderKey
        from ai.keys_service import add_key, rotate

        old = add_key(provider="azure_openai", plaintext="sk-old",
                      label="retiring")
        new, event = rotate(provider="azure_openai",
                            new_plaintext="sk-brand-new", actor=None)
        old.refresh_from_db()
        assert old.status == ProviderKey.Status.RETIRED
        assert old.rotated_at is not None
        assert new.status == ProviderKey.Status.ACTIVE
        assert isinstance(event, KeyRotationEvent)
        assert event.new_key_id == new.pk
        assert event.old_key_id == old.pk
        assert event.failed_requests == 0
        assert ProviderKey.objects.filter(
            provider="azure_openai", status=ProviderKey.Status.ACTIVE
        ).count() == 1

    def test_rotation_gate_counts_recent_incidents(self):
        from django.utils import timezone

        from ai.keys_models import ProviderKey
        from ai.keys_service import add_key, rotate
        from ai.models import AIModel
        from ai.ops_models import AIIncident

        model = AIModel.objects.create(
            provider="openai", model_id="gate-test", display_name="Gate",
            version="1", capabilities=["writing_scoring"])
        AIIncident.objects.create(
            feature="writing_scoring", provider="openai",
            model_id=model.model_id, error="429 Too Many Requests",
            latency_ms=0)
        AIIncident.objects.create(
            feature="writing_scoring", provider="cohere",
            model_id=model.model_id, error="401 Unauthorized", latency_ms=0)

        add_key(provider="openai", plaintext="sk-before")
        _, event = rotate(provider="openai", new_plaintext="sk-after",
                          trigger="scheduled")
        # Only this provider's incidents in the window count.
        assert event.failed_requests == 1

        # The old rows stay — audit trail, not deletion.
        assert ProviderKey.objects.filter(provider="openai").count() == 2


# ── 4. Health ───────────────────────────────────────────────────────────────


class TestHealthSnapshot:
    def test_snapshot_aggregates_the_24h_window(self):
        from ai.keys_service import health_snapshot, record_health

        record_health("openai", ok=True, latency_ms=120)
        record_health("openai", ok=True, latency_ms=180)
        record_health("openai", ok=False, latency_ms=4000, error="timeout")
        record_health("cohere", ok=True, latency_ms=90)

        snap = health_snapshot()
        assert set(snap) == {"openai", "cohere"}
        openai = snap["openai"]
        assert openai["checks_24h"] == 3
        assert openai["error_rate_pct"] == round(100 * 1 / 3, 1)
        assert openai["latest_ok"] is False  # most recent probe
        assert openai["latest_latency_ms"] == 4000
        assert snap["cohere"]["latest_ok"] is True

    def test_snapshot_is_empty_without_probes(self):
        from ai.keys_service import health_snapshot

        assert health_snapshot() == {}


# ── 5. The API surface ──────────────────────────────────────────────────────


class TestProviderHealthAPI:
    def test_staff_sees_health_and_key_counts(self, staff_user):
        from ai.keys_service import add_key, record_health

        record_health("openai", ok=True, latency_ms=150)
        record_health("openai", ok=False, latency_ms=9000, error="5xx")
        add_key(provider="openai", plaintext="sk-one", priority=1)
        add_key(provider="openai", plaintext="sk-two", priority=2)

        response = _client_for(staff_user).get("/api/ai/provider-health/")
        assert response.status_code == 200, response.data
        body = response.data
        assert body["window_hours"] == 24
        providers = {p["provider"]: p for p in body["providers"]}
        assert "openai" in providers
        assert providers["openai"]["error_rate_pct"] == 50.0
        assert providers["openai"]["keys"]["active"] == 2
        assert providers["openai"]["keys"]["sitting_out"] == 0
        assert providers["openai"]["keys"]["retired"] == 0

    def test_exhausted_key_counts_as_sitting_out(self, staff_user):
        from ai.keys_service import add_key, mark_exhausted

        key = add_key(provider="mistral", plaintext="sk-dead")
        mark_exhausted(key)

        response = _client_for(staff_user).get("/api/ai/provider-health/")
        providers = {p["provider"]: p for p in response.data["providers"]}
        # Still status=active for the audit trail, but serving nothing.
        assert providers["mistral"]["keys"]["active"] == 1
        assert providers["mistral"]["keys"]["sitting_out"] == 1

    def test_student_is_refused(self):
        student = _make_user("stud", "student")
        response = _client_for(student).get("/api/ai/provider-health/")
        assert response.status_code == 403
        assert response.data["code"] == "not_permitted"

    def test_anonymous_gets_authentication_challenge(self):
        client = APIClient(SERVER_NAME=TEST_DOMAIN)
        response = client.get("/api/ai/provider-health/")
        assert response.status_code in (401, 403)
