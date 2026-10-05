"""
Cross-check every i18n key the frontend references against all five locales.

A missing key does not fail the build: i18next falls back to printing the key,
so a sprint that adds a sidebar entry in one language and forgets the other four
ships a UI with "nav.simulators" typed where "Simulators" belongs. That is
exactly what happened when Sprint 15 added the simulator link, so this runs as
part of the gate instead.

Usage:  python scripts/check_i18n_keys.py [--fix]
"""
from __future__ import annotations

import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
LOCALES = ROOT / "src" / "i18n" / "locales"

# `t('a.b')` and `labelKey: 'a.b'` are translation lookups.
#
# `label: 'X'` deliberately is NOT matched: in this codebase `label` is mostly a
# display string on a data row ("Available", "Enrolled"), and treating those as
# keys reported ~180 phantom gaps per locale.
KEY_PATTERNS = [
    re.compile(r"""\bt\(\s*['"]([a-zA-Z][\w.]*)['"]"""),
    re.compile(r"""\blabelKey:\s*['"]([a-zA-Z][\w.]*)['"]"""),
]


def referenced_keys() -> set[str]:
    keys: set[str] = set()
    for path in SRC.rglob("*.ts*"):
        if "i18n" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for pattern in KEY_PATTERNS:
            for key in pattern.findall(text):
                # `t('theme.announce.' + x)` is a prefix, not a key; the
                # concrete keys under it are checked on their own.
                if key.endswith("."):
                    continue
                keys.add(key)
    return keys


def flatten(tree: dict, prefix: str = "") -> set[str]:
    out: set[str] = set()
    for key, value in tree.items():
        full = f"{prefix}{key}"
        if isinstance(value, dict):
            out |= flatten(value, f"{full}.")
        else:
            out.add(full)
    return out


def main() -> int:
    wanted = referenced_keys()
    failures = 0
    for locale in sorted(p.name for p in LOCALES.iterdir() if p.is_dir()):
        path = LOCALES / locale / "translation.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        have = flatten(data)
        missing = sorted(wanted - have)
        if missing:
            failures += 1
            print(f"{locale}: {len(missing)} missing key(s)")
            for key in missing:
                print(f"    {key}")
    if failures:
        print(f"\n{failures} locale(s) incomplete. Add the labels before shipping.")
        return 1
    print(f"All {len(list(LOCALES.iterdir()))} locales cover "
          f"{len(wanted)} referenced key(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())