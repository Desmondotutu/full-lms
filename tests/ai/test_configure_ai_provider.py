"""
Enabling a local OpenAI-compatible provider (custom_openai).

Three things used to make this impossible even with a working endpoint:
the wire model name was always the registry placeholder ("default"),
region pinning refused the provider outright (unknown region), and
creating the production model + feature routes was API-only. These
tests pin the fixes: CUSTOM_OPENAI_MODEL is the wire name, the region
defaults to ``local`` and passes a local+EU policy, and
``configure_ai_provider`` sets up model + routes idempotently.
"""
import io

import pytest
from django.core.management import call_command

pytestmark = pytest.mark.django_db


def _configure_custom(monkeypatch, *, model="auto:claude-sonnet-5"):
    from ai.provider_config import PROVIDER_CONFIGS

    cfg = PROVIDER_CONFIGS["custom_openai"]
    monkeypatch.setattr(cfg, "api_key", "test-key-not-real")
    monkeypatch.setattr(cfg, "base_url", "http://127.0.0.1:31415")
    monkeypatch.setattr(cfg, "default_model", model)
    return cfg


class TestCustomOpenAIWireModel:
    def test_env_model_name_is_sent_on_the_wire(self, monkeypatch):
        from ai.services import create_backend

        _configure_custom(monkeypatch)
        backend = create_backend("custom_openai", "custom/default")
        assert backend is not None
        # The endpoint expects the operator-named model, not "default".
        assert backend.model_id == "auto:claude-sonnet-5"

    def test_unset_env_model_falls_back_to_registry_name(self, monkeypatch):
        from ai.services import create_backend

        _configure_custom(monkeypatch, model="default")
        backend = create_backend("custom_openai", "custom/default")
        assert backend is not None
        assert backend.model_id == "default"

    def test_registry_pricing_unchanged_by_wire_override(self, monkeypatch):
        from ai.services import create_backend

        _configure_custom(monkeypatch)
        backend = create_backend("custom_openai", "custom/default")
        assert backend._model_info.input_price_per_1m == 0.0
        assert backend._model_info.output_price_per_1m == 0.0


class TestCustomOpenAIRegion:
    def test_region_defaults_to_local(self):
        from ai.hardening import PROVIDER_REGIONS
        from ai.provider_config import PROVIDER_CONFIGS

        assert PROVIDER_REGIONS["custom_openai"] == "local"
        assert PROVIDER_CONFIGS["custom_openai"].region == "local"

    def test_local_eu_policy_allows_custom_openai(self):
        from ai.hardening import DataPolicy, assert_region_allowed

        # The seeded AIDataPolicy allows local+EU; a localhost gateway
        # must pass pinning under it.
        policy = DataPolicy(allowed_regions=("local", "eu"))
        assert assert_region_allowed("custom_openai", policy) == "local"


class TestConfigureAIProviderCommand:
    def test_creates_production_model_and_routes(self):
        from ai.models import AIModel
        from ai.ops import route_chain

        out = io.StringIO()
        call_command(
            "configure_ai_provider", display_name="FreeLLM", stdout=out)

        model = AIModel.objects.get(
            provider="custom_openai", model_id="custom/default")
        assert model.display_name == "FreeLLM"
        assert model.deployment_status == "production"
        for feature in ("course_design", "assessment_generation",
                        "announcement_generation", "tutor"):
            chain = route_chain(feature)
            assert [r.model_id for r in chain] == [model.id]

    def test_idempotent_second_run(self):
        from ai.models import AIModel
        from ai.ops_models import AIFeatureRoute

        call_command("configure_ai_provider", display_name="FreeLLM",
                     stdout=io.StringIO())
        call_command("configure_ai_provider", display_name="FreeLLM",
                     stdout=io.StringIO())

        assert AIModel.objects.filter(provider="custom_openai").count() == 1
        assert AIFeatureRoute.objects.count() == 4

    def test_reports_env_without_printing_values(self, monkeypatch):
        monkeypatch.setenv("CUSTOM_OPENAI_API_KEY", "test-key-not-real")
        monkeypatch.delenv("CUSTOM_OPENAI_BASE_URL", raising=False)
        monkeypatch.delenv("CUSTOM_OPENAI_MODEL", raising=False)

        out = io.StringIO()
        call_command("configure_ai_provider", stdout=out)
        text = out.getvalue()

        assert "CUSTOM_OPENAI_API_KEY: set" in text
        assert "CUSTOM_OPENAI_BASE_URL: MISSING" in text
        assert "CUSTOM_OPENAI_MODEL: MISSING" in text
        assert "test-key-not-real" not in text
