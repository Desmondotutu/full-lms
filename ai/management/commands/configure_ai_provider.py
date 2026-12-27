"""
Point AI features at a configured provider — the missing setup step.

Generation refuses to run until a feature is routed to a production
model (``ai.ops.route_chain``), and until now creating that
``AIModel`` + ``AIFeatureRoute`` pair was API-only. This command does
it idempotently from the shell:

    python manage.py configure_ai_provider --display-name FreeLLM

Defaults target a generic OpenAI-compatible endpoint
(``custom_openai``) and route the generator/tutor features to it at
priority 1. Re-running updates the same rows; it never duplicates
them, and re-using a priority replaces that slot in the chain.

Credentials are **not** handled here. The endpoint, key and wire model
name come from environment variables read at process start
(``CUSTOM_OPENAI_BASE_URL`` / ``CUSTOM_OPENAI_API_KEY`` /
``CUSTOM_OPENAI_MODEL``); this command only reports whether they are
set, never their values. Note the base-URL convention: requests post
to ``{CUSTOM_OPENAI_BASE_URL}/chat/completions``, so set the base URL
to whatever prefix your provider expects before that path (for many
gateways that is ``http://host:port/v1``; for some it is just
``http://host:port``).
"""
import os

from django.core.management.base import BaseCommand, CommandError

from ai.models import AIModel
from ai.ops import assign_provider
from ai.provider_config import MODEL_REGISTRY, PROVIDER_CONFIGS

DEFAULT_FEATURES = (
    "course_design,assessment_generation,announcement_generation,tutor"
)

#: Env vars that must be set (in the server process) per provider.
#: Values are never printed — only whether each is present.
ENV_CHECKLIST = {
    "custom_openai": (
        "CUSTOM_OPENAI_BASE_URL",
        "CUSTOM_OPENAI_API_KEY",
        "CUSTOM_OPENAI_MODEL",
    ),
}


def _registry_key_for(provider: str) -> str:
    """First registry key belonging to ``provider`` (its placeholder)."""
    for key, info in MODEL_REGISTRY.items():
        if info.provider == provider:
            return key
    return ""


class Command(BaseCommand):
    help = (
        "Create/update a production AIModel and route AI features to it. "
        "Idempotent. Credentials stay in environment variables; for "
        "custom_openai set CUSTOM_OPENAI_BASE_URL, CUSTOM_OPENAI_API_KEY "
        "and CUSTOM_OPENAI_MODEL (requests post to "
        "{CUSTOM_OPENAI_BASE_URL}/chat/completions)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--provider", default="custom_openai",
            help="Provider name from ai.provider_config (default: custom_openai).",
        )
        parser.add_argument(
            "--display-name", default="",
            help="Human name shown in the UI, e.g. FreeLLM.",
        )
        parser.add_argument(
            "--model-id", default="",
            help="Registry model key (default: the provider's registry entry, "
                 "e.g. custom/default). The wire model name for custom_openai "
                 "comes from CUSTOM_OPENAI_MODEL, not from this row.",
        )
        parser.add_argument("--model-version", default="1",
                            help="AIModel version label (default: 1).")
        parser.add_argument(
            "--features", default=DEFAULT_FEATURES,
            help="Comma-separated feature names to route "
                 f"(default: {DEFAULT_FEATURES}).",
        )
        parser.add_argument(
            "--priority", type=int, default=1,
            help="Slot in each feature's failover chain (default: 1).",
        )
        parser.add_argument(
            "--capabilities",
            default="essay_generation,writing_feedback",
            help="Comma-separated AIModel capability values.",
        )

    def handle(self, *args, **options):
        provider = options["provider"].strip()
        if provider not in PROVIDER_CONFIGS:
            known = ", ".join(sorted(PROVIDER_CONFIGS))
            raise CommandError(
                f"Unknown provider '{provider}'. Known providers: {known}.")

        model_id = options["model_id"].strip() or _registry_key_for(provider)
        if not model_id:
            raise CommandError(
                f"No registry model for provider '{provider}'; "
                "pass --model-id explicitly.")
        if model_id not in MODEL_REGISTRY:
            raise CommandError(
                f"Model '{model_id}' is not in the model registry; "
                "create_backend would refuse it. Use a registry key "
                f"(for {provider}: {_registry_key_for(provider) or 'none'}).")

        display_name = (
            options["display_name"].strip()
            or MODEL_REGISTRY[model_id].display_name
        )
        capabilities = [
            c.strip() for c in options["capabilities"].split(",") if c.strip()
        ]
        features = [
            f.strip() for f in options["features"].split(",") if f.strip()
        ]
        if not features:
            raise CommandError("No features given; nothing to route.")

        model, created = AIModel.objects.update_or_create(
            provider=provider,
            model_id=model_id,
            version=options["model_version"],
            defaults={
                "display_name": display_name,
                "capabilities": capabilities,
                "deployment_status": "production",
            },
        )
        verb = "Created" if created else "Updated"
        self.stdout.write(
            f"{verb} AIModel: {display_name} "
            f"(provider={provider}, model_id={model_id}, "
            f"version={options['model_version']}, status=production)")

        for feature in features:
            route = assign_provider(
                feature=feature, model=model, priority=options["priority"])
            self.stdout.write(
                f"Routed {feature} #{route.priority} -> {display_name}")

        checklist = ENV_CHECKLIST.get(provider, ())
        if checklist:
            self.stdout.write(
                "Environment (read at server start; restart after changing):")
            for name in checklist:
                state = "set" if os.getenv(name) else "MISSING"
                self.stdout.write(f"  {name}: {state}")
            if provider == "custom_openai":
                self.stdout.write(
                    "  CUSTOM_OPENAI_REGION: "
                    f"{os.getenv('CUSTOM_OPENAI_REGION', 'local (default)')}")
                self.stdout.write(
                    "Requests post to {CUSTOM_OPENAI_BASE_URL}/chat/completions "
                    "with model = CUSTOM_OPENAI_MODEL.")
            if any(not os.getenv(name) for name in checklist):
                self.stdout.write(self.style.WARNING(
                    "Some env vars are missing in this process — generation "
                    "will refuse until they are set and the server restarted."))
