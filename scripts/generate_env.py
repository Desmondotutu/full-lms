#!/usr/bin/env python3
"""
AviatoLMS Environment Variable Manager (DEC-18)

Validates and generates .env files based on .env.example and Django settings.

Usage:
    python scripts/generate_env.py --check              # Validate current .env
    python scripts/generate_env.py --generate           # Interactive .env creation
    python scripts/generate_env.py --validate-production # Check security settings
    python scripts/generate_env.py --check --file .env.production  # Check a specific file
"""

import argparse
import os
import re
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Configuration: Map of every known env var and its metadata
# ---------------------------------------------------------------------------

REQUIRED_VARS = {
    "DJANGO_SECRET_KEY": {
        "description": "Django secret key for cryptographic signing",
        "generate": "python -c \"import secrets; print(secrets.token_urlsafe(50))\"",
        "section": "Django Core",
    },
    "PGHOST": {
        "description": "PostgreSQL server hostname",
        "section": "Database",
    },
    "PGUSER": {
        "description": "PostgreSQL username",
        "section": "Database",
    },
    "PGPASSWORD": {
        "description": "PostgreSQL password",
        "section": "Database",
    },
    "PGDATABASE": {
        "description": "PostgreSQL database name",
        "section": "Database",
    },
    "REDIS_URL": {
        "description": "Redis connection URL (broker + result backend)",
        "section": "Redis & Celery",
    },
}

RECOMMENDED_VARS = {
    "DEBUG": {
        "description": "Debug mode (must be False in production)",
        "default": "False",
        "section": "Django Core",
    },
    "ALLOWED_HOSTS": {
        "description": "Comma-separated allowed host/domain names",
        "section": "Django Core",
    },
    "CSRF_TRUSTED_ORIGINS": {
        "description": "Comma-separated CSRF trusted origins",
        "section": "Django Core",
    },
    "CORS_ALLOWED_ORIGINS": {
        "description": "Comma-separated CORS allowed origins",
        "section": "Django Core",
    },
    "SITE_URL": {
        "description": "Public-facing site URL",
        "default": "http://localhost:8000",
        "section": "Django Core",
    },
    "BASE_DOMAIN": {
        "description": "Base domain for tenant routing",
        "default": "localhost",
        "section": "Django Core",
    },
    "PGPORT": {
        "description": "PostgreSQL server port",
        "default": "5432",
        "section": "Database",
    },
    "EMAIL_HOST": {
        "description": "SMTP server hostname",
        "default": "smtp.gmail.com",
        "section": "Email",
    },
    "EMAIL_PORT": {
        "description": "SMTP port",
        "default": "587",
        "section": "Email",
    },
    "EMAIL_USE_TLS": {
        "description": "Enable SMTP TLS",
        "default": "True",
        "section": "Email",
    },
    "EMAIL_HOST_USER": {
        "description": "SMTP authentication username",
        "section": "Email",
    },
    "EMAIL_HOST_PASSWORD": {
        "description": "SMTP authentication password",
        "section": "Email",
    },
    "AWS_S3_ENDPOINT_URL": {
        "description": "S3-compatible endpoint URL for object storage",
        "section": "Object Storage",
    },
    "AWS_S3_REGION_NAME": {
        "description": "S3 region name",
        "default": "us-east-1",
        "section": "Object Storage",
    },
    "AWS_ACCESS_KEY_ID": {
        "description": "S3 access key ID (empty = use local filesystem)",
        "section": "Object Storage",
    },
    "AWS_SECRET_ACCESS_KEY": {
        "description": "S3 secret access key",
        "section": "Object Storage",
    },
    "AWS_STORAGE_BUCKET_NAME": {
        "description": "S3 bucket name for media files",
        "default": "aviatolms-media",
        "section": "Object Storage",
    },
    "OPENAI_API_KEY": {
        "description": "OpenAI API key for AI assessment features",
        "section": "AI Configuration",
    },
    "SENTRY_DSN": {
        "description": "Sentry Data Source Name for error monitoring",
        "section": "Observability",
    },
    "SENTRY_ENVIRONMENT": {
        "description": "Sentry environment tag",
        "default": "production",
        "section": "Observability",
    },
    "FLOWER_PASSWORD": {
        "description": "Flower dashboard password",
        "section": "Monitoring",
    },
}

PRODUCTION_SECURITY_CHECKS = {
    "DEBUG": {
        "expected": "False",
        "message": "DEBUG must be False in production",
    },
    "HSTS_ENABLED": {
        "expected": "true",
        "message": "HSTS_ENABLED should be 'true' in production",
    },
    "DJANGO_SECRET_KEY": {
        "forbidden": [
            "change-me",
            "change-me-in-production",
            "your-secret-key",
            "dev-secret-key",
            "insecure",
        ],
        "message": "DJANGO_SECRET_KEY appears to be a default/placeholder value",
    },
    "CSP_REPORT_ONLY": {
        # "false" is enforcing (recommend for production), "true" is report-only
        # (acceptable transitional state during CSP rollout)
        "message": "CSP_REPORT_ONLY should be 'false' (enforcing mode) in production; 'true' is acceptable during initial CSP rollout only",
    },
}

# ---------------------------------------------------------------------------
# .env parsing
# ---------------------------------------------------------------------------

_ENV_LINE_RE = re.compile(
    r"^\s*(?:export\s+)?([a-zA-Z_][a-zA-Z0-9_]*)\s*=\s*(.*)$"
)


def parse_env_file(filepath: str) -> dict[str, str]:
    """Parse a .env file and return a dict of key-value pairs.

    Handles:
      - KEY=value
      - export KEY=value
      - Quoted values ('value', "value")
      - Trademark characters (u2122) stripped for comparison
    """
    env_vars: dict[str, str] = {}
    file_path = Path(filepath)
    if not file_path.exists():
        return env_vars

    with open(file_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            # Skip comments and empty lines
            if not line or line.startswith("#"):
                continue
            match = _ENV_LINE_RE.match(line)
            if not match:
                continue
            key, value = match.group(1), match.group(2)
            # Strip surrounding quotes
            if len(value) >= 2:
                if (value.startswith('"') and value.endswith('"')) or (
                    value.startswith("'") and value.endswith("'")
                ):
                    value = value[1:-1]
            # Strip smart-quote artifacts (trademark u2122)
            value = value.strip("™")
            env_vars[key] = value
    return env_vars


# ---------------------------------------------------------------------------
# Check command
# ---------------------------------------------------------------------------


def check_env(env_file: str) -> int:
    """Validate a .env file. Returns exit code (0 = ok, 1 = errors found)."""
    env_vars = parse_env_file(env_file)
    errors: list[str] = []

    # Require vars to have a non-empty value
    required_missing = [k for k in REQUIRED_VARS if not env_vars.get(k)]
    if required_missing:
        errors.append("Missing REQUIRED variables:")
        for var in required_missing:
            info = REQUIRED_VARS[var]
            errors.append(f"  - {var}: {info['description']}")

    # Recommended vars only need to be present (empty is valid, e.g. SENTRY_DSN="");
    # but if missing from .env entirely, flag it so devs know they exist.
    recommended_missing = [k for k in RECOMMENDED_VARS if k not in env_vars]
    if recommended_missing:
        errors.append("")
        errors.append("Missing RECOMMENDED variables (not present in .env at all):")
        for var in recommended_missing:
            info = RECOMMENDED_VARS[var]
            errors.append(f"  - {var}: {info['description']}")

    if errors:
        print(f"FAIL: {env_file} has issues:\n")
        print("\n".join(errors))
        return 1

    found_required = [k for k in REQUIRED_VARS if env_vars.get(k)]
    found_recommended = [k for k in RECOMMENDED_VARS if env_vars.get(k)]
    print(f"OK: {env_file} is valid.")
    print(f"  {len(found_required)}/{len(REQUIRED_VARS)} required vars present")
    print(f"  {len(found_recommended)}/{len(RECOMMENDED_VARS)} recommended vars present")
    return 0


# ---------------------------------------------------------------------------
# Validate-production command
# ---------------------------------------------------------------------------


def validate_production(env_file: str) -> int:
    """Check production-specific security settings. Returns exit code."""
    env_vars = parse_env_file(env_file)
    errors: list[str] = []

    for var_name, check in PRODUCTION_SECURITY_CHECKS.items():
        actual = env_vars.get(var_name, "")

        if "expected" in check:
            expected = check["expected"]
            if actual.lower() != expected.lower():
                errors.append(
                    f"  - {var_name}: expected '{expected}', got '{actual}' — {check['message']}"
                )

        if "forbidden" in check and actual:
            lower_actual = actual.lower()
            for forbidden in check["forbidden"]:
                if forbidden.lower() in lower_actual:
                    errors.append(
                        f"  - {var_name}: value contains '{forbidden}' — {check['message']}"
                    )
                    break

    # Additional checks
    if env_vars.get("DEBUG", "").lower() == "true":
        errors.append(
            "  - SECURE_SSL_REDIRECT: will be False because DEBUG=True (hardcoded in settings.py)"
        )
        errors.append(
            "  - CSRF_COOKIE_SECURE: will be False because DEBUG=True (hardcoded in settings.py)"
        )
        errors.append(
            "  - SESSION_COOKIE_SECURE: will be False because DEBUG=True (hardcoded in settings.py)"
        )

    if not env_vars.get("CORS_ALLOWED_ORIGINS"):
        errors.append(
            "  - CORS_ALLOWED_ORIGINS: not set; will default to localhost:3000 only"
        )

    if errors:
        print(f"FAIL: {env_file} has production security issues:\n")
        print("\n".join(errors))
        return 1

    print(f"OK: {env_file} passes production security checks.")
    return 0


# ---------------------------------------------------------------------------
# Generate command (interactive)
# ---------------------------------------------------------------------------


def generate_env(output_file: str) -> int:
    """Interactively generate a .env file from .env.example."""
    example_path = Path(output_file).parent / ".env.example"
    if not example_path.exists():
        print(
            f"ERROR: .env.example not found at {example_path}. "
            "Run from the project root."
        )
        return 1

    print("AviatoLMS Environment Generator")
    print("=" * 50)
    print(f"Creating {output_file} from {example_path}")
    print("Press Enter to accept defaults shown in [brackets].\n")

    # Read the example file
    with open(example_path, encoding="utf-8") as f:
        lines = f.readlines()

    output_lines: list[str] = []
    env_vars_defined: set[str] = set()

    for line in lines:
        stripped = line.strip()

        # Preserve comments and section headers
        if stripped.startswith("#") or not stripped:
            output_lines.append(line.rstrip())
            continue

        # Parse key=value lines
        match = _ENV_LINE_RE.match(stripped)
        if not match:
            output_lines.append(line.rstrip())
            continue

        key = match.group(1)
        default_val = match.group(2)

        # Strip quotes from default
        if len(default_val) >= 2 and (
            (default_val.startswith('"') and default_val.endswith('"'))
            or (default_val.startswith("'") and default_val.endswith("'"))
        ):
            default_val = default_val[1:-1]

        # Determine if this is required
        info = REQUIRED_VARS.get(key) or RECOMMENDED_VARS.get(key) or {}
        desc = info.get("description", f"Set {key}")

        # Special handling based on default value
        if default_val == "<REQUIRED>":
            prompt = f"{key} [{desc} — REQUIRED]: "
            user_val = input(prompt).strip()
            while not user_val:
                print(f"  ERROR: {key} is REQUIRED. Please provide a value.")
                user_val = input(prompt).strip()
            output_lines.append(f"{key}={user_val}")
            env_vars_defined.add(key)

        elif default_val == "":
            prompt = f"{key} [{desc} — optional, default: empty]: "
            user_val = input(prompt).strip()
            output_lines.append(f"{key}={user_val}")
            if user_val:
                env_vars_defined.add(key)

        else:
            prompt = f"{key} [{desc}] [{default_val}]: "
            user_val = input(prompt).strip()
            output_lines.append(f"{key}={user_val or default_val}")
            if user_val or default_val:
                env_vars_defined.add(key)

    # Write output
    output_path = Path(output_file)
    if output_path.exists():
        overwrite = input(f"\n{output_file} already exists. Overwrite? [y/N]: ").strip().lower()
        if overwrite != "y":
            print("Aborted.")
            return 0

    with open(output_path, "w", encoding="utf-8") as f:
        f.write("\n".join(output_lines) + "\n")

    print(f"\nCreated {output_file}")
    print("Run validation:")
    print(f"  python scripts/generate_env.py --check --file {output_file}")
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(
        description="AviatoLMS Environment Variable Manager (DEC-18)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate that the .env file has all required vars",
    )
    parser.add_argument(
        "--generate",
        action="store_true",
        help="Interactively create a .env from .env.example",
    )
    parser.add_argument(
        "--validate-production",
        action="store_true",
        help="Check production-specific security settings",
    )
    parser.add_argument(
        "--file",
        default=".env",
        help="Path to the .env file to check/generate (default: .env)",
    )

    args = parser.parse_args()

    # Default to project root .env if relative
    env_file = args.file
    if not os.path.isabs(env_file):
        # Resolve relative to current working directory
        env_file = os.path.join(os.getcwd(), env_file)

    if args.validate_production:
        return validate_production(env_file)

    if args.check:
        return check_env(env_file)

    if args.generate:
        return generate_env(env_file)

    # Default: show help if no action specified
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
