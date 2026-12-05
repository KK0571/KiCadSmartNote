"""Safe dimensional expression evaluator and template renderer powered by Pint.

Supports:
- Component attribute resolution: `{{ R11 }}`, `{{ R11.val }}`, `{{ R11.pkg }}`,
  `{{ R11.mpn }}`, `{{ R11.<CustomField> }}`
- Safe AST evaluation (no `eval()`) with SI dimensional arithmetic via `pint`
- Built-in constants & math helpers: `pi`, `e`, `sqrt()`, `log10()`, `ln()`,
  `log()`, `abs()`, `min()`, `max()`, `round()`, `db20()`, `db10()`, `par()`
- Formatting filter pipelines:
  - `| unit('kHz', 2)`
  - `| pct(2)`
  - `| tol(0.01, 'V', 3)`
  - `| round(2)` / `| fixed(2)`
  - `| eng(2)`
"""

from __future__ import annotations

import ast
import math
import operator
import re
from dataclasses import dataclass, field
from typing import Any, Mapping

import pint

from kicad_smartnote.engine.unit_lexer import (
    ParsedValue,
    normalize_unit_name,
    parse_engineering_value,
    preprocess_expression,
)

# Shared Pint unit registry
UREG = pint.UnitRegistry()
Quantity = UREG.Quantity


class EvaluationError(Exception):
    """Base error raised during expression parsing or evaluation."""


class ComponentNotFoundError(EvaluationError):
    """Raised when a referenced component designator does not exist in the schematic."""

    def __init__(self, ref: str) -> None:
        self.ref = ref
        super().__init__(f"ERR: {ref} NOT FOUND")


class FieldNotFoundError(EvaluationError):
    """Raised when a referenced attribute/custom field does not exist on a component."""

    def __init__(self, ref: str, attr: str) -> None:
        self.ref = ref
        self.attr = attr
        super().__init__(f"ERR: {ref}.{attr} NOT FOUND")


@dataclass(frozen=True)
class ComponentInfo:
    """Normalized schematic component metadata used by the evaluator."""

    ref: str
    value: str
    footprint: str = ""
    pkg: str = ""
    fields: dict[str, str] = field(default_factory=dict)
    lib_id: str = ""
    uuid: str = ""
    sheet_path: str = "/"

    def get_field(self, attr: str) -> str | None:
        """Resolve an attribute or custom field (case-insensitive fallback)."""
        lower = attr.lower()
        if lower in ("val", "value"):
            return self.value
        if lower == "pkg":
            return self.pkg or self.footprint
        if lower == "footprint":
            return self.footprint
        if lower in ("ref", "reference"):
            return self.ref
        if lower == "lib_id":
            return self.lib_id

        # Exact match in custom fields first
        if attr in self.fields:
            return self.fields[attr]
        # Case-insensitive match
        for key, val in self.fields.items():
            if key.lower() == lower:
                return val
        return None

    def to_quantity(self) -> Any:
        """Parse the component's Value as a Pint Quantity, or return raw string if non-numeric."""
        parsed: ParsedValue | None = parse_engineering_value(self.value, ref=self.ref)
        if parsed is None:
            return self.value
        if parsed.unit is None:
            return UREG.Quantity(parsed.value, "dimensionless")
        return UREG.Quantity(parsed.value, parsed.unit)


@dataclass
class EvalResult:
    """Result of evaluating a single `{{ ... }}` expression."""

    raw_expression: str
    formatted: str
    value: Any = None
    referenced_refs: list[str] = field(default_factory=list)
    missing_refs: list[str] = field(default_factory=list)
    error: str | None = None


@dataclass
class TemplateResult:
    """Result of rendering an entire Markdown/LaTeX SmartNote card template."""

    source: str
    rendered: str
    referenced_refs: list[str] = field(default_factory=list)
    missing_refs: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0


# ---------------------------------------------------------------------------
# Engineering math helpers
# ---------------------------------------------------------------------------


def _qty(value: float, unit: str) -> Any:
    return UREG.Quantity(value, unit)


def _to_dimensionless_float(x: Any, func_name: str) -> float:
    if isinstance(x, Quantity):
        if not x.dimensionless:
            raise EvaluationError(
                f"{func_name}() requires a dimensionless argument, got {x.units}"
            )
        return float(x.to("dimensionless").magnitude)
    if isinstance(x, (int, float)):
        return float(x)
    raise EvaluationError(f"{func_name}() requires a numeric argument, got {type(x).__name__}")


def _fn_sqrt(x: Any) -> Any:
    if isinstance(x, Quantity):
        return x ** 0.5
    return math.sqrt(float(x))


def _fn_log10(x: Any) -> float:
    val = _to_dimensionless_float(x, "log10")
    if val <= 0:
        raise EvaluationError("log10() domain error: argument must be > 0")
    return math.log10(val)


def _fn_ln(x: Any) -> float:
    val = _to_dimensionless_float(x, "ln")
    if val <= 0:
        raise EvaluationError("ln() domain error: argument must be > 0")
    return math.log(val)


def _fn_log(x: Any, base: Any = None) -> float:
    val = _to_dimensionless_float(x, "log")
    if val <= 0:
        raise EvaluationError("log() domain error: argument must be > 0")
    if base is None:
        return math.log(val)
    b = _to_dimensionless_float(base, "log")
    return math.log(val, b)


def _fn_db20(x: Any) -> float:
    val = abs(_to_dimensionless_float(x, "db20"))
    if val <= 0:
        raise EvaluationError("db20() domain error: argument must be non-zero")
    return 20.0 * math.log10(val)


def _fn_db10(x: Any) -> float:
    val = abs(_to_dimensionless_float(x, "db10"))
    if val <= 0:
        raise EvaluationError("db10() domain error: argument must be non-zero")
    return 10.0 * math.log10(val)


def _fn_par(*args: Any) -> Any:
    """Compute parallel combination: par(R1, R2, ...) = 1 / sum(1 / Ri)."""
    if len(args) < 2:
        raise EvaluationError("par() requires at least 2 arguments")

    # Verify dimensionality consistency if Quantities are present
    first = args[0]
    first_is_qty = isinstance(first, Quantity)
    for item in args[1:]:
        if first_is_qty and isinstance(item, Quantity):
            if first.dimensionality != item.dimensionality:
                raise EvaluationError(
                    f"par() unit mismatch: {first.units} vs {item.units}"
                )
        elif first_is_qty != isinstance(item, Quantity):
            # Allow mixing Quantity(dimensionless) with float, reject mismatched dims
            qty_item = first if first_is_qty else item
            if not qty_item.dimensionless:
                raise EvaluationError(
                    f"par() cannot mix dimensioned quantity ({qty_item.units}) with plain number"
                )

    # Zero impedance in parallel short-circuits to 0 (with preserved unit)
    for item in args:
        mag = item.magnitude if isinstance(item, Quantity) else float(item)
        if mag == 0:
            return UREG.Quantity(0.0, first.units) if first_is_qty else 0.0

    inv_sum = sum(1.0 / item for item in args)
    result = 1.0 / inv_sum
    if isinstance(result, Quantity) and first_is_qty:
        return result.to(first.units)
    return result


def _fn_abs(x: Any) -> Any:
    return abs(x)


def _fn_round(x: Any, ndigits: int = 0) -> Any:
    n = int(ndigits)
    if isinstance(x, Quantity):
        return UREG.Quantity(round(float(x.magnitude), n), x.units)
    return round(float(x), n)


def _fn_min(*args: Any) -> Any:
    if not args:
        raise EvaluationError("min() requires at least 1 argument")
    return min(args)


def _fn_max(*args: Any) -> Any:
    if not args:
        raise EvaluationError("max() requires at least 1 argument")
    return max(args)


_BUILTIN_CONSTANTS: dict[str, float] = {
    "pi": math.pi,
    "e": math.e,
}

_BUILTIN_FUNCTIONS: dict[str, Any] = {
    "_qty": _qty,
    "sqrt": _fn_sqrt,
    "log10": _fn_log10,
    "ln": _fn_ln,
    "log": _fn_log,
    "db20": _fn_db20,
    "db10": _fn_db10,
    "par": _fn_par,
    "abs": _fn_abs,
    "round": _fn_round,
    "min": _fn_min,
    "max": _fn_max,
    "sin": lambda x: math.sin(_to_dimensionless_float(x, "sin")),
    "cos": lambda x: math.cos(_to_dimensionless_float(x, "cos")),
    "tan": lambda x: math.tan(_to_dimensionless_float(x, "tan")),
}

_BINARY_OPS: dict[type[ast.operator], Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
}

_UNARY_OPS: dict[type[ast.unaryop], Any] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


# ---------------------------------------------------------------------------
# Filter pipeline parsing & formatting
# ---------------------------------------------------------------------------


def _split_pipeline(raw: str) -> list[str]:
    """Split an expression into [expr, filter1, filter2, ...] on top-level `|`."""
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    quote: str | None = None
    escape = False

    for ch in raw:
        if escape:
            buf.append(ch)
            escape = False
            continue
        if ch == "\\" and quote is not None:
            buf.append(ch)
            escape = True
            continue
        if quote is not None:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            continue
        if ch in "([{":
            depth += 1
            buf.append(ch)
            continue
        if ch in ")]}":
            depth = max(0, depth - 1)
            buf.append(ch)
            continue
        if ch == "|" and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
            continue
        buf.append(ch)

    parts.append("".join(buf).strip())
    return [p for p in parts if p]


def _parse_filter_call(filter_str: str) -> tuple[str, list[Any]]:
    """Parse a filter specification such as `unit('kHz', 2)` or `pct(2)` safely via AST."""
    try:
        tree = ast.parse(filter_str, mode="eval")
    except SyntaxError as exc:
        raise EvaluationError(f"Invalid filter syntax: {filter_str!r}") from exc

    body = tree.body
    if isinstance(body, ast.Name):
        return body.id, []
    if isinstance(body, ast.Call) and isinstance(body.func, ast.Name):
        if body.keywords:
            raise EvaluationError(f"Keyword arguments are not supported in filter {body.func.id}")
        args: list[Any] = []
        for arg in body.args:
            if isinstance(arg, ast.Constant):
                args.append(arg.value)
            elif (
                isinstance(arg, ast.UnaryOp)
                and isinstance(arg.op, (ast.UAdd, ast.USub))
                and isinstance(arg.operand, ast.Constant)
                and isinstance(arg.operand.value, (int, float))
            ):
                val = arg.operand.value
                args.append(-val if isinstance(arg.op, ast.USub) else val)
            else:
                raise EvaluationError(f"Filter arguments must be literal constants in {filter_str!r}")
        return body.func.id, args

    raise EvaluationError(f"Unsupported filter expression: {filter_str!r}")


_ENG_PREFIXES = [
    (1e12, "T"),
    (1e9, "G"),
    (1e6, "M"),
    (1e3, "k"),
    (1.0, ""),
    (1e-3, "m"),
    (1e-6, "µ"),
    (1e-9, "n"),
    (1e-12, "p"),
    (1e-15, "f"),
]

_BASE_UNIT_SYMBOLS: dict[str, str] = {
    "ohm": "Ω",
    "farad": "F",
    "henry": "H",
    "volt": "V",
    "ampere": "A",
    "hertz": "Hz",
    "second": "s",
    "watt": "W",
}


def _convert_to_target_unit(val: Any, target_unit: str) -> tuple[float, str]:
    """Convert a Quantity or scalar into `target_unit` and return (magnitude, display_unit)."""
    display_unit = target_unit.strip()
    norm = normalize_unit_name(display_unit)

    if norm == "dB":
        mag = _to_dimensionless_float(val, "unit('dB')")
        return mag, display_unit

    if isinstance(val, Quantity):
        try:
            converted = val.to(norm)
        except pint.DimensionalityError as exc:
            raise EvaluationError(f"Cannot convert {val.units} to {display_unit}") from exc
        except pint.UndefinedUnitError as exc:
            raise EvaluationError(f"Unknown unit: {display_unit!r}") from exc
        return float(converted.magnitude), display_unit

    if isinstance(val, (int, float)):
        # Allow tagging dimensionless scalar only if target is dimensionless or dB
        if norm in ("dimensionless", "dB"):
            return float(val), display_unit
        raise EvaluationError(f"Cannot convert dimensionless number {val} to {display_unit}")

    raise EvaluationError(f"Cannot apply unit() filter to {type(val).__name__}")


def _format_eng_quantity(val: Any, decimals: int = 2) -> str:
    """Format a Quantity or float using automatic engineering SI prefixes."""
    if isinstance(val, Quantity):
        if val.dimensionless:
            mag = float(val.to("dimensionless").magnitude)
            base_sym = ""
        else:
            # Try recognizing common electrical SI dimensions directly
            compact = val.to_reduced_units()
            # Map common electrical dimensions to their canonical base unit
            dim_to_unit = [
                (UREG.ohm, "Ω"),
                (UREG.farad, "F"),
                (UREG.henry, "H"),
                (UREG.volt, "V"),
                (UREG.ampere, "A"),
                (UREG.hertz, "Hz"),
                (UREG.watt, "W"),
                (UREG.second, "s"),
            ]
            matched_sym: str | None = None
            mag = float(compact.magnitude)
            for ref_u, sym in dim_to_unit:
                if compact.dimensionality == ref_u.dimensionality:
                    mag = float(compact.to(ref_u).magnitude)
                    matched_sym = sym
                    break
            if matched_sym is None:
                return f"{float(compact.magnitude):.{decimals}f} {compact.units:~}"
            base_sym = matched_sym
    elif isinstance(val, (int, float)):
        mag = float(val)
        base_sym = ""
    else:
        return str(val)

    abs_mag = abs(mag)
    if abs_mag == 0:
        return f"{0.0:.{decimals}f} {base_sym}".strip()

    for scale, prefix in _ENG_PREFIXES:
        if abs_mag >= scale:
            scaled = mag / scale
            unit_part = f"{prefix}{base_sym}"
            return f"{scaled:.{decimals}f} {unit_part}".strip() if unit_part else f"{scaled:.{decimals}f}"

    scaled = mag / 1e-15
    unit_part = f"f{base_sym}"
    return f"{scaled:.{decimals}f} {unit_part}".strip()


def _apply_filter(val: Any, filter_name: str, args: list[Any]) -> Any:
    """Apply a single formatting filter to an evaluated value."""
    name = filter_name.lower()

    if name == "unit":
        if len(args) < 1 or len(args) > 2:
            raise EvaluationError("unit() filter takes 1 or 2 arguments: unit(target_unit[, decimals])")
        target_unit = str(args[0])
        decimals = int(args[1]) if len(args) == 2 else 2
        if target_unit.lower() == "auto":
            return _format_eng_quantity(val, decimals=decimals)
        mag, display_unit = _convert_to_target_unit(val, target_unit)
        return f"{mag:.{decimals}f} {display_unit}"

    if name == "pct":
        if len(args) > 1:
            raise EvaluationError("pct() filter takes at most 1 argument: pct([decimals])")
        decimals = int(args[0]) if args else 2
        ratio = _to_dimensionless_float(val, "pct")
        return f"{ratio * 100.0:.{decimals}f}%"

    if name == "tol":
        if len(args) < 1 or len(args) > 3:
            raise EvaluationError("tol() filter takes 1 to 3 arguments: tol(tolerance[, unit[, decimals]])")
        tol_frac = float(args[0])
        target_unit = str(args[1]) if len(args) >= 2 and args[1] is not None else None
        decimals = int(args[2]) if len(args) == 3 else 2

        tol_pct = tol_frac * 100.0
        # Format tolerance cleanly: e.g. 0.01 -> "1.0%", 0.005 -> "0.5%", 0.0025 -> "0.25%"
        tol_str = f"{tol_pct:.1f}" if abs(tol_pct * 10 - round(tol_pct * 10)) < 1e-9 else f"{tol_pct:g}"

        if target_unit is not None:
            mag, display_unit = _convert_to_target_unit(val, target_unit)
            return f"{mag:.{decimals}f} {display_unit} (±{tol_str}%)"

        if isinstance(val, Quantity):
            if val.dimensionless:
                mag = float(val.to("dimensionless").magnitude)
                return f"{mag:.{decimals}f} (±{tol_str}%)"
            return f"{float(val.magnitude):.{decimals}f} {val.units:~} (±{tol_str}%)"

        if isinstance(val, (int, float)):
            return f"{float(val):.{decimals}f} (±{tol_str}%)"

        raise EvaluationError(f"Cannot apply tol() filter to {type(val).__name__}")

    if name in ("round", "fixed"):
        if len(args) > 1:
            raise EvaluationError(f"{name}() filter takes at most 1 argument")
        decimals = int(args[0]) if args else 2
        if isinstance(val, Quantity):
            if val.dimensionless:
                mag = float(val.to("dimensionless").magnitude)
                return f"{mag:.{decimals}f}"
            return f"{float(val.magnitude):.{decimals}f} {val.units:~}"
        if isinstance(val, (int, float)):
            return f"{float(val):.{decimals}f}"
        return str(val)

    if name in ("eng", "si"):
        if len(args) > 1:
            raise EvaluationError(f"{name}() filter takes at most 1 argument")
        decimals = int(args[0]) if args else 2
        return _format_eng_quantity(val, decimals=decimals)

    raise EvaluationError(f"Unknown filter: {filter_name!r}")


def _default_format(val: Any) -> str:
    """Default human-readable formatting when no explicit filter is specified."""
    if isinstance(val, str):
        return val
    if isinstance(val, Quantity):
        if val.dimensionless:
            mag = float(val.to("dimensionless").magnitude)
            return f"{mag:g}"
        return _format_eng_quantity(val, decimals=2)
    if isinstance(val, float):
        return f"{val:g}"
    return str(val)


# ---------------------------------------------------------------------------
# Safe AST Evaluator
# ---------------------------------------------------------------------------


class _SafeASTEvaluator:
    """Evaluates a preprocessed expression AST with strict node whitelisting."""

    def __init__(self, components: Mapping[str, ComponentInfo]) -> None:
        self.components = components
        self.referenced_refs: list[str] = []
        self.missing_refs: list[str] = []

    def _record_ref(self, ref: str) -> None:
        if ref not in self.referenced_refs:
            self.referenced_refs.append(ref)

    def _record_missing(self, ref: str) -> None:
        self._record_ref(ref)
        if ref not in self.missing_refs:
            self.missing_refs.append(ref)

    def _resolve_component(self, ref: str) -> ComponentInfo:
        self._record_ref(ref)
        comp = self.components.get(ref)
        if comp is None:
            self._record_missing(ref)
            raise ComponentNotFoundError(ref)
        return comp

    def visit(self, node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return self.visit(node.body)

        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float, str)):
                return node.value
            raise EvaluationError(f"Unsupported constant type: {type(node.value).__name__}")

        if isinstance(node, ast.Name):
            name = node.id
            if name in _BUILTIN_CONSTANTS:
                return _BUILTIN_CONSTANTS[name]
            comp = self._resolve_component(name)
            return comp.to_quantity()

        if isinstance(node, ast.Attribute):
            if not isinstance(node.value, ast.Name):
                raise EvaluationError("Chained attribute access is not supported")
            if node.attr.startswith("_"):
                raise EvaluationError(f"Access to private attribute {node.attr!r} is forbidden")
            ref = node.value.id
            comp = self._resolve_component(ref)
            attr = node.attr
            if attr.lower() in ("val", "value"):
                return comp.to_quantity()
            field_val = comp.get_field(attr)
            if field_val is None:
                raise FieldNotFoundError(ref, attr)
            return field_val

        if isinstance(node, ast.UnaryOp):
            op_fn = _UNARY_OPS.get(type(node.op))
            if op_fn is None:
                raise EvaluationError(f"Unsupported unary operator: {type(node.op).__name__}")
            return op_fn(self.visit(node.operand))

        if isinstance(node, ast.BinOp):
            op_fn = _BINARY_OPS.get(type(node.op))
            if op_fn is None:
                raise EvaluationError(f"Unsupported binary operator: {type(node.op).__name__}")
            left = self.visit(node.left)
            right = self.visit(node.right)
            try:
                return op_fn(left, right)
            except ZeroDivisionError as exc:
                raise EvaluationError("Division by zero") from exc
            except OverflowError as exc:
                raise EvaluationError("Numeric overflow") from exc
            except pint.DimensionalityError as exc:
                raise EvaluationError(f"Dimensionality error: {exc}") from exc

        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name):
                raise EvaluationError("Only direct calls to whitelisted functions are allowed")
            fn_name = node.func.id
            fn = _BUILTIN_FUNCTIONS.get(fn_name)
            if fn is None:
                raise EvaluationError(f"Unknown or disallowed function: {fn_name!r}")
            if node.keywords:
                raise EvaluationError(f"Keyword arguments are not supported in {fn_name}()")
            args = [self.visit(arg) for arg in node.args]
            try:
                return fn(*args)
            except EvaluationError:
                raise
            except (ValueError, TypeError, ZeroDivisionError, OverflowError, pint.DimensionalityError) as exc:
                raise EvaluationError(f"Error in {fn_name}(): {exc}") from exc

        raise EvaluationError(f"Disallowed expression syntax: {type(node).__name__}")


def evaluate_expression(
    expr_str: str,
    components: Mapping[str, ComponentInfo],
) -> EvalResult:
    """Evaluate a single DSL expression (the contents inside `{{ ... }}`)."""
    raw = expr_str.strip()
    if not raw:
        return EvalResult(raw_expression=raw, formatted="", error="Empty expression")

    pipeline = _split_pipeline(raw)
    base_expr = pipeline[0]
    filters = pipeline[1:]

    preprocessed = preprocess_expression(base_expr)
    evaluator = _SafeASTEvaluator(components)

    try:
        tree = ast.parse(preprocessed, mode="eval")
    except SyntaxError as exc:
        return EvalResult(
            raw_expression=raw,
            formatted=f"ERR: SYNTAX ({exc.msg})",
            error=f"Syntax error in {base_expr!r}: {exc.msg}",
        )

    try:
        value = evaluator.visit(tree)
        current: Any = value
        for f_str in filters:
            fname, fargs = _parse_filter_call(f_str)
            current = _apply_filter(current, fname, fargs)
        formatted = current if isinstance(current, str) else _default_format(current)
        return EvalResult(
            raw_expression=raw,
            formatted=formatted,
            value=value,
            referenced_refs=evaluator.referenced_refs,
            missing_refs=evaluator.missing_refs,
        )
    except ComponentNotFoundError as exc:
        return EvalResult(
            raw_expression=raw,
            formatted=str(exc),
            referenced_refs=evaluator.referenced_refs,
            missing_refs=evaluator.missing_refs,
            error=str(exc),
        )
    except EvaluationError as exc:
        return EvalResult(
            raw_expression=raw,
            formatted=str(exc),
            referenced_refs=evaluator.referenced_refs,
            missing_refs=evaluator.missing_refs,
            error=str(exc),
        )
    except OverflowError as exc:
        return EvalResult(
            raw_expression=raw,
            formatted="ERR: OVERFLOW",
            referenced_refs=evaluator.referenced_refs,
            missing_refs=evaluator.missing_refs,
            error=f"Numeric overflow: {exc}",
        )


# Match single-line `{{ expr }}` without crossing newlines or nested braces,
# so stray prose tokens like `` `{{` `` never swallow into later expressions.
_TEMPLATE_EXPR_RE = re.compile(r"\{\{([^\r\n{}]+?)\}\}")
_FENCED_CODE_RE = re.compile(r"```[\s\S]*?```")


def render_template(
    source: str,
    components: Mapping[str, ComponentInfo],
) -> TemplateResult:
    """Evaluate all `{{ ... }}` expressions inside a Markdown/LaTeX card source."""
    all_refs: list[str] = []
    all_missing: list[str] = []
    all_errors: list[str] = []

    # Protect fenced code blocks from template evaluation
    fenced_blocks: list[str] = []

    def _stash_fence(match: re.Match[str]) -> str:
        idx = len(fenced_blocks)
        fenced_blocks.append(match.group(0))
        return f"@@SN_FENCE_{idx}@@"

    protected = _FENCED_CODE_RE.sub(_stash_fence, source)

    def _sub(match: re.Match[str]) -> str:
        res = evaluate_expression(match.group(1), components)
        for ref in res.referenced_refs:
            if ref not in all_refs:
                all_refs.append(ref)
        for ref in res.missing_refs:
            if ref not in all_missing:
                all_missing.append(ref)
        if res.error:
            all_errors.append(res.error)
        return res.formatted

    rendered = _TEMPLATE_EXPR_RE.sub(_sub, protected)
    for idx, block in enumerate(fenced_blocks):
        rendered = rendered.replace(f"@@SN_FENCE_{idx}@@", block)

    return TemplateResult(
        source=source,
        rendered=rendered,
        referenced_refs=all_refs,
        missing_refs=all_missing,
        errors=all_errors,
    )
