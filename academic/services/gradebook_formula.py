"""
Safe formula evaluator for gradebook calculation columns and the
Advanced Formula overall-grade mode (Blackboard parity row #67 / E11-E12).

Grammar: numbers, ``+ - * / ( )``, the aggregate functions
``AVG(...)``, ``MIN(...)``, ``MAX(...)``, ``SUM(...)`` (case-insensitive,
one or more arguments), and column references in the form
``[Component Name]`` or ``{component_id}``. Category and calculation
columns are referenced by name too (``[Homework]``); the caller decides
which names resolve — see ``validate_formula``.

Security: built on Python's ``ast`` module — only whitelisted node types
are evaluated (no bare names other than the aggregate functions, no
attributes, subscripts or arbitrary calls). Anything unknown raises
``ValidationError``, so a malicious formula can never execute code, and
an unknown reference is rejected rather than silently treated as 0.

Examples:
    "[Midterm] * 0.4 + [Final] * 0.6"
    "([Quiz 1] + [Quiz 2]) / 2 * 0.3"
    "AVG([Quiz 1], [Quiz 2], [Quiz 3])"
    "[Homework] / [Exam]"
"""
import ast
import operator
import re

from django.core.exceptions import ValidationError

_ALLOWED_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
_ALLOWED_UNARYOPS = {
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}

#: Aggregate functions available in formulas (upper-case canonical names).
FORMULA_FUNCTIONS = ("AVG", "MIN", "MAX", "SUM")


def _fn_avg(args):
    return sum(args) / len(args)


_FUNCTION_IMPL = {
    "AVG": _fn_avg,
    "MIN": min,
    "MAX": max,
    "SUM": sum,
}

_COLUMN_RE = re.compile(r"\[([^\[\]]+)\]|\{(\d+)\}")


def formula_references(formula: str) -> list[str]:
    """Ordered, de-duplicated ``[Name]`` / ``{id}`` references in a formula.

    Names are returned stripped; ids as their digit string.
    """
    refs: list[str] = []
    for match in _COLUMN_RE.finditer(formula or ""):
        ref = (match.group(1) if match.group(1) is not None
               else match.group(2)).strip()
        if ref not in refs:
            refs.append(ref)
    return refs


def _translate_columns(formula: str) -> tuple[str, dict]:
    """Replace [Name] / {id} references with _c0, _c1… variables."""
    columns: dict[str, str] = {}

    def _sub(match: re.Match) -> str:
        name = match.group(1) if match.group(1) is not None else match.group(2)
        key = name.strip()
        if key not in columns:
            columns[key] = f"_c{len(columns)}"
        return columns[key]

    translated = _COLUMN_RE.sub(_sub, formula)
    return translated, columns


def _parse(formula: str):
    translated, columns = _translate_columns(formula or "")
    if not translated.strip():
        raise ValidationError("Formula is empty.")
    try:
        tree = ast.parse(translated, mode="eval")
    except SyntaxError as exc:
        raise ValidationError(f"Invalid formula syntax: {exc.msg}")
    return tree, columns


def validate_formula(formula: str, known_refs) -> list[str]:
    """Validate syntax, function names and references without evaluating.

    ``known_refs`` is the set of reference strings that resolve in the
    offering (component names, category names, calculation-column names
    and component ids as strings). Unknown references are rejected —
    never silently treated as 0. Returns the reference list.

    Division such as ``[A] / [B]`` is accepted here; a zero denominator
    is a runtime condition for a particular student, not a syntax error.
    """
    tree, columns = _parse(formula)
    known = {str(ref).strip() for ref in known_refs}
    unknown = [ref for ref in columns if ref not in known]
    if unknown:
        raise ValidationError(
            "Unknown column reference(s): " + ", ".join(
                f"[{ref}]" if not ref.isdigit() else "{" + ref + "}"
                for ref in unknown
            )
        )
    column_vars = set(columns.values())
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or \
                    node.func.id.upper() not in _FUNCTION_IMPL:
                raise ValidationError(
                    "Only AVG, MIN, MAX and SUM functions are permitted."
                )
            if node.keywords or not node.args:
                raise ValidationError(
                    f"{node.func.id.upper()} needs at least one argument "
                    "and no keyword arguments."
                )
        elif isinstance(node, ast.Name):
            if node.id in column_vars:
                continue
            # A function name is only valid as the callee of a Call; the
            # walk also visits it standalone, so allow it here and let the
            # Call check above police misuse. A bare ``AVG`` with no call
            # is caught because its parent is not a Call — detect that by
            # checking it is not a column and not followed by '(' is
            # impossible from the AST alone, so verify via parent map.
            if node.id.upper() in _FUNCTION_IMPL:
                continue
            raise ValidationError(f"Unknown identifier '{node.id}'.")
        elif isinstance(node, ast.Constant):
            if not isinstance(node.value, (int, float)) or \
                    isinstance(node.value, bool):
                raise ValidationError("Only numbers are permitted in formulas.")
        elif isinstance(node, (ast.Expression, ast.BinOp, ast.UnaryOp,
                               ast.Load)):
            if isinstance(node, ast.BinOp) and \
                    type(node.op) not in _ALLOWED_BINOPS:
                raise ValidationError("Only + - * / operators are permitted.")
            if isinstance(node, ast.UnaryOp) and \
                    type(node.op) not in _ALLOWED_UNARYOPS:
                raise ValidationError("Only unary + and - are permitted.")
        elif isinstance(node, (ast.Add, ast.Sub, ast.Mult, ast.Div,
                               ast.USub, ast.UAdd)):
            continue
        else:
            raise ValidationError(
                "Formula uses a disallowed construct; only numbers, "
                "+ - * /, parentheses, AVG/MIN/MAX/SUM and [column] "
                "references are permitted."
            )
    # Bare function names (``AVG`` without a call) slip past the walk
    # above; reject any function-name node that is not a callee.
    callees = {
        id(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and \
                node.id.upper() in _FUNCTION_IMPL and \
                id(node) not in callees:
            raise ValidationError(
                f"'{node.id}' is a function and must be called, "
                f"e.g. {node.id.upper()}([Quiz 1], [Quiz 2])."
            )
    return list(columns)


def safe_eval(formula: str, values: dict) -> float:
    """
    Evaluate `formula` with column values from `values`.

    `values` maps the *original* reference ("Midterm" or "12") to a number.
    Raises ValidationError on syntax errors, unknown columns or functions,
    division by zero, or disallowed constructs. A reference with no value
    is an error, never a silent 0 — callers supply explicit zeros for
    legitimately empty grades.
    """
    tree, columns = _parse(formula)
    var_to_ref = {var: ref for ref, var in columns.items()}

    def _value_of(node):
        if isinstance(node, ast.Expression):
            return _value_of(node.body)
        if isinstance(node, ast.Constant) and \
                isinstance(node.value, (int, float)) and \
                not isinstance(node.value, bool):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id in var_to_ref:
                original = var_to_ref[node.id]
                if original not in values:
                    raise ValidationError(
                        f"No score value for column '{original}'."
                    )
                return float(values[original])
            raise ValidationError(f"Unknown identifier '{node.id}'.")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or \
                    node.func.id.upper() not in _FUNCTION_IMPL:
                raise ValidationError(
                    "Only AVG, MIN, MAX and SUM functions are permitted."
                )
            if node.keywords or not node.args:
                raise ValidationError(
                    f"{node.func.id.upper()} needs at least one argument."
                )
            args = [_value_of(arg) for arg in node.args]
            return float(_FUNCTION_IMPL[node.func.id.upper()](args))
        if isinstance(node, ast.BinOp) and type(node.op) in _ALLOWED_BINOPS:
            left = _value_of(node.left)
            right = _value_of(node.right)
            if isinstance(node.op, ast.Div) and right == 0:
                raise ValidationError("Division by zero in formula.")
            return _ALLOWED_BINOPS[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _ALLOWED_UNARYOPS:
            return _ALLOWED_UNARYOPS[type(node.op)](_value_of(node.operand))
        raise ValidationError(
            "Formula uses a disallowed construct; only numbers, + - * /, "
            "parentheses, AVG/MIN/MAX/SUM and [column] references are "
            "permitted."
        )

    return float(_value_of(tree))
