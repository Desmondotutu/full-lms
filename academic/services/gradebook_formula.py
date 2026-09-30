"""
Safe formula evaluator for gradebook calculation columns
(Blackboard parity row #67).

Grammar: numbers, `+ - * / ( )`, comparison-free, function-free, with
column references in the form `[Component Name]` or `{component_id}`.

Security: built on Python's `ast` module — only whitelisted node types
are evaluated (no names, calls, attributes, subscripts beyond the
column-reference translation). Anything unknown raises ValueError, so a
malicious formula can never execute arbitrary code.

Examples:
    "[Midterm] * 0.4 + [Final] * 0.6"
    "([Quiz 1] + [Quiz 2]) / 2 * 0.3"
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

_COLUMN_RE = re.compile(r"\[([^\[\]]+)\]|\{(\d+)\}")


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


def safe_eval(formula: str, values: dict) -> float:
    """
    Evaluate `formula` with column values from `values`.

    `values` maps the *original* reference ("Midterm" or "12") to a number.
    Raises ValidationError on syntax errors, unknown columns, division by
    zero, or disallowed constructs.
    """
    translated, columns = _translate_columns(formula or "")
    if not translated.strip():
        raise ValidationError("Formula is empty.")

    try:
        tree = ast.parse(translated, mode="eval")
    except SyntaxError as exc:
        raise ValidationError(f"Invalid formula syntax: {exc.msg}")

    def _value_of(node):
        if isinstance(node, ast.Expression):
            return _value_of(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id in columns.values():
                # find original key
                for original, var in columns.items():
                    if var == node.id:
                        if original not in values:
                            raise ValidationError(
                                f"No score value for column '{original}'."
                            )
                        return float(values[original])
            raise ValidationError(f"Unknown identifier '{node.id}'.")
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
            "parentheses and [column] references are permitted."
        )

    return float(_value_of(tree))
