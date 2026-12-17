"""
Live smoke test for the Sprint-30 flight briefing/debrief endpoints.

Unlike tests/ai/test_flight_briefings.py — where every test installs a fake
transport — this script calls the endpoints through the *real* provider
backend (``ai.ops._default_transport`` → ``ai.services.create_backend``), so
it answers one question the mocked suite cannot: does the whole chain —
route → model → provider adapter → vendor API — actually work against the
provider this deployment is configured for?

What it does, in order:

1. Preflight — checks the provider has an API key (or is self-hosted) and
   that the model exists in ``ai.provider_config.MODEL_REGISTRY``. Exits
   before spending anything if either is missing.
2. Seeds a throwaway student with a small flight history in the test
   tenant, and points the ``flight_briefing`` / ``flight_debrief`` routes
   at the chosen model.
3. POSTs a briefing generation, asserts the draft shape (and that the
   seeded PII remark was redacted), then confirms the draft is NOT yet on
   the pilot's list.
4. POSTs a debrief generation grounded in one logged session.
5. Walks the review desk: submit → approve (by a second staff member —
   self-approval is refused server-side) → publish.
6. Confirms the published briefing is what the pilot's list returns.

Everything it creates is tagged with a uuid prefix and deleted at the end
unless ``--keep`` is passed. The AIModel row and feature routes are left in
place either way — they are configuration, not data.

Run (from flexicash-saas/, with the provider key in the environment):

  .venv/Scripts/python scripts/smoke_flight_briefings.py
  .venv/Scripts/python scripts/smoke_flight_briefings.py --provider openai --model gpt-4o-mini
  .venv/Scripts/python scripts/smoke_flight_briefings.py --provider ollama --model llama3.1

Exit codes: 0 — every check passed; 1 — an endpoint check failed (refusal
bodies are printed verbatim); 2 — preflight failure, nothing was spent.
"""

from __future__ import annotations

import argparse
import os
import sys
import uuid

sys.path.insert(0, ".")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "flexicash.settings")

import django  # noqa: E402

django.setup()

from contextlib import contextmanager  # noqa: E402

from django.utils import timezone  # noqa: E402

from ai.provider_config import MODEL_REGISTRY, PROVIDER_CONFIGS  # noqa: E402


@contextmanager
def schema_context(*_args, **_kwargs):
    """Single-app installation: every table lives in the one 'public'
    schema, so schema scoping is a no-op. Kept as a named context manager
    so the smoke script's ``--schema`` call sites still read clearly."""
    yield


TEST_DOMAIN_DEFAULT = "test.localhost"

# provider → the env var its API key is read from (for the preflight message)
KEY_ENV_VARS = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "google_gemini": "GEMINI_API_KEY",
    "mistral": "MISTRAL_API_KEY",
    "meta_llama": "LLAMA_API_KEY",
    "cohere": "COHERE_API_KEY",
    "azure_openai": "AZURE_OPENAI_API_KEY",
    "custom_openai": "CUSTOM_OPENAI_API_KEY",
}


class _Checks:
    """Counting checker: a failed check never raises — it records and lets
    the run continue where that is safe, then reports at the end."""

    def __init__(self) -> None:
        self.passed = 0
        self.failures: list[str] = []

    def ok(self, label: str, detail: str = "") -> None:
        self.passed += 1
        suffix = f" — {detail}" if detail else ""
        print(f"  [PASS] {label}{suffix}")

    def fail(self, label: str, response=None) -> None:
        self.failures.append(label)
        print(f"  [FAIL] {label}")
        if response is not None:
            try:
                print("    response:", response.status_code, response.data)
            except Exception:
                print("    response:", response.status_code, response.content)

    def check(self, label: str, response, expect: int) -> dict | None:
        """Assert one status code; return ``response.data`` on success."""
        if response.status_code == expect:
            self.ok(label, f"HTTP {expect}")
            return response.data
        self.fail(label, response)
        return None


def _http(
    checks: _Checks, label: str, client, method: str, path: str, expect: int, data=None
) -> dict | None:
    """One HTTP step. The DRF test client re-raises any non-DRF exception
    the view lets escape — e.g. the RuntimeError a live provider failure
    raises out of ops.generate — so catch it here and record a FAIL
    instead of crashing the run (and skipping cleanup)."""
    try:
        if method == "post":
            response = client.post(path, data, format="json")
        else:
            response = client.get(path, data or {}, format="json")
    except Exception as exc:
        checks.fail(f"{label} — request raised: {type(exc).__name__}: {exc}")
        return None
    return checks.check(label, response, expect)


def _preflight(provider: str, model_key: str) -> None:
    """Refuse before anything is created or spent."""
    config = PROVIDER_CONFIGS.get(provider)
    if config is None:
        print(f"SMOKE ABORTED: unknown provider '{provider}'. Known: {sorted(PROVIDER_CONFIGS)}")
        sys.exit(2)
    info = MODEL_REGISTRY.get(model_key)
    if info is None:
        print(
            f"SMOKE ABORTED: model '{model_key}' is not in MODEL_REGISTRY — "
            "ai.services.create_backend refuses unknown model keys. Try one "
            f"of: {sorted(MODEL_REGISTRY)}"
        )
        sys.exit(2)
    if info.provider != provider:
        print(
            f"SMOKE ABORTED: model '{model_key}' belongs to provider "
            f"'{info.provider}', not '{provider}' — pass --model from that "
            "provider's section of MODEL_REGISTRY. Nothing was spent."
        )
        sys.exit(2)
    if config.requires_api_key and not config.api_key:
        env_var = KEY_ENV_VARS.get(provider, "its API key variable")
        print(
            f"SMOKE ABORTED: provider '{provider}' has no API key "
            f"configured — set {env_var} and retry. Nothing was spent."
        )
        sys.exit(2)
    if provider == "custom_openai" and not config.base_url:
        print(
            "SMOKE ABORTED: provider 'custom_openai' needs "
            "CUSTOM_OPENAI_BASE_URL. Nothing was spent."
        )
        sys.exit(2)


def _print_draft(label: str, draft: dict) -> None:
    print(
        f"    {label}: provider={draft['provider_name']} "
        f"model={draft['model_name']} redactions={draft['redactions']} "
        f"degraded={draft['degraded']}"
    )
    preview = " ".join(draft["text"].split())[:180]
    print(f"    text[:180]: {preview}...")


def cleanup(tag: str) -> None:
    """Delete every row this run tagged with ``tag`` — own-rows cleanup,
    the same discipline as the aviation test suites."""
    from academic.models.institution import Institution
    from accounts.models import CustomUser
    from ai.models import AIContentDraft, AIDraftEvent
    from aviation.models import AircraftType, FlightLogEntry
    from communications.models import AuditEvent

    # Users are created as "{prefix}_{tag}@aviatolms.com"; the suffix is
    # the stable match key (distinct per run via the uuid tag).
    user_match = f"_{tag}@aviatolms.com"

    # Drafts/events/audit first: they point at users and institutions, so
    # deleting them explicitly beats relying on CASCADE.
    drafts = AIContentDraft.objects.filter(requested_by__email__endswith=user_match)
    AIDraftEvent.objects.filter(draft__in=drafts).delete()
    drafts.delete()
    AuditEvent.objects.filter(
        action__startswith="ai.flight_", actor_email__endswith=user_match
    ).delete()

    institutions = Institution.objects.filter(name__endswith=tag)
    FlightLogEntry.objects.filter(aircraft_type__institution__in=institutions).delete()
    AircraftType.objects.filter(institution__in=institutions).delete()
    institutions.delete()
    CustomUser.objects.filter(email__endswith=user_match).delete()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Live smoke test: flight briefings/debriefs vs a real AI provider."
    )
    parser.add_argument(
        "--provider",
        default="openai",
        help="Provider name from ai.provider_config (default: openai)",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="MODEL_REGISTRY key (defaults to the provider default, e.g. gpt-4o-mini for openai)",
    )
    parser.add_argument("--schema", default="test", help="Tenant schema to run in (default: test)")
    parser.add_argument(
        "--domain",
        default=TEST_DOMAIN_DEFAULT,
        help="Tenant hostname for the test client (default: test.localhost)",
    )
    parser.add_argument(
        "--keep", action="store_true", help="Do not delete the seeded data and drafts."
    )
    parser.add_argument(
        "--skip-review",
        action="store_true",
        help="Stop after generation; skip the review-desk lifecycle steps.",
    )
    args = parser.parse_args()

    tag = f"smoke{uuid.uuid4().hex[:8]}"
    if args.provider in PROVIDER_CONFIGS:
        model_key = args.model or PROVIDER_CONFIGS[args.provider].default_model
    else:
        model_key = args.model

    _preflight(args.provider, model_key)

    # The mock-free path is the whole point: guarantee no transport is
    # installed, so ops uses the real backend registry.
    from ai import ops

    ops.set_transport(None)

    print(
        f"Smoke target: provider={args.provider} model={model_key} "
        f"schema={args.schema} domain={args.domain}"
    )

    checks = _Checks()
    created: dict = {}

    try:
        with schema_context(args.schema):
            from rest_framework.test import APIClient

            from academic.models.institution import Institution
            from accounts.models import CustomUser
            from ai import ops as ai_ops
            from ai.models import AIModel
            from aviation.models import AircraftType, FlightLogEntry

            # ── Configuration: model + feature routes ───────────────────
            info = MODEL_REGISTRY[model_key]
            model, created_flag = AIModel.objects.get_or_create(
                provider=args.provider,
                model_id=model_key,
                version="1",
                defaults={
                    "display_name": info.display_name,
                    "capabilities": ["flight_briefing", "flight_debrief"],
                    "deployment_status": "production",
                    "cost_per_1k_input_tokens": str(round(info.input_price_per_1m / 1000, 6)),
                    "cost_per_1k_output_tokens": str(round(info.output_price_per_1m / 1000, 6)),
                },
            )
            if model.deployment_status != "production":
                model.deployment_status = "production"
                model.save(update_fields=["deployment_status"])
            print(f"  AIModel {'created' if created_flag else 'reused'}: {model}")

            for feature in ("flight_briefing", "flight_debrief"):
                current = ai_ops.route_chain(feature)[:1]
                if current and current[0].model_id != model.pk:
                    print(
                        f"  NOTE: '{feature}' was routed to "
                        f"{current[0].model.display_name}; re-pointing at "
                        f"{model.display_name} for this smoke run."
                    )
                ai_ops.assign_provider(feature=feature, model=model, priority=1)

            # ── Seed: institution, aircraft, student, reviewer ──────────
            institution = Institution.objects.create(
                name=f"FlightAI Smoke {tag}",
                short_name=f"FS{tag[:6]}",
            )
            created["institution_pk"] = institution.pk
            aircraft = AircraftType.objects.create(
                institution=institution,
                code=f"C172-{tag[:6]}",
                manufacturer="Cessna",
            )
            created["aircraft_pk"] = aircraft.pk

            def _user(prefix: str, role: str):
                return CustomUser.objects.create_user(
                    email=f"{prefix}_{tag}@aviatolms.com",
                    password="Str0ngPass!2345",
                    first_name=prefix.title(),
                    last_name="Smoke",
                    role=role,
                    is_active=True,
                )

            student = _user("flsmokestudent", "student")
            reviewer = _user("flsmokereviewer", "instructor")
            created["user_emails"] = [student.email, reviewer.email]

            # One entry whose remarks carry a bare email: the redaction
            # pass must strip it before the provider sees the material.
            entry = FlightLogEntry.objects.create(
                student=student,
                aircraft_type=aircraft,
                kind="flight",
                duration_minutes=90,
                date=timezone.localdate() - timezone.timedelta(days=1),
                scenario="Pattern work, two touch-and-gos",
                remarks=f"Contact student at {tag}@example.com about the flare.",
            )
            FlightLogEntry.objects.create(
                student=student,
                aircraft_type=aircraft,
                kind="flight",
                duration_minutes=60,
                date=timezone.localdate() - timezone.timedelta(days=7),
                scenario="Steep turns and slow flight",
            )
            created["log_entry_pk"] = entry.pk

            def _client(user):
                client = APIClient(SERVER_NAME=args.domain)
                client.force_authenticate(user)
                return client

            # ── 1. Briefing generation against the real provider ────────
            print("\n1) POST /api/ai/flight/briefings/generate/")
            brief = _http(
                checks,
                "briefing generate",
                _client(student),
                "post",
                "/api/ai/flight/briefings/generate/",
                201,
                {"student": "me"},
            )
            if brief is None:
                return _finish(args, checks)
            try:
                assert brief["text"], "provider returned empty text"
            except (KeyError, AssertionError) as exc:
                checks.fail(f"briefing body well-formed ({exc})")
                return _finish(args, checks)
            _print_draft("briefing", brief)
            if brief["redactions"] < 1:
                checks.fail("seeded PII remark was redacted (redactions >= 1)")
            else:
                checks.ok("seeded PII remark was redacted before the provider call")

            # ── 2. The draft is NOT on the pilot's list yet ─────────────
            listed = _http(
                checks,
                "briefings list (pre-publish)",
                _client(student),
                "get",
                "/api/ai/flight/briefings/",
                200,
                {"student": "me"},
            )
            if listed is not None:
                if listed["items"] != []:
                    checks.fail("briefing draft hidden until published", None)
                    print("    items:", listed["items"])
                else:
                    checks.ok("briefing draft hidden until published")

            # ── 3. Debrief, grounded in the seeded log entry ────────────
            print("\n2) POST /api/ai/flight/debriefs/generate/")
            debrief = _http(
                checks,
                "debrief generate",
                _client(student),
                "post",
                "/api/ai/flight/debriefs/generate/",
                201,
                {"flight_log": entry.pk},
            )
            if debrief is not None:
                _print_draft("debrief", debrief)
                created["draft_pks"] = [brief["draft_id"], debrief["draft_id"]]
            else:
                created["draft_pks"] = [brief["draft_id"]]

            # ── 4. Review desk lifecycle ─────────────────────────────────
            if args.skip_review:
                print("\n3) review desk: skipped (--skip-review)")
            elif debrief is not None:
                print("\n3) Review desk: submit → approve (second staff) → publish")
                draft_id = brief["draft_id"]
                for action, actor in (
                    ("submit", student),
                    ("approve", reviewer),
                    ("publish", reviewer),
                ):
                    if (
                        _http(
                            checks,
                            f"draft {action}",
                            _client(actor),
                            "post",
                            f"/api/ai/drafts/{draft_id}/{action}/",
                            200,
                        )
                        is None
                    ):
                        return _finish(args, checks)

                published = _http(
                    checks,
                    "briefings list (published)",
                    _client(student),
                    "get",
                    "/api/ai/flight/briefings/",
                    200,
                    {"student": "me"},
                )
                if published is not None:
                    items = published["items"]
                    if len(items) < 1:
                        checks.fail("published briefing listed for the pilot")
                    else:
                        doc = items[0]
                        checks.ok(
                            "published briefing listed for the pilot",
                            f"title={doc['title']!r} approver={doc['approved_by']!r}",
                        )
    finally:
        if not args.keep:
            try:
                # Same tenant schema as the seeding — outside it the
                # tag-prefiltered queries would touch the public schema
                # and delete nothing.
                with schema_context(args.schema):
                    cleanup(tag)
            except Exception as exc:  # cleanup must not mask the result
                print(f"  (cleanup failed: {exc} — rows tagged {tag} left in place)")

    return _finish(args, checks)


def _finish(args, checks: _Checks) -> int:
    print(
        f"\nSMOKE {'PASSED' if not checks.failures else 'FAILED'}: "
        f"{checks.passed} passed, {len(checks.failures)} failed"
        + (f" — {checks.failures}" if checks.failures else "")
    )
    if args.keep:
        print("  (--keep: seeded data left in place)")
    return 0 if not checks.failures else 1


if __name__ == "__main__":
    sys.exit(main())
