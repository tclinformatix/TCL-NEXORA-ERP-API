"""
Safe algebraic-formula evaluator for UoM conversions.
=====================================================

`UoMConversion` (FORMULA mode) stores an algebraic expression that converts a
quantity. It is evaluated here over a **whitelisted Abstract Syntax Tree** — we
NEVER use Python ``eval``/``exec``. Only the constructs below are permitted;
anything else raises ``ValidationError`` so a hostile or malformed formula is
rejected at save time (via :func:`validate_formula`) and again defensively at
evaluation time.

Grammar (everything else is rejected)
-------------------------------------
* numeric literals (int / float — no strings, bytes, complex)
* variable names that exist in the supplied ``variables`` dict:
    - ``x`` / ``qty``                  → the input quantity
    - ``item_weight``, ``item_length``,
      ``item_width``, ``item_height``  → item attributes (when an item is given)
* binary operators ``+ - * / // % **``
* unary ``+`` / ``-``
* parentheses (grouping)
* calls to the whitelisted functions ``min, max, abs, round`` (positional args only)

Hardening
---------
* ``**`` exponent must be a constant with ``|exp| <= MAX_POW_EXPONENT`` (anti-DoS).
* total AST node count is capped (anti-DoS).
* all arithmetic is done in :class:`~decimal.Decimal` for money/qty precision.
* division (or modulo) by zero raises a friendly ``ValidationError``.

Examples
--------
    evaluate_formula("x * 12", {"x": Decimal("2")})            -> Decimal("24")
    evaluate_formula("x / item_weight",
                     {"x": Decimal("50"), "item_weight": Decimal("0.92")})
"""

import ast
from decimal import Decimal, DivisionByZero, InvalidOperation

from django.core.exceptions import ValidationError


# Item attributes a formula may reference (flat names — no attribute access).
ALLOWED_ITEM_VARS = ('item_weight', 'item_length', 'item_width', 'item_height')

# Functions a formula may call.
_ALLOWED_FUNCS = {
    'min': min,
    'max': max,
    'abs': abs,
    'round': round,
}

MAX_POW_EXPONENT = 100
MAX_NODES = 200

_ALLOWED_BINOPS = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow)
_ALLOWED_UNARYOPS = (ast.UAdd, ast.USub)


def build_context(qty, item=None):
    """
    Build the variable context for a formula evaluation.

    Always provides ``x`` / ``qty``. Item attributes are added **only when the
    item carries a non-null value** — a formula that references a missing item
    attribute then fails with a clear "required" message (see :func:`_resolve_name`).
    """
    ctx = {'x': Decimal(str(qty)), 'qty': Decimal(str(qty))}
    if item is not None:
        for var in ALLOWED_ITEM_VARS:
            value = getattr(item, var.replace('item_', ''), None)
            if value is not None:
                ctx[var] = Decimal(str(value))
    return ctx


def validate_formula(formula, sample_item_vars=True):
    """
    Validate a formula at save time: it must parse, contain only whitelisted
    constructs, and evaluate cleanly against a probe context (all vars = 1).
    Raises ``ValidationError`` on any problem. Returns the stripped formula.
    """
    if not formula or not str(formula).strip():
        raise ValidationError("Formula cannot be empty for a FORMULA conversion.")
    formula = str(formula).strip()

    # Probe context: x plus every allowed item var set to 1 so references resolve.
    probe = {'x': Decimal('1'), 'qty': Decimal('1')}
    if sample_item_vars:
        for var in ALLOWED_ITEM_VARS:
            probe[var] = Decimal('1')

    evaluate_formula(formula, probe)  # raises if invalid / unsafe
    return formula


def evaluate_formula(formula, variables):
    """Safely evaluate ``formula`` against ``variables`` and return a Decimal."""
    if not formula or not str(formula).strip():
        raise ValidationError("Empty conversion formula.")

    try:
        tree = ast.parse(str(formula).strip(), mode='eval')
    except SyntaxError as exc:
        raise ValidationError(f"Invalid formula syntax: {exc.msg}.")

    # Anti-DoS: cap the node count before walking.
    if sum(1 for _ in ast.walk(tree)) > MAX_NODES:
        raise ValidationError("Formula is too complex.")

    try:
        result = _eval_node(tree.body, variables)
    except (DivisionByZero, ZeroDivisionError):
        raise ValidationError("Division by zero while evaluating the conversion formula.")
    except InvalidOperation:
        raise ValidationError("Invalid arithmetic in the conversion formula.")

    if not isinstance(result, Decimal):
        try:
            result = Decimal(str(result))
        except (InvalidOperation, ValueError, TypeError):
            raise ValidationError("Conversion formula did not yield a numeric result.")
    return result


# ---------------------------------------------------------------------------
# AST walker — each handler only permits the whitelisted node shapes.
# ---------------------------------------------------------------------------

def _eval_node(node, variables):
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ValidationError("Only numeric literals are allowed in a formula.")
        return Decimal(str(node.value))

    if isinstance(node, ast.Name):
        return _resolve_name(node.id, variables)

    if isinstance(node, ast.BinOp):
        return _eval_binop(node, variables)

    if isinstance(node, ast.UnaryOp):
        if not isinstance(node.op, _ALLOWED_UNARYOPS):
            raise ValidationError("Unsupported unary operator in formula.")
        operand = _eval_node(node.operand, variables)
        return operand if isinstance(node.op, ast.UAdd) else -operand

    if isinstance(node, ast.Call):
        return _eval_call(node, variables)

    # Everything else (Attribute, Subscript, Lambda, comprehensions, BoolOp,
    # Compare, IfExp, strings, etc.) is rejected.
    raise ValidationError(
        f"Construct '{type(node).__name__}' is not allowed in a conversion formula."
    )


def _resolve_name(name, variables):
    if name in variables:
        return variables[name]
    if name in ALLOWED_ITEM_VARS:
        raise ValidationError(
            f"This conversion needs the item's '{name.replace('item_', '')}' value, "
            f"but it is not set on the item."
        )
    raise ValidationError(f"Unknown variable '{name}' in conversion formula.")


def _eval_binop(node, variables):
    if not isinstance(node.op, _ALLOWED_BINOPS):
        raise ValidationError("Unsupported operator in formula.")

    left = _eval_node(node.left, variables)
    right = _eval_node(node.right, variables)

    if isinstance(node.op, ast.Add):
        return left + right
    if isinstance(node.op, ast.Sub):
        return left - right
    if isinstance(node.op, ast.Mult):
        return left * right
    if isinstance(node.op, ast.Div):
        if right == 0:
            raise ValidationError("Division by zero while evaluating the conversion formula.")
        return left / right
    if isinstance(node.op, ast.FloorDiv):
        if right == 0:
            raise ValidationError("Division by zero while evaluating the conversion formula.")
        return left // right
    if isinstance(node.op, ast.Mod):
        if right == 0:
            raise ValidationError("Division by zero while evaluating the conversion formula.")
        return left % right
    # Pow — exponent must be a bounded constant to prevent runaway computation.
    if not isinstance(node.right, ast.Constant) or isinstance(node.right.value, bool) \
            or not isinstance(node.right.value, (int, float)):
        raise ValidationError("Exponent must be a numeric constant.")
    if abs(node.right.value) > MAX_POW_EXPONENT:
        raise ValidationError(f"Exponent magnitude may not exceed {MAX_POW_EXPONENT}.")
    return left ** right


def _eval_call(node, variables):
    if not isinstance(node.func, ast.Name) or node.func.id not in _ALLOWED_FUNCS:
        raise ValidationError("Only min, max, abs and round may be called in a formula.")
    if node.keywords:
        raise ValidationError("Keyword arguments are not allowed in formula function calls.")
    func_name = node.func.id
    if func_name in ('min', 'max') and len(node.args) < 2:
        raise ValidationError(f"{func_name}() requires at least 2 arguments, e.g. {func_name}(x, qty).")
    args = [_eval_node(arg, variables) for arg in node.args]
    try:
        result = _ALLOWED_FUNCS[func_name](*args)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"Invalid call to {func_name}(): {exc}.")
    return result if isinstance(result, Decimal) else Decimal(str(result))
