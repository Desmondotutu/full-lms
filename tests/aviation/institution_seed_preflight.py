"""CI preflight: aviation tests that POST to institution-scoped endpoints
must seed an Institution.

Why this exists
---------------
Several aviation create endpoints resolve the institution server-side
(``aviation/services/institutions.resolve_write_institution`` and the
``serializer.save(institution=...)`` sites). A test class that POSTs to
one of those without an ``Institution`` in the tenant either fails with a
confusing 400/refusal or — worse — silently depends on row order via
``Institution.objects.first()``. This bug class already bit us once
(the ``TestSafetyRiskRegister`` failures).

This module statically parses ``tests/aviation/test_*.py`` and fails with
a non-zero exit when a test (directly, or through a helper it calls)
POSTs to an institution-scoped endpoint without an institution being
seeded in scope. It is pure static analysis: no Django setup needed, so
CI can run it before the (slow) test job to fail fast.

What counts as "scoped"
-----------------------
Derived from the code, not hardcoded: the router prefixes in
``aviation/urls.py`` whose viewset resolves an institution on create
(calls ``resolve_write_institution`` or ``serializer.save(...,
institution=...)``). Collection POSTs and list-level actions on those
prefixes are flagged; detail URLs (``.../{id}/close/``) are not, because
creating the parent object is what needs the institution.

What counts as "seeded"
-----------------------
- the test (or a fixture it uses, transitively) has a parameter whose
  name mentions ``institution``,
- the test body (or a fixture body) creates one
  (``Institution.objects.create`` or a helper whose name mentions
  institution),
- the class seeds via a class-scoped fixture or ``setup_method``.

Escape hatch: put ``# preflight-skip`` on the line of the POST (or the
``def``) to acknowledge the seeding happens outside the file.

Usage:  python -m tests.aviation.institution_seed_preflight [paths...]
"""
from __future__ import annotations

import ast
import re
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SKIP_MARKER = "preflight-skip"
AVIATION_PREFIX = "/api/aviation/"


@dataclass
class Violation:
    file: Path
    line: int
    test: str
    endpoint: str
    reason: str

    def format(self) -> str:
        return (f"{self.file}:{self.line}: {self.test} POSTs to "
                f"{self.endpoint} without seeding an Institution "
                f"({self.reason})")


# ── Endpoint scoping, derived from the repo itself ──────────────────────────

_ROUTER_RE = re.compile(
    r'router\.register\(\s*r?"(aviation/[\w-]+)"\s*,\s*([A-Za-z_]\w*)\s*,')


def _router_prefixes(urls_text: str) -> dict[str, str]:
    """prefix path (e.g. aviation/simulators) -> viewset class name."""
    return dict(_ROUTER_RE.findall(urls_text))


def _class_creates_institution(class_node: ast.ClassDef) -> bool:
    """True if the viewset resolves an institution on create."""
    for node in ast.walk(class_node):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id == (
                    "resolve_write_institution"):
                return True
            if (isinstance(func, ast.Attribute) and func.attr == "save"
                    and any(kw.arg == "institution" for kw in node.keywords)):
                return True
    return False


def scoped_segments(repo_root: Path = REPO_ROOT) -> set[str]:
    """The path segments tests append to ``/api/aviation`` for endpoints
    whose create path resolves an institution server-side."""
    aviation = repo_root / "aviation"
    urls_text = (aviation / "urls.py").read_text(encoding="utf-8")
    prefix_to_viewset = _router_prefixes(urls_text)

    scoped_viewsets: set[str] = set()
    for py in aviation.glob("*.py"):
        try:
            tree = ast.parse(py.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and _class_creates_institution(
                    node):
                scoped_viewsets.add(node.name)

    return {
        prefix.rsplit("/", 1)[-1]
        for prefix, viewset in prefix_to_viewset.items()
        if viewset in scoped_viewsets
    }


# ── URL resolution (module constants + f-strings) ───────────────────────────

_DYNAMIC = "{?}"


def _module_constants(tree: ast.Module, module_dir: Path | None = None,
                      _seen: frozenset = frozenset()) -> dict[str, str]:
    """Resolve module-level string constants, following one another
    (``API = "/api/aviation"`` then ``AUDITS = f"{API}/compliance-audits"``).
    Constants imported from sibling test modules (a common pattern here:
    ``from tests.aviation.test_training_programs import API``) are resolved
    too. Dynamic parts inside f-strings become the ``{?}`` placeholder."""
    constants: dict[str, str] = {}

    if module_dir is not None:
        for node in tree.body:
            if not isinstance(node, ast.ImportFrom) or not node.module:
                continue
            sibling = module_dir / f"{node.module.rsplit('.', 1)[-1]}.py"
            if sibling in _seen or not sibling.is_file():
                continue
            try:
                sibling_tree = ast.parse(
                    sibling.read_text(encoding="utf-8"))
            except SyntaxError:
                continue
            imported = _module_constants(
                sibling_tree, module_dir, _seen | {sibling})
            for alias in node.names:
                if alias.name in imported:
                    constants[alias.asname or alias.name] = imported[
                        alias.name]

    def resolve(node: ast.expr) -> str | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.JoinedStr):
            parts = []
            for value in node.values:
                if isinstance(value, ast.Constant):
                    parts.append(str(value.value))
                elif isinstance(value, ast.FormattedValue):
                    inner = value.value
                    if isinstance(inner, ast.Name) and inner.id in constants:
                        parts.append(constants[inner.id])
                    else:
                        parts.append(_DYNAMIC)
                else:
                    parts.append(_DYNAMIC)
            return "".join(parts)
        return None

    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name):
            value = resolve(node.value)
            if value is not None:
                constants[node.targets[0].id] = value
    return constants


def _resolve_url(node: ast.expr, constants: dict[str, str]) -> str | None:
    """Best-effort resolution of a URL expression to a string, with
    dynamic parts replaced by ``{?}``. Unresolvable → None."""
    if isinstance(node, ast.Name) and node.id in constants:
        return constants[node.id]
    if isinstance(node, ast.JoinedStr):
        parts = []
        for value in node.values:
            if isinstance(value, ast.Constant):
                parts.append(str(value.value))
            elif isinstance(value, ast.FormattedValue):
                resolved = _resolve_url(value.value, constants)
                parts.append(resolved if resolved is not None else _DYNAMIC)
            else:
                parts.append(_DYNAMIC)
        return "".join(parts)
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _resolve_url(node.left, constants)
        right = _resolve_url(node.right, constants)
        if left is not None and right is not None:
            return left + right
    return None


_PK_RE = re.compile(r"^\d+$|^[0-9a-f]{8}-[0-9a-f]{4}-", re.IGNORECASE)


def _collection_segment(url: str, scoped: set[str]) -> str | None:
    """The scoped collection segment a URL POSTs to, or None.

    Matches collection POSTs (``/api/aviation/simulators/``) and
    list-level actions (``/api/aviation/competency-frameworks/import_easa_100ksa/``);
    detail URLs contain a pk or a dynamic ``{?}`` component and never match,
    because creating the parent object is what needs the institution.
    """
    idx = url.find(AVIATION_PREFIX)
    if idx == -1:
        return None
    rest = url[idx + len(AVIATION_PREFIX):]
    components = [c for c in rest.split("/") if c]
    if not components or len(components) > 2:
        return None
    if any(component == _DYNAMIC for component in components):
        return None
    if len(components) == 2 and _PK_RE.match(components[1]):
        return None
    return components[0] if components[0] in scoped else None


# ── "Is an Institution seeded in scope?" ─────────────────────────────────


def _is_fixture(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        (isinstance(dec, ast.Name) and dec.id == "fixture")
        or (isinstance(dec, ast.Attribute) and dec.attr == "fixture")
        for dec in node.decorator_list
    )


def _is_test(node: ast.AST) -> bool:
    return isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
        and node.name.startswith("test")


def _dotted_names(node: ast.expr) -> set[str]:
    """Every identifier in a dotted expression chain, e.g.
    ``Institution.objects.create`` → {"Institution", "objects", "create"}."""
    names: set[str] = set()
    while isinstance(node, ast.Attribute):
        names.add(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        names.add(node.id)
    return names


def _mentions_institution(name: str) -> bool:
    return "institution" in name.lower()


def _body_seeds_institution(body: list[ast.stmt]) -> bool:
    """True if the statements create an Institution directly or call a
    helper whose name mentions institution."""
    for node in ast.walk(ast.Module(body=body, type_ignores=[])):
        if isinstance(node, ast.Call):
            names = _dotted_names(node.func)
            if any("institution" in n.lower() for n in names):
                return True
    return False


def _fixture_params(fn: ast.FunctionDef) -> list[str]:
    return [a.arg for a in fn.args.args if a.arg not in ("self", "db")]


# ── Analysis engine ─────────────────────────────────────────────────────────


def _line_has_skip(node: ast.Call, source_lines: list[str]) -> bool:
    line = getattr(node, "lineno", 0)
    return 0 < line <= len(source_lines) and SKIP_MARKER in source_lines[line - 1]


def _fixture_seeds(fixture: ast.FunctionDef,
                   registry: dict[str, ast.FunctionDef],
                   seen: set[str] | None = None) -> bool:
    """Does this fixture (transitively through other fixtures it requests)
    cause an Institution to be created?"""
    if seen is None:
        seen = set()
    if fixture.name in seen:
        return False
    seen.add(fixture.name)
    if _body_seeds_institution(fixture.body):
        return True
    for param in _fixture_params(fixture):
        dep = registry.get(param)
        if dep is not None and _fixture_seeds(dep, registry, seen):
            return True
    return False


def _test_seeds_institution(test: ast.FunctionDef,
                            registry: dict[str, ast.FunctionDef]) -> bool:
    if _body_seeds_institution(test.body):
        return True
    for param in _fixture_params(test):
        if _mentions_institution(param):
            return True
        dep = registry.get(param)
        if dep is not None and _fixture_seeds(dep, registry):
            return True
    return False


def _class_seeds_institution(cls: ast.ClassDef,
                             registry: dict[str, ast.FunctionDef]) -> bool:
    """setup_method / autouse fixtures at class scope that seed."""
    for node in cls.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("setup") and _body_seeds_institution(
                    node.body):
                return True
            if _is_fixture(node) and _fixture_seeds(node, registry):
                return True
    return False


def _module_helpers(tree: ast.Module) -> dict[str, ast.FunctionDef]:
    """Module-level helper functions (non-test, non-fixture)."""
    return {
        node.name: node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and not _is_test(node) and not _is_fixture(node)
    }


def _collect_posts(body: list[ast.stmt],
                   helpers: dict[str, ast.FunctionDef],
                   visited: set[int] | None = None) -> list[ast.Call]:
    """Every ``...post(...)`` call in the statements, following calls into
    helper functions defined in the same module (by simple name match)."""
    if visited is None:
        visited = set()
    found: list[ast.Call] = []
    for node in ast.walk(ast.Module(body=body, type_ignores=[])):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute) and node.func.attr == "post":
                found.append(node)
            elif isinstance(node.func, ast.Name) \
                    and node.func.id in helpers \
                    and id(node.func) not in visited:
                visited.add(id(node.func))
                found.extend(_collect_posts(helpers[node.func.id].body,
                                            helpers, visited))
    return found


def analyze_file(path: Path, scoped: set[str]) -> list[Violation]:
    """All violations in one test module."""
    source = path.read_text(encoding="utf-8")
    source_lines = source.splitlines()
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise SystemExit(f"{path}: syntax error: {exc}")

    constants = _module_constants(tree, path.parent)
    fixtures = {
        node.name: node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and _is_fixture(node)
    }
    helpers = _module_helpers(tree)

    violations: list[Violation] = []

    def check(body_owner: str, owner: str, body: list[ast.stmt],
              seeded: bool) -> None:
        if seeded:
            return
        for call in _collect_posts(body, helpers):
            if len(call.args) < 1:
                continue
            url = _resolve_url(call.args[0], constants)
            if url is None or _line_has_skip(call, source_lines):
                continue
            segment = _collection_segment(url, scoped)
            if segment is None:
                continue
            violations.append(Violation(
                file=path,
                line=call.lineno,
                test=body_owner,
                endpoint=url,
                reason=f"no institution fixture/seed found in scope "
                       f"(segment '{segment}' is institution-scoped)"))

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            class_seeds = _class_seeds_institution(node, fixtures)
            for member in node.body:
                if _is_test(member):
                    seeded = class_seeds or _test_seeds_institution(
                        member, fixtures)
                    check(f"{node.name}.{member.name}", node.name,
                          member.body, seeded)
        elif _is_test(node):
            check(node.name, "", node.body,
                  _test_seeds_institution(node, fixtures))
    return violations


def analyze(paths: list[Path], repo_root: Path = REPO_ROOT) -> list[Violation]:
    """Violations across the given test files (default: tests/aviation)."""
    scoped = scoped_segments(repo_root)
    violations: list[Violation] = []
    for path in paths:
        violations.extend(analyze_file(path, scoped))
    return violations


def _default_paths() -> list[Path]:
    tests_dir = REPO_ROOT / "tests" / "aviation"
    return sorted(tests_dir.glob("test_*.py"))


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    paths = [Path(a) for a in argv] if argv else _default_paths()
    violations = analyze(paths)
    for violation in violations:
        print(violation.format(), file=sys.stderr)
    if violations:
        print(
            f"\ninstitution-seed preflight: {len(violations)} violation(s). "
            "Seed an Institution (e.g. via the `institution` fixture) in the "
            "affected tests, or add `# preflight-skip` on the POST line if "
            "seeding happens elsewhere.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
