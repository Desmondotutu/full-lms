"""
Phase 2 Sprint 12 — AI governance tests (§3.8 hardening, A16 auditability).

What is covered:

1. **PII redaction** — the right things are scrubbed (e-mail, phone, IBAN,
   card with a valid Luhn checksum, national id, passport, IP), the wrong
   things are left alone (dates, lesson numbers, times, long ids that fail
   the checksum), and the findings report carries counts, not values.
2. **Region pinning** — a hosted provider is refused when the policy does
   not allow its region, with a 409-shaped body; self-hosted is always
   allowed under `self_hosted_only`.
3. **Self-hosted providers** — Ollama / vLLM / LM Studio need no API key,
   are registered as `local`, cost nothing, and one backend serves all
   three over the OpenAI-compatible wire format.
4. **Zero retention** — `store=false` and the marker header are attached
   to the outgoing request, and no prompt/response text is ever stored.
5. **The immutable invocation log** — append-only (updates and deletes are
   refused), hash-chained (a tampered row is detected), and readable only
   with `audit.view`; report/export/verify need `audit.export`.

The aviation-suite convention applies here too: each test file removes its
own rows, so a shared schema cannot leak state between files.
"""

import csv
import io
import uuid

import pytest
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser
from ai.audit import export_csv, record_invocation, report, verify_chain
from ai.hardening import (
    DataPolicy,
    RegionRefusal,
    assert_region_allowed,
    prepare_call,
    redact_pii,
)
from ai.models import AIDataPolicy, AIInvocationLog

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

POLICY_URL = "/api/ai/data-policy/"
RESIDENCY_URL = "/api/ai/provider-residency/"
PREFLIGHT_URL = "/api/ai/preflight/"
INVOCATIONS_URL = "/api/ai/invocations/"


# ── helpers ─────────────────────────────────────────────────────────────────


def _user(prefix, role):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=prefix.title(),
        last_name="Governance",
        role=role,
        is_active=True,
    )


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


@pytest.fixture(autouse=True)
def _clean_ai_rows(db):
    """Own-rows-only cleanup, before **and** after each test.

    Both ends matter: the shared test schema carries seeded AI governance
    rows, which would otherwise inflate every count here. Only the
    append-only invocation log is cleared with SQL, because its `delete()`
    is refused by design — see `_clear` for why the rest goes through the
    ORM.
    """
    from django.db import connection

    # `AIInvocationLog` is the one table that must go through SQL: its
    # `delete()` is refused by design (it is the immutable record an auditor
    # reads), so there is no ORM route. Everything else is deleted **through
    # the ORM**, deliberately.
    #
    # This used to be eight raw `DELETE FROM` statements ending in
    # `ai_aimodel`, and it worked only until Sprint 18 added a ninth table
    # pointing at the model registry: `ai_budget.model_id` →
    # `ai_aimodel.id`. `on_delete=models.CASCADE` is implemented in Django's
    # collector, **not** as a database-level `ON DELETE CASCADE`, so a raw
    # `DELETE FROM ai_aimodel` stops dead on that foreign key — 31 teardown
    # errors across this file, none of them in an assertion. The ORM delete
    # cascades correctly, so the whole list goes through it and the trap
    # cannot re-arm on the next table.
    def _clear():
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM ai_invocation_log")

        from ai.governance_models import AIDataPolicy
        from ai.models import (
            AIEvaluationResult,
            AIModel,
            AIUsageLog,
            PromptTemplate,
        )
        from ai.ops_models import (
            AIBudget,
            AIBudgetAlert,
            AIContentDraft,
            AIDraftEvent,
            AIFeatureRoute,
            AIIncident,
            TutorConversation,
            TutorMessage,
        )

        for model in (
            TutorMessage,  # hangs off TutorConversation
            TutorConversation,
            AIDraftEvent,  # hangs off AIContentDraft
            AIContentDraft,
            AIBudgetAlert,  # hangs off AIBudget
            AIIncident,
            AIBudget,  # hangs off AIModel
            AIFeatureRoute,  # hangs off AIModel
            AIUsageLog,  # model FK is PROTECT, so the ledger first
            AIEvaluationResult,
            PromptTemplate,
            AIDataPolicy,
            AIModel,  # last: several tables point at the registry
        ):
            model.objects.all().delete()

    _clear()
    yield
    _clear()


# ── 1. PII redaction ─────────────────────────────────────────────────────────


class TestRedaction:
    def test_scrubs_the_obvious_identifiers(self):
        result = redact_pii(
            "Write to charlie.student@aviato.test, call +44 7700 900123, "
            "IBAN GB33BUKB20201555555555, card 4111 1111 1111 1111, "
            "from 10.0.0.7, passport no. X1234567, SSN 123-45-6789."
        )
        text = result.text
        for leaked in (
            "charlie.student@aviato.test",
            "+44 7700 900123",
            "GB33BUKB20201555555555",
            "4111 1111 1111 1111",
            "10.0.0.7",
            "X1234567",
            "123-45-6789",
        ):
            assert leaked not in text, f"{leaked} survived redaction"
        for label in ("email", "phone", "iban", "card", "ipv4", "passport", "national_id"):
            assert label in result.labels

    def test_keeps_dates_times_and_lesson_numbers(self):
        """Aviation prose is full of numbers; over-redaction destroys it."""
        text = (
            "Sortie on 2026-10-03 from 09:00 to 11:30 (45.5 hours logged), "
            "chapter 3-4-5 of the manual, submitted 03/10/2026."
        )
        result = redact_pii(text)
        assert result.total == 0
        assert result.text == text

    def test_card_must_pass_luhn(self):
        """A long identifier that is not a card number stays readable."""
        result = redact_pii("booking reference 1234567890123456 here")
        assert "card" not in result.labels

    def test_findings_carry_counts_not_values(self):
        result = redact_pii("a@b.com and c@d.com")
        payload = result.as_dict()
        assert payload["total"] == 2
        assert payload["redactions"] == [{"label": "email", "count": 2}]
        assert "b.com" not in str(payload)

    def test_empty_text_is_safe(self):
        assert redact_pii("").total == 0


# ── 2. Region pinning ────────────────────────────────────────────────────────


class TestRegionPinning:
    def test_hosted_provider_refused_outside_allowed_regions(self):
        policy = DataPolicy(allowed_regions=("local",), self_hosted_only=True)
        with pytest.raises(RegionRefusal) as excinfo:
            assert_region_allowed("openai", policy)
        body = excinfo.value.as_dict()
        assert body["code"] == "region_refused"
        assert body["region"] == "us"
        assert body["allowed_regions"] == ["local"]
        assert "openai" in body["detail"]

    def test_self_hosted_is_always_local(self):
        for provider in ("ollama", "vllm", "lmstudio"):
            assert (
                assert_region_allowed(
                    provider, DataPolicy(allowed_regions=("local",), self_hosted_only=True)
                )
                == "local"
            )

    def test_unknown_provider_is_refused_unless_every_region_allowed(self):
        with pytest.raises(RegionRefusal):
            assert_region_allowed("mystery-saas", DataPolicy(allowed_regions=("us",)))
        permissive = DataPolicy.permissive()
        assert assert_region_allowed("mystery-saas", permissive) == "local"

    def test_prepare_call_applies_every_control(self):
        prepared = prepare_call(
            provider="ollama",
            model="llama3.1",
            prompt="Grade a@b.com's answer",
            input_content="Call 07700 900123",
            policy=DataPolicy(allowed_regions=("local",), self_hosted_only=True),
        )
        assert prepared.self_hosted is True
        assert prepared.zero_retention is True
        assert prepared.redaction.total == 2
        assert "a@b.com" not in prepared.prompt
        assert prepared.extras["body"]["store"] is False


# ── 3. Self-hosted providers ─────────────────────────────────────────────────


class TestSelfHostedProviders:
    def test_no_api_key_required(self):
        from ai.provider_config import PROVIDER_CONFIGS

        for name in ("ollama", "vllm", "lmstudio"):
            config = PROVIDER_CONFIGS[name]
            assert config.self_hosted is True
            assert config.region == "local"
            assert config.requires_api_key is False
            assert config.base_url.endswith("/v1")

    def test_backend_is_created_without_a_key(self):
        from ai.services import SelfHostedBackend, create_backend

        backend = create_backend(
            "ollama",
            "llama3.1",
            policy=DataPolicy(allowed_regions=("local",), self_hosted_only=True),
        )
        assert isinstance(backend, SelfHostedBackend)
        assert backend.provider_name == "ollama"
        assert backend._calculate_cost(10_000, 10_000) == 0

    def test_unknown_model_is_still_refused(self):
        from ai.services import create_backend

        assert create_backend("ollama", "not-a-model") is None

    def test_self_hosted_models_are_registered(self):
        from ai.provider_config import MODEL_REGISTRY, SELF_HOSTED_DEFAULT_MODELS

        for key in SELF_HOSTED_DEFAULT_MODELS.values():
            info = MODEL_REGISTRY[key]
            assert info.provider in ("ollama", "vllm", "lmstudio")
            assert info.input_price_per_1m == 0.0


# ── 4 & 5. The invocation log ────────────────────────────────────────────────


class TestInvocationLog:
    def test_row_is_append_only(self, db):
        entry = record_invocation(
            provider="ollama",
            model="llama3.1",
            prompt_hash="a" * 64,
            feature="writing_scoring",
        )
        entry.provider = "openai"
        with pytest.raises(Exception):
            entry.save()
        with pytest.raises(Exception):
            entry.delete()

    def test_chain_links_rows_and_detects_tampering(self, db):
        first = record_invocation(
            provider="ollama",
            model="llama3.1",
            prompt_hash="a" * 64,
        )
        second = record_invocation(
            provider="openai",
            model="gpt-4o",
            prompt_hash="b" * 64,
        )
        assert second.previous_hash == first.entry_hash
        assert verify_chain()["valid"] is True

        # Rewrite history behind the model's back: the chain must notice.
        AIInvocationLog.objects.filter(pk=first.pk).update(status="failed")
        broken = verify_chain()
        assert broken["valid"] is False
        assert broken["broken_at"] == first.id

    def test_report_aggregates_volume_spend_and_redactions(self, db):
        record_invocation(
            provider="ollama",
            model="llama3.1",
            prompt_hash="a" * 64,
            input_tokens=100,
            output_tokens=50,
            latency_ms=400,
            redactions={"redactions": [{"label": "email", "count": 2}], "total": 2},
        )
        record_invocation(
            provider="openai",
            model="gpt-4o",
            prompt_hash="b" * 64,
            input_tokens=10,
            output_tokens=5,
            latency_ms=100,
            status="refused",
            region="us",
        )
        payload = report()
        assert payload["total"] == 2
        assert payload["by_status"] == {"completed": 1, "refused": 1}
        assert payload["by_region"] == {"local": 1, "us": 1}
        assert payload["redactions"] == {"email": 2}
        assert payload["input_tokens"] == 110
        assert payload["chain"]["valid"] is True

    def test_csv_export_has_a_row_per_call_and_no_text(self, db):
        record_invocation(
            provider="ollama",
            model="llama3.1",
            prompt_hash="c" * 64,
            redactions={"redactions": [{"label": "phone", "count": 1}], "total": 1},
        )
        body = export_csv()
        rows = list(csv.DictReader(io.StringIO(body)))
        assert len(rows) == 1
        assert rows[0]["provider"] == "ollama"
        assert rows[0]["redactions"] == "phonex1"
        assert "llama3.1" in body
        assert rows[0]["actor"] == ""


class TestGovernanceApi:
    def test_policy_requires_admin(self, db):
        instructor = _user("instructor", "instructor")
        assert _client(instructor).get(POLICY_URL).status_code == 403
        assert (
            _client(instructor)
            .put(
                POLICY_URL,
                {"self_hosted_only": True},
                format="json",
            )
            .status_code
            == 403
        )

    def test_admin_sees_defaults_then_saves_a_policy(self, db):
        admin = _user("admin", "institution_admin")
        c = _client(admin)
        defaults = c.get(POLICY_URL).data
        assert defaults["configured"] is False
        assert defaults["redact_pii"] is True

        saved = c.put(
            POLICY_URL,
            {
                "allowed_regions": ["local"],
                "self_hosted_only": True,
                "redact_pii": True,
                "zero_retention": True,
            },
            format="json",
        )
        assert saved.status_code == 200, saved.data
        assert saved.data["self_hosted_only"] is True
        assert AIDataPolicy.resolve().as_hardening_policy().self_hosted_only is True

    def test_unknown_region_is_rejected(self, db):
        c = _client(_user("admin", "institution_admin"))
        response = c.put(POLICY_URL, {"allowed_regions": ["mars"]}, format="json")
        assert response.status_code == 400
        assert "mars" in str(response.data)

    def test_residency_matrix_marks_allowed_and_refused_providers(self, db):
        admin = _user("admin", "institution_admin")
        c = _client(admin)
        c.put(
            POLICY_URL,
            {
                "allowed_regions": ["local"],
                "self_hosted_only": True,
            },
            format="json",
        )
        body = c.get(RESIDENCY_URL).data
        by_name = {p["provider"]: p for p in body["providers"]}
        assert by_name["ollama"]["allowed"] is True
        assert by_name["ollama"]["self_hosted"] is True
        assert by_name["openai"]["allowed"] is False
        assert by_name["openai"]["region"] == "us"
        assert body["policy"]["self_hosted_only"] is True

    def test_preflight_shows_redaction_without_sending_anything(self, db):
        c = _client(_user("admin", "institution_admin"))
        response = c.post(
            PREFLIGHT_URL,
            {
                "provider": "ollama",
                "model": "llama3.1",
                "prompt": "Grade this: a@b.com",
                "content": "Call 07700 900123",
            },
            format="json",
        )
        assert response.status_code == 200, response.data
        assert response.data["redaction"]["total"] == 2
        assert "a@b.com" not in response.data["prompt_preview"]
        assert response.data["zero_retention"] is True

    def test_preflight_refuses_a_forbidden_region_with_409(self, db):
        c = _client(_user("admin", "institution_admin"))
        c.put(
            POLICY_URL,
            {
                "allowed_regions": ["local"],
                "self_hosted_only": True,
            },
            format="json",
        )
        response = c.post(
            PREFLIGHT_URL,
            {
                "provider": "openai",
                "model": "gpt-4o",
                "prompt": "hello",
            },
            format="json",
        )
        assert response.status_code == 409
        assert response.data["code"] == "region_refused"
        assert response.data["region"] == "us"

    def test_preflight_requires_a_provider(self, db):
        c = _client(_user("admin", "institution_admin"))
        assert c.post(PREFLIGHT_URL, {"prompt": "x"}, format="json").status_code == 400

    def test_invocation_log_is_read_only_and_gated(self, db):
        admin = _user("admin", "institution_admin")
        instructor = _user("instructor", "instructor")
        record_invocation(provider="ollama", model="llama3.1", prompt_hash="d" * 64)

        assert _client(instructor).get(INVOCATIONS_URL).status_code == 403
        listed = _client(admin).get(INVOCATIONS_URL)
        assert listed.status_code == 200
        assert listed.data["count"] == 1
        # Read-only: no writes reach the append-only log through the API.
        assert _client(admin).post(INVOCATIONS_URL, {}, format="json").status_code == 405
        assert _client(admin).delete(f"{INVOCATIONS_URL}1/").status_code == 405

    def test_report_and_export_need_audit_export(self, db):
        """Reading is a tenant-admin job; handing the history out is not."""
        admin = _user("admin", "institution_admin")
        platform = _user("platform", "platform_admin")
        record_invocation(provider="ollama", model="llama3.1", prompt_hash="e" * 64)

        assert _client(admin).get(f"{INVOCATIONS_URL}report/").status_code == 403

        c = _client(platform)
        report_response = c.get(f"{INVOCATIONS_URL}report/")
        assert report_response.status_code == 200
        assert report_response.data["total"] == 1
        assert report_response.data["chain"]["valid"] is True

        csv_response = c.get(f"{INVOCATIONS_URL}export/")
        assert csv_response.status_code == 200
        assert csv_response["Content-Type"] == "text/csv"
        assert "attachment" in csv_response["Content-Disposition"]
        assert "ollama" in csv_response.content.decode()

        verify_response = c.get(f"{INVOCATIONS_URL}verify/")
        assert verify_response.status_code == 200
        assert verify_response.data["valid"] is True

    def test_ai_administrator_can_read_the_log(self, db):
        auditor = _user("aiauditor", "ai_administrator")
        record_invocation(provider="ollama", model="llama3.1", prompt_hash="9" * 64)
        assert _client(auditor).get(INVOCATIONS_URL).data["count"] == 1

    def test_invocation_filters(self, db):
        c = _client(_user("admin", "institution_admin"))
        record_invocation(
            provider="ollama",
            model="llama3.1",
            prompt_hash="f" * 64,
            feature="writing_scoring",
            self_hosted=True,
        )
        record_invocation(
            provider="openai",
            model="gpt-4o",
            prompt_hash="0" * 64,
            feature="essay_generation",
            status="refused",
        )
        assert c.get(f"{INVOCATIONS_URL}?provider=ollama").data["count"] == 1
        assert c.get(f"{INVOCATIONS_URL}?status=refused").data["count"] == 1
        assert c.get(f"{INVOCATIONS_URL}?feature=writing_scoring").data["count"] == 1
        assert c.get(f"{INVOCATIONS_URL}?self_hosted=true").data["count"] == 1

    def test_export_rejects_unknown_formats(self, db):
        c = _client(_user("platform", "platform_admin"))
        response = c.get(f"{INVOCATIONS_URL}export/?as=pdf")
        assert response.status_code == 400


# ── evaluation-path integration ─────────────────────────────────────────────


class TestEvaluationPath:
    def test_refused_region_is_logged_as_a_refusal(self, db):
        """A policy refusal reaches the log as `refused`, not `failed`."""
        from ai.models import AIModel, AIServiceProvider, PromptTemplate

        AIDataPolicy.objects.create(allowed_regions=["local"], self_hosted_only=True)
        PromptTemplate.objects.create(
            name="Test rubric",
            capability="writing_scoring",
            template_body="Score: {answer}",
            variables=["answer"],
        )
        AIModel.objects.create(
            provider="openai",
            model_id="gpt-4o",
            display_name="GPT-4o",
            version="2026-01",
            capabilities=["writing_scoring"],
            deployment_status="production",
            is_default=True,
        )

        result = AIServiceProvider.evaluate(
            evaluation_type="writing",
            input_content="An answer",
            capability="writing_scoring",
            provider="openai",
        )

        assert result.status == "failed"
        assert "region" in result.error_message.lower()
        entry = AIInvocationLog.objects.order_by("-id").first()
        assert entry.status == "refused"
        assert entry.provider == "openai"
        assert entry.feature == "writing_scoring"
        assert entry.region == "us"

    def test_policy_resolves_institution_over_tenant_wide(self, db):
        from academic.models.institution import Institution

        school = Institution.objects.create(
            name="Governance Test School",
            short_name="GOV",
        )
        tenant_wide = AIDataPolicy.objects.create(allowed_regions=["us"])
        school_policy = AIDataPolicy.objects.create(
            institution=school,
            allowed_regions=["local"],
            self_hosted_only=True,
        )
        assert AIDataPolicy.resolve(school) == school_policy
        assert AIDataPolicy.resolve() == tenant_wide
