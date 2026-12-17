"""Check (and optionally repair) a development database against the seeds.

The seeders take every password from ``core_platform/dev_credentials.py``. A
long-lived dev database can still drift from it — an account whose password was
changed by hand then fails every documented login, and the failure looks like a
broken app rather than stale credentials.

Run from ``flexicash-saas``:

    .venv/Scripts/python.exe scripts/align_dev_credentials.py          # report only
    .venv/Scripts/python.exe scripts/align_dev_credentials.py --apply  # reset drifted rows
"""

import os
import sys
from pathlib import Path

import django

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "flexicash.settings")
django.setup()

from django.contrib.auth import get_user_model  # noqa: E402

from core_platform.dev_credentials import DEV_CREDENTIALS  # noqa: E402


def main() -> int:
    apply = "--apply" in sys.argv
    User = get_user_model()
    drifted = 0
    for email, password in DEV_CREDENTIALS.items():
        user = User.objects.filter(email=email).first()
        if user is None:
            print(f"missing  {email}")
            continue
        if user.check_password(password):
            print(f"ok       {email}")
            continue
        drifted += 1
        print(f"drifted  {email} (expected the documented password)")
        if apply:
            user.set_password(password)
            user.save(update_fields=["password"])
            print(f"reset    {email}")

    if drifted and not apply:
        print(f"\n{drifted} account(s) drifted. Re-run with --apply to reset them.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
