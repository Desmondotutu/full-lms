"""P2 question types: calculated formula/numeric, hotspot, jumbled sentence.

Domain logic shared by authoring validation (serializer), delivery
(sanitized rendering in ``question_engine``) and grading
(``auto_grader``), so the three surfaces cannot drift apart.

Content / key / answer shapes (mirroring the existing types, where the
authored content carries the definition and ``ObjectiveAnswerKey``
mirrors the answer shape):

* ``calculated_numeric``
    content ``{stem, unit?}``
    key     ``{value, tolerance, tolerance_type: absolute|percent}``
    answer  ``{value}``
* ``calculated_formula``
    content ``{stem (with [name] placeholders), variables:
    [{name, min, max, decimals}], formula, unit?}``
    key     ``{formula, variables, tolerance, tolerance_type}``
    answer  ``{value}``
    Per-attempt variable values are generated deterministically from
    the attempt seed + question version (the same seed delivery uses
    for option shuffling), so a resumed attempt shows identical values
    and grading recomputes the identical expected answer. The formula
    and ranges never ship to the student — only the substituted stem
    and the generated values.
* ``hotspot``
    content ``{stem, image_url, image_file_key?, image_alt?,
    regions: [{id, x, y, width, height, is_correct, label?}]}``
    (coordinates are percentages of the image, 0–100)
    key     ``{regions: [...]}`` (same list)
    answer  ``{x, y}`` — one clicked point; correct when it falls in
    any region flagged correct (multiple correct regions are
    alternatives, so there is no partial credit to apportion).
* ``jumbled_sentence``
    content ``{stem (sentence with [name] blanks), blanks:
    [{name, options: [{id, text, is_correct}]}]}``
    key     ``{selections: {name: option_id}}``
    answer  ``{selections: {name: option_id}}``
    Partial credit per blank, exactly like ``fill_blank``.
"""
from __future__ import annotations

import ast
import math
import random
import re

NEW_QUESTION_TYPES = frozenset({
    "calculated_formula", "calculated_numeric",
    "hotspot", "jumbled_sentence",
})

TOLERANCE_TYPES = ("absolute", "percent")

#: [name] placeholders in calculated-formula stems and jumbled sentences.
PLACEHOLDER_RE = re.compile(r"\[([A-Za-z][A-Za-z0-9_]*)\]")
_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")

MAX_FORMULA_LENGTH = 500
MAX_FORMULA_NODES = 200


class FormulaError(ValueError):
    """The formula is unsafe, malformed, or cannot be evaluated."""


# ---------------------------------------------------------------------------
# Safe formula evaluation (AST whitelist — never eval())
# ---------------------------------------------------------------------------

_FUNCTIONS = {
    "sqrt": math.sqrt,
    "abs": abs,
    "min": min,
    "max": max,
    "round": round,
    "log": math.log,
    "log10": math.log10,
    "exp": math.exp,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "floor": math.floor,
    "ceil": math.ceil,
}
_CONSTANTS = {"pi": math.pi, "e": math.e}
_BIN_OPS = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv,
            ast.Mod, ast.Pow)
_UNARY_OPS = (ast.UAdd, ast.USub)


def parse_formula(formula: str) -> ast.Expression:
    """Parse and whitelist-check a formula; raise FormulaError if unsafe."""
    if not isinstance(formula, str) or not formula.strip():
        raise FormulaError("A formula is required.")
    if len(formula) > MAX_FORMULA_LENGTH:
        raise FormulaError(
            f"Formula is too long (max {MAX_FORMULA_LENGTH} characters).")
    try:
        tree = ast.parse(formula.strip(), mode="eval")
    except SyntaxError as exc:
        raise FormulaError(f"Formula is not valid: {exc.msg}.") from exc
    nodes = list(ast.walk(tree))
    if len(nodes) > MAX_FORMULA_NODES:
        raise FormulaError("Formula is too complex.")
    for node in nodes:
        if isinstance(node, ast.Expression):
            continue
        if isinstance(node, ast.BinOp) and isinstance(node.op, _BIN_OPS):
            continue
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, _UNARY_OPS):
            continue
        if isinstance(node, ast.Name):
            continue
        if isinstance(node, ast.Constant) and isinstance(
                node.value, (int, float)) and not isinstance(node.value, bool):
            continue
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id in _FUNCTIONS and not node.keywords:
            continue
        if isinstance(node, (ast.Load,) + _BIN_OPS + _UNARY_OPS):
            continue
        raise FormulaError(
            "Formula may only use numbers, variables, + - * / // % **, "
            "parentheses and the functions: "
            + ", ".join(sorted(_FUNCTIONS)) + ".")
    return tree


def formula_names(formula: str) -> set[str]:
    """Variable names a formula references (excluding functions/constants)."""
    tree = parse_formula(formula)
    called = {
        node.func.id for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    return {
        node.id for node in ast.walk(tree)
        if isinstance(node, ast.Name)
    } - called - set(_CONSTANTS)


def evaluate_formula(formula: str, values: dict) -> float:
    """Evaluate ``formula`` with ``values``; raise FormulaError on failure.

    Everything is coerced to float first, so integer power towers
    (``9**9**9``) overflow as floats instead of building huge ints.
    """
    tree = parse_formula(formula)

    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id in values:
                return float(values[node.id])
            if node.id in _CONSTANTS:
                return _CONSTANTS[node.id]
            raise FormulaError(f"Unknown variable '{node.id}' in formula.")
        if isinstance(node, ast.UnaryOp):
            operand = ev(node.operand)
            return operand if isinstance(node.op, ast.UAdd) else -operand
        if isinstance(node, ast.BinOp):
            left, right = ev(node.left), ev(node.right)
            op = node.op
            if isinstance(op, ast.Add):
                return left + right
            if isinstance(op, ast.Sub):
                return left - right
            if isinstance(op, ast.Mult):
                return left * right
            if isinstance(op, ast.Div):
                return left / right
            if isinstance(op, ast.FloorDiv):
                return left // right
            if isinstance(op, ast.Mod):
                return left % right
            if isinstance(op, ast.Pow):
                if abs(right) > 1000:
                    raise FormulaError("Exponent in formula is too large.")
                return left ** right
        if isinstance(node, ast.Call):
            func = _FUNCTIONS[node.func.id]
            return float(func(*[ev(arg) for arg in node.args]))
        raise FormulaError("Unsupported element in formula.")

    try:
        result = ev(tree)
    except FormulaError:
        raise
    except (ArithmeticError, ValueError, TypeError) as exc:
        raise FormulaError(f"Formula could not be evaluated: {exc}.") from exc
    if not math.isfinite(result):
        raise FormulaError("Formula result is not a finite number.")
    return result


# ---------------------------------------------------------------------------
# Variable generation + tolerance
# ---------------------------------------------------------------------------

def generate_variable_values(variables, seed) -> dict[str, float]:
    """Deterministic per-attempt values for calculated-formula variables.

    ``seed`` is the delivery seed (attempt seed + question version id,
    exactly what ``render_question`` derives); grading rebuilds the
    same string, so both sides generate identical values. Each
    variable gets its own RNG stream, so adding a variable does not
    reshuffle the values of the others.
    """
    values: dict[str, float] = {}
    for variable in variables or []:
        if not isinstance(variable, dict):
            continue
        name = variable.get("name")
        if not name:
            continue
        low = to_float(variable.get("min"))
        high = to_float(variable.get("max"))
        if low is None or high is None:
            continue
        if high < low:
            low, high = high, low
        decimals = _to_int(variable.get("decimals"), default=0)
        decimals = max(0, min(decimals, 10))
        rng = random.Random(f"calculated:{seed}:{name}")
        raw = low if low == high else rng.uniform(low, high)
        value = round(raw, decimals)
        # Rounding can push a value a hair outside [min, max] when the
        # bounds carry more decimals than the variable does.
        value = max(low, min(high, value))
        values[str(name)] = value
    return values


def format_variable_value(value: float, decimals: int) -> str:
    decimals = max(0, min(int(decimals or 0), 10))
    return f"{float(value):.{decimals}f}"


def substitute_variables(stem: str, variables, values: dict) -> str:
    """Replace [name] placeholders in a stem with formatted values."""
    decimals_by_name = {
        str(v.get("name")): _to_int(v.get("decimals"), default=0)
        for v in variables or [] if isinstance(v, dict)
    }

    def replace(match):
        name = match.group(1)
        if name not in values:
            return match.group(0)
        return format_variable_value(values[name], decimals_by_name.get(name, 0))

    return PLACEHOLDER_RE.sub(replace, stem or "")


def within_tolerance(given, expected, tolerance, tolerance_type) -> bool:
    """Inclusive tolerance check shared by numeric and formula grading."""
    given_f = to_float(given)
    expected_f = to_float(expected)
    tolerance_f = to_float(tolerance)
    if given_f is None or expected_f is None or tolerance_f is None:
        return False
    if tolerance_f < 0:
        return False
    if tolerance_type == "percent":
        allowed = abs(expected_f) * tolerance_f / 100.0
    else:
        allowed = tolerance_f
    # Small epsilon so a boundary answer typed in decimal (0.1-style
    # float noise) still counts as within an inclusive tolerance.
    return abs(given_f - expected_f) <= allowed + 1e-9


def to_float(value):
    """Parse a finite float from authored/answered JSON, else None."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _to_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# Authoring validation (serializer-facing; returns {field: message})
# ---------------------------------------------------------------------------

def _validate_tolerance(key: dict, errors: dict) -> None:
    tolerance = to_float(key.get("tolerance"))
    if tolerance is None or tolerance < 0:
        errors["correct_answer"] = (
            "Tolerance must be a number of 0 or more.")
    if key.get("tolerance_type", "absolute") not in TOLERANCE_TYPES:
        errors["correct_answer"] = (
            "Tolerance type must be 'absolute' or 'percent'.")


def _validate_calculated_numeric(content, key, errors):
    if not str(content.get("stem") or "").strip():
        errors["content"] = "Question text is required."
    if to_float(key.get("value")) is None:
        errors["correct_answer"] = "A numeric correct answer is required."
    _validate_tolerance(key, errors)


def _validate_calculated_formula(content, key, errors):
    stem = str(content.get("stem") or "")
    if not stem.strip():
        errors["content"] = "Question text is required."
        return
    variables = content.get("variables")
    if not isinstance(variables, list) or not variables:
        errors["content"] = "Define at least one variable."
        return
    names = []
    for variable in variables:
        if not isinstance(variable, dict):
            errors["content"] = "Each variable must be an object."
            return
        name = str(variable.get("name") or "")
        if not _NAME_RE.match(name) or name in _CONSTANTS \
                or name in _FUNCTIONS:
            errors["content"] = (
                f"Variable name '{name}' is not usable; use letters, "
                "digits and underscores, starting with a letter, and "
                "not a function or constant name.")
            return
        if name in names:
            errors["content"] = f"Variable '{name}' is defined twice."
            return
        names.append(name)
        low, high = to_float(variable.get("min")), to_float(variable.get("max"))
        if low is None or high is None or high < low:
            errors["content"] = (
                f"Variable '{name}' needs a numeric minimum no greater "
                "than its maximum.")
            return
        decimals = variable.get("decimals", 0)
        if not isinstance(decimals, int) or isinstance(decimals, bool) \
                or not 0 <= decimals <= 10:
            errors["content"] = (
                f"Variable '{name}' decimals must be a whole number "
                "between 0 and 10.")
            return
    placeholders = PLACEHOLDER_RE.findall(stem)
    unknown = [p for p in placeholders if p not in names]
    if unknown:
        errors["content"] = (
            f"[{unknown[0]}] in the question text is not a defined "
            "variable.")
        return
    missing = [n for n in names if n not in placeholders]
    if missing:
        errors["content"] = (
            f"Variable '{missing[0]}' never appears in the question "
            f"text as [{missing[0]}], so learners would not see its value.")
        return
    formula = content.get("formula") or key.get("formula") or ""
    try:
        used = formula_names(formula)
    except FormulaError as exc:
        errors["content"] = str(exc)
        return
    undefined = used - set(names)
    if undefined:
        errors["content"] = (
            f"Formula uses undefined variable '{sorted(undefined)[0]}'.")
        return
    # Trial-evaluate at the bounds and midpoint: a formula that fails
    # everywhere (e.g. 1/(x-x)) can never produce an expected answer.
    samples = []
    for pick in ("min", "max", None):
        sample = {}
        for variable in variables:
            low, high = float(variable["min"]), float(variable["max"])
            sample[variable["name"]] = (
                low if pick == "min" else high if pick == "max"
                else (low + high) / 2
            )
        samples.append(sample)
    if all(_trial_fails(formula, sample) for sample in samples):
        errors["content"] = (
            "Formula cannot be evaluated for values in the variable "
            "ranges (check for division by zero).")
        return
    if key.get("formula") and key["formula"] != formula:
        errors["correct_answer"] = (
            "Answer-key formula does not match the question formula.")
    _validate_tolerance(key, errors)


def _trial_fails(formula, sample) -> bool:
    try:
        evaluate_formula(formula, sample)
        return False
    except FormulaError:
        return True


def _validate_hotspot(content, key, errors):
    if not str(content.get("stem") or "").strip():
        errors["content"] = "Question text is required."
    if not str(content.get("image_url") or "").strip() \
            and not str(content.get("image_file_key") or "").strip():
        errors["content"] = "A hotspot image is required."
    regions = content.get("regions")
    if not isinstance(regions, list) or not regions:
        errors["content"] = "Define at least one hotspot region."
        return
    correct = 0
    for region in regions:
        if not isinstance(region, dict):
            errors["content"] = "Each region must be an object."
            return
        x = to_float(region.get("x"))
        y = to_float(region.get("y"))
        width = to_float(region.get("width"))
        height = to_float(region.get("height"))
        if None in (x, y, width, height) or width <= 0 or height <= 0 \
                or x < 0 or y < 0 or x + width > 100.001 \
                or y + height > 100.001:
            errors["content"] = (
                "Each region needs x, y, width and height as percentages "
                "that fit inside the image (0–100).")
            return
        if region.get("is_correct"):
            correct += 1
    if correct == 0:
        errors["content"] = "Mark at least one region as correct."


def _validate_jumbled_sentence(content, key, errors):
    stem = str(content.get("stem") or "")
    if not stem.strip():
        errors["content"] = "Sentence text is required."
        return
    blanks = content.get("blanks")
    if not isinstance(blanks, list) or not blanks:
        errors["content"] = "Define at least one blank."
        return
    names = []
    selections = key.get("selections") if isinstance(key, dict) else None
    for blank in blanks:
        if not isinstance(blank, dict):
            errors["content"] = "Each blank must be an object."
            return
        name = str(blank.get("name") or "")
        if not _NAME_RE.match(name):
            errors["content"] = (
                f"Blank name '{name}' is not usable; use letters, digits "
                "and underscores, starting with a letter.")
            return
        if name in names:
            errors["content"] = f"Blank '{name}' is defined twice."
            return
        names.append(name)
        options = blank.get("options")
        if not isinstance(options, list) or len(options) < 2:
            errors["content"] = (
                f"Blank '{name}' needs at least two dropdown options.")
            return
        option_ids = []
        correct_ids = []
        for option in options:
            if not isinstance(option, dict) \
                    or not str(option.get("text") or "").strip() \
                    or option.get("id") is None:
                errors["content"] = (
                    f"Every option for blank '{name}' needs an id and text.")
                return
            option_ids.append(str(option["id"]))
            if option.get("is_correct"):
                correct_ids.append(str(option["id"]))
        if len(set(option_ids)) != len(option_ids):
            errors["content"] = f"Blank '{name}' has duplicate option ids."
            return
        if len(correct_ids) != 1:
            errors["content"] = (
                f"Blank '{name}' needs exactly one correct option.")
            return
        if isinstance(selections, dict) and name in selections \
                and str(selections[name]) != correct_ids[0]:
            errors["correct_answer"] = (
                f"Answer key for blank '{name}' does not match the "
                "option marked correct.")
            return
    placeholders = PLACEHOLDER_RE.findall(stem)
    unknown = [p for p in placeholders if p not in names]
    if unknown:
        errors["content"] = (
            f"[{unknown[0]}] in the sentence is not a defined blank.")
        return
    missing = [n for n in names if n not in placeholders]
    if missing:
        errors["content"] = (
            f"Blank '{missing[0]}' never appears in the sentence as "
            f"[{missing[0]}].")


_VALIDATORS = {
    "calculated_numeric": _validate_calculated_numeric,
    "calculated_formula": _validate_calculated_formula,
    "hotspot": _validate_hotspot,
    "jumbled_sentence": _validate_jumbled_sentence,
}


def validate_new_question_type(question_type, content, correct_answer):
    """Return ``{field: message}`` for a P2 type, empty when valid.

    Only called when authoring content is supplied; metadata-only
    edits and the pre-existing types keep their current behaviour.
    """
    validator = _VALIDATORS.get(question_type)
    if validator is None:
        return {}
    errors: dict[str, str] = {}
    if not isinstance(content, dict) or not content:
        return {"content": "Question content is required for this type."}
    if not isinstance(correct_answer, dict) or not correct_answer:
        return {"correct_answer": (
            "An answer key is required for this question type.")}
    validator(content, correct_answer, errors)
    return errors
