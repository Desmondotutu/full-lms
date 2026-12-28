"""
Structured-output extraction robustness (27 Dec 2026 live failure).

Against a local OpenAI-compatible gateway (FreeLLM), course-design and
question generation both refused with ``not_json`` on every attempt.
Gateways/models wrap JSON in fences, commentary, or trailing remarks;
extraction must tolerate that while shape validation stays strict, and
truncated/empty replies must refuse with their own codes so the UI can
say what actually happened.
"""

from __future__ import annotations

import json

import pytest

from ai.services import _extract_json_from_text, _looks_truncated

# The directory conftest cleans AI operational rows before each test,
# which needs DB access even for these pure-parser tests.
pytestmark = pytest.mark.django_db

PAYLOAD = {"title": "Safety Basics", "modules": [{"title": "Week 1", "week": 1}]}
PAYLOAD_JSON = json.dumps(PAYLOAD)


class TestExtraction:
    def test_pure_json(self):
        assert _extract_json_from_text(PAYLOAD_JSON) == PAYLOAD

    def test_fenced_json(self):
        assert _extract_json_from_text(f"```json\n{PAYLOAD_JSON}\n```") == PAYLOAD

    def test_fence_without_newlines(self):
        assert _extract_json_from_text(f"```json {PAYLOAD_JSON} ```") == PAYLOAD

    def test_prose_wrapped_json(self):
        text = f"Here is the course structure you asked for:\n\n{PAYLOAD_JSON}"
        assert _extract_json_from_text(text) == PAYLOAD

    def test_trailing_commentary(self):
        text = f"{PAYLOAD_JSON}\n\nLet me know if you want changes {{or more detail}}."
        assert _extract_json_from_text(text) == PAYLOAD

    def test_commentary_with_braces_before_json(self):
        text = f"Using the {{title, modules}} shape:\n{PAYLOAD_JSON}"
        assert _extract_json_from_text(text) == PAYLOAD

    def test_braces_inside_strings_do_not_break_balance(self):
        payload = {"title": "Sets {A} and {B}", "modules": []}
        text = f"Result: {json.dumps(payload)} done"
        assert _extract_json_from_text(text) == payload

    def test_trailing_commas_repaired(self):
        assert _extract_json_from_text('{"title": "X", "modules": [],}') == {
            "title": "X", "modules": [],
        }

    def test_truncated_json_refused(self):
        text = PAYLOAD_JSON[: len(PAYLOAD_JSON) // 2]
        assert _extract_json_from_text(text) is None
        assert _looks_truncated(text) is True

    def test_prose_only_refused(self):
        assert _extract_json_from_text("I cannot generate that.") is None
        assert _looks_truncated("I cannot generate that.") is False

    def test_empty_refused(self):
        assert _extract_json_from_text("") is None
        assert _extract_json_from_text("   \n") is None


class TestStructuredRefusalCodes:
    """_structured distinguishes empty / truncated / not-json replies."""

    def _run(self, monkeypatch, text):
        from ai import design, ops

        class _Result:
            pass

        result = _Result()
        result.text = text
        result.model_name = "FreeLLM"
        result.provider = "custom_openai"
        result.degraded = False
        from decimal import Decimal

        result.cost = Decimal("0")
        monkeypatch.setattr(ops, "generate", lambda **kw: result)
        return design._structured(
            feature="course_design", prompt="p", actor=None,
            require_keys=("title", "modules"),
        )

    def test_empty_reply_code(self, monkeypatch):
        from ai.design import GenerationRefused

        with pytest.raises(GenerationRefused) as exc:
            self._run(monkeypatch, "  ")
        assert exc.value.code == "empty_reply"

    def test_truncated_code(self, monkeypatch):
        from ai.design import GenerationRefused

        with pytest.raises(GenerationRefused) as exc:
            self._run(monkeypatch, '{"title": "X", "modules": [{"title": "W')
        assert exc.value.code == "truncated_json"
        assert exc.value.raw  # raw reply attached for the UI

    def test_prose_code_still_not_json(self, monkeypatch):
        from ai.design import GenerationRefused

        with pytest.raises(GenerationRefused) as exc:
            self._run(monkeypatch, "Here is a lovely course about safety!")
        assert exc.value.code == "not_json"

    def test_wrong_shape_still_refused_with_raw(self, monkeypatch):
        from ai.design import GenerationRefused

        with pytest.raises(GenerationRefused) as exc:
            self._run(monkeypatch, '{"unexpected": true}')
        assert exc.value.code == "missing_keys"
        assert "unexpected" in exc.value.raw

    def test_fenced_reply_accepted(self, monkeypatch):
        result = self._run(monkeypatch, f"```json\n{PAYLOAD_JSON}\n```")
        assert result.data == PAYLOAD


class TestCustomGatewayRequestShape:
    def test_custom_default_sends_no_response_format(self):
        from ai.provider_config import get_model_info

        info = get_model_info("custom/default")
        assert info is not None
        assert info.supports_json_mode is False
        assert info.max_tokens >= 8192

    def test_openai_keeps_json_mode(self):
        from ai.provider_config import get_model_info

        assert get_model_info("gpt-4o").supports_json_mode is True


class TestRefusalsLogIncidents:
    """
    A served-but-unusable reply must leave an AIIncident row.

    27 Dec 2026 retest: four empty_reply refusals, AI Operations still
    said "Nothing has failed" — generate() only logs transport failures,
    so an HTTP-200 empty reply was invisible to the operator.
    """

    def _run(self, monkeypatch, text):
        return TestStructuredRefusalCodes()._run(monkeypatch, text)

    def test_empty_reply_logs_incident(self, monkeypatch):
        from ai.design import GenerationRefused
        from ai.ops_models import AIIncident

        with pytest.raises(GenerationRefused):
            self._run(monkeypatch, "  ")
        incident = AIIncident.objects.get()
        assert incident.feature == "course_design"
        assert incident.provider == "custom_openai"
        assert incident.error.startswith("empty_reply:")
        assert incident.all_providers_down is False
        assert incident.resolved_by == "none"

    def test_not_json_logs_incident(self, monkeypatch):
        from ai.design import GenerationRefused
        from ai.ops_models import AIIncident

        with pytest.raises(GenerationRefused):
            self._run(monkeypatch, "Here is a lovely course about safety!")
        assert AIIncident.objects.get().error.startswith("not_json:")

    def test_missing_keys_logs_incident(self, monkeypatch):
        from ai.design import GenerationRefused
        from ai.ops_models import AIIncident

        with pytest.raises(GenerationRefused):
            self._run(monkeypatch, '{"unexpected": true}')
        assert AIIncident.objects.get().error.startswith("missing_keys:")

    def test_success_logs_no_incident(self, monkeypatch):
        from ai.ops_models import AIIncident

        result = self._run(monkeypatch, PAYLOAD_JSON)
        assert result.data == PAYLOAD
        assert AIIncident.objects.count() == 0

    def test_incident_chain_does_not_claim_the_reply_served(self):
        """The success trail ends "{label} served"; on the incident list
        that reads as though the request succeeded (28 Dec 2026 check:
        "not resolved" beside "FreeLLM (priority 1) served")."""
        from ai import ops

        incident = ops.log_unusable_reply(
            feature="assessment_generation", provider="custom_openai",
            model_id="custom/default", code="empty_reply",
            detail="model returned empty content (output_tokens=473)",
            attempted_chain=["FreeLLM (priority 1) served"],
        )
        assert incident.attempted_chain == [
            "FreeLLM (priority 1) replied — unusable"]
