"""
Regression tests for ``ai.ops._default_transport`` — the real provider
path.

Every other AI test installs its own transport via ``set_transport``,
so ``_default_transport`` never ran in tests. That is exactly how it
shipped reading ``response.output_text`` — an attribute ``AIResponse``
does not have — making every live generation return empty text while
``output_tokens`` were real (FreeLLM ``empty_reply`` with 473 output
tokens, 27-28 Dec 2026). The gateway was returning valid JSON in
``message.content`` the whole time; ``backend.evaluate()`` stores that
content string in ``AIResponse.raw_response``.

These tests monkeypatch ``create_backend`` with a fake backend and
call ``_default_transport`` itself, closing the hole.
"""
from types import SimpleNamespace

import pytest

from ai import ops
from ai.services import AIResponse

# tests/ai/conftest.py cleans AI tables around every test, which
# needs DB access even though these tests touch no rows themselves.
pytestmark = pytest.mark.django_db


class _FakeBackend:
    def __init__(self, response):
        self._response = response
        self.calls = []

    def evaluate(self, prompt, input_content, **kwargs):
        self.calls.append((prompt, input_content, kwargs))
        return self._response


def _run_transport(monkeypatch, response):
    backend = _FakeBackend(response)
    monkeypatch.setattr(
        "ai.services.create_backend",
        lambda provider, model_id, **kwargs: backend,
    )
    model = SimpleNamespace(
        provider="custom_openai", model_id="custom/default",
        display_name="FreeLLM",
    )
    completion = ops._default_transport(
        model, "prompt", "input",
        {"actor": None, "feature": "course_design",
         "kwargs": {"max_tokens": 8192}},
    )
    return completion, backend


def test_default_transport_reads_raw_response(monkeypatch):
    payload = '{"title": "Aviation Safety Basics", "modules": []}'
    response = AIResponse(
        raw_response=payload,
        feedback_text="parsed feedback that must not win",
        request_id="req-1",
        input_tokens=120,
        output_tokens=473,
    )
    # The original defect: AIResponse has no output_text attribute.
    assert not hasattr(response, "output_text")

    completion, backend = _run_transport(monkeypatch, response)

    assert completion.text == payload
    assert completion.input_tokens == 120
    assert completion.output_tokens == 473
    assert completion.request_id == "req-1"
    assert backend.calls[0][2] == {"max_tokens": 8192}


def test_default_transport_falls_back_to_feedback_text(monkeypatch):
    response = AIResponse(
        raw_response="",
        feedback_text="Well structured answer.",
        output_tokens=12,
    )
    completion, _backend = _run_transport(monkeypatch, response)
    assert completion.text == "Well structured answer."


def test_default_transport_empty_reply_stays_empty(monkeypatch):
    response = AIResponse(raw_response="", feedback_text="",
                          output_tokens=0)
    completion, _backend = _run_transport(monkeypatch, response)
    assert completion.text == ""


def test_default_transport_no_backend_is_provider_failed(monkeypatch):
    monkeypatch.setattr(
        "ai.services.create_backend",
        lambda provider, model_id, **kwargs: None,
    )
    model = SimpleNamespace(provider="nope", model_id="nope",
                            display_name="Nope")
    with pytest.raises(ops.ProviderFailed) as excinfo:
        ops._default_transport(model, "p", "i", {"feature": "tutor"})
    assert excinfo.value.code == "no_backend"
