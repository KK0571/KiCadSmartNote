"""Engineering unit lexer and expression preprocessor for KiCad SmartNote.

Handles:
- Component value parsing (e.g. "10k", "4R7", "100n", "4.7uF", "2.2p", "3V3",
  "10k 1%", "100nF 50V X7R") with reference-designator-based unit inference.
- Preprocessing DSL math expressions so engineering shorthand literals
  (3.3V, 3V3, 4R7, 10kohm, 100nF, 10k, 4k7, 2.2p) become safe AST-parseable
  helper calls `_qty(value, unit)` or scaled numeric literals.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# SI prefix multipliers and canonical Pint prefix strings
SI_PREFIX_FACTORS: dict[str, float] = {
    "f": 1e-15,
    "p": 1e-12,
    "n": 1e-9,
    "u": 1e-6,
    "µ": 1e-6,
    "μ": 1e-6,
    "m": 1e-3,
    "k": 1e3,
    "K": 1e3,
    "M": 1e6,
    "G": 1e9,
    "T": 1e12,
}

SI_PREFIX_CANONICAL: dict[str, str] = {
    "f": "f",
    "p": "p",
    "n": "n",
    "u": "u",
    "µ": "u",
    "μ": "u",
    "m": "m",
    "k": "k",
    "K": "k",
    "M": "M",
    "G": "G",
    "T": "T",
}

# Explicit base units -> canonical Pint unit names
BASE_UNIT_MAP: dict[str, str] = {
    "Ω": "ohm",
    "Ω": "ohm",
    "ohm": "ohm",
    "ohms": "ohm",
    "Ohm": "ohm",
    "Ohms": "ohm",
    "OHM": "ohm",
    "R": "ohm",
    "r": "ohm",
    "F": "farad",
    "H": "henry",
    "V": "volt",
    "v": "volt",
    "A": "ampere",
    "Hz": "hertz",
    "hz": "hertz",
    "HZ": "hertz",
    "s": "second",
    "sec": "second",
    "W": "watt",
}

# RKM (IEC 60062) infix letter -> (multiplier, explicit_base_unit_or_None)
# Example: 4R7 -> (1.0, "ohm"), 3V3 -> (1.0, "volt"), 4k7 -> (1e3, None)
RKM_MAP: dict[str, tuple[float, str | None]] = {
    "R": (1.0, "ohm"),
    "r": (1.0, "ohm"),
    "V": (1.0, "volt"),
    "v": (1.0, "volt"),
    "A": (1.0, "ampere"),
    "H": (1.0, "henry"),
    "F": (1.0, "farad"),
    "W": (1.0, "watt"),
    "f": (1e-15, None),
    "p": (1e-12, None),
    "n": (1e-9, None),
    "u": (1e-6, None),
    "µ": (1e-6, None),
    "μ": (1e-6, None),
    "m": (1e-3, None),
    "k": (1e3, None),
    "K": (1e3, None),
    "M": (1e6, None),
    "G": (1e9, None),
    "T": (1e12, None),
}

# KiCad reference designator prefix -> default base unit (longest prefix checked first)
REF_DEFAULT_UNITS: dict[str, str] = {
    "OSC": "hertz",
    "RV": "ohm",
    "RN": "ohm",
    "RT": "ohm",
    "RP": "ohm",
    "FB": "henry",
    "BT": "volt",
    "R": "ohm",
    "C": "farad",
    "L": "henry",
    "Y": "hertz",
    "X": "hertz",
    "V": "volt",
}

# Sorted prefixes longest-first for deterministic matching
_SORTED_REF_PREFIXES = sorted(REF_DEFAULT_UNITS.keys(), key=len, reverse=True)

# Unit pattern alternatives sorted longest-first
_BASE_UNIT_ALTS = "|".join(
    re.escape(u) for u in sorted(BASE_UNIT_MAP.keys(), key=len, reverse=True)
)
_PREFIX_CLASS = r"[fpnuµμmkKMGT]"
_RKM_LETTERS = "".join(re.escape(k) for k in RKM_MAP.keys())

# Regex for parsing a standalone component value (allows optional whitespace before unit
# and ignores trailing annotations such as "1%", "50V", "X7R", "/16V").
_COMPONENT_RKM_RE = re.compile(
    rf"^(?P<sign>[+-]?)(?P<int>\d+)(?P<letter>[{_RKM_LETTERS}])(?P<frac>\d*)"
    rf"(?P<tail_unit>{_BASE_UNIT_ALTS})?"
    rf"(?=$|[\s/,;(\[])"
)

_COMPONENT_NUM_UNIT_RE = re.compile(
    rf"^(?P<num>[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?)"
    rf"\s*(?:"
    rf"(?P<prefix>{_PREFIX_CLASS})(?P<unit>{_BASE_UNIT_ALTS})"
    rf"|(?P<unit_only>{_BASE_UNIT_ALTS})"
    rf"|(?P<prefix_only>{_PREFIX_CLASS})"
    rf")?"
    rf"(?=$|[\s/,;(\[%])"
)

# Token scanner for DSL expressions:
# 1. Quoted string literals (passed through unchanged)
# 2. Scientific notation numbers with optional explicit unit
# 3. RKM literals (e.g. 4R7, 3V3, 4k7, 2u2, 0R)
# 4. Number + prefix + unit / number + unit / number + bare prefix (e.g. 3.3V, 10kohm, 100nF, 10k)
# 5. Identifiers (passed through unchanged so R11, C8, db20, log10 are never touched)
_EXPR_TOKEN_RE = re.compile(
    rf"""
    (?P<string>'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*")
    | (?P<ident>[A-Za-z_][A-Za-z0-9_]*)
    | (?P<sci>\d+(?:\.\d+)?[eE][+-]?\d+)(?:(?P<sci_prefix>{_PREFIX_CLASS})(?P<sci_unit>{_BASE_UNIT_ALTS})|(?P<sci_unit_only>{_BASE_UNIT_ALTS}))?(?![A-Za-z0-9_])
    | (?P<rkm_int>\d+)(?P<rkm_letter>[{_RKM_LETTERS}])(?P<rkm_frac>\d+)(?P<rkm_tail>{_BASE_UNIT_ALTS})?(?![A-Za-z0-9_])
    | (?P<rkm_zero>\d+)(?P<rkm_zero_unit>[Rr])(?![A-Za-z0-9_])
    | (?P<num>\d+(?:\.\d+)?)(?:
        (?P<prefix>{_PREFIX_CLASS})(?P<unit>{_BASE_UNIT_ALTS})
        | (?P<unit_only>{_BASE_UNIT_ALTS})
        | (?P<prefix_only>{_PREFIX_CLASS})
      )(?![A-Za-z0-9_])
    """,
    re.VERBOSE,
)


@dataclass(frozen=True)
class ParsedValue:
    """Result of parsing an engineering quantity string."""

    value: float
    unit: str | None
    raw: str


def infer_unit_from_ref(ref: str | None) -> str | None:
    """Infer the default SI base unit from a KiCad reference designator (e.g. R11 -> ohm)."""
    if not ref:
        return None
    cleaned = ref.strip()
    match = re.match(r"^([A-Za-z]+)", cleaned)
    if not match:
        return None
    alpha = match.group(1).upper()
    for prefix in _SORTED_REF_PREFIXES:
        if alpha == prefix:
            return REF_DEFAULT_UNITS[prefix]
    # Single-letter fallback for e.g. "R_Sense" or unusual prefixes
    for prefix in _SORTED_REF_PREFIXES:
        if alpha.startswith(prefix):
            return REF_DEFAULT_UNITS[prefix]
    return None


def normalize_unit_name(unit_str: str) -> str:
    """Normalize an engineering unit token (e.g. 'kΩ', 'uF', 'kHz', 'ohm') to a Pint-compatible unit string."""
    s = unit_str.strip()
    if not s:
        return "dimensionless"
    if s in ("dB", "db", "DB"):
        return "dB"
    if s in ("%", "pct", "percent"):
        return "percent"
    # Direct base unit match (e.g. "Ω", "V", "Hz", "ohm")
    if s in BASE_UNIT_MAP:
        return BASE_UNIT_MAP[s]
    # Prefix + base unit (e.g. "kΩ", "µF", "mV", "kHz", "MHz", "Mohm")
    if len(s) >= 2 and s[0] in SI_PREFIX_CANONICAL:
        rest = s[1:]
        if rest in BASE_UNIT_MAP:
            return f"{SI_PREFIX_CANONICAL[s[0]]}{BASE_UNIT_MAP[rest]}"
    # Replace unicode micro / ohm symbols as fallback for compound Pint units (e.g. "V/us")
    s = s.replace("µ", "u").replace("μ", "u").replace("Ω", "ohm").replace("Ω", "ohm")
    return s


def parse_engineering_value(
    text: str,
    ref: str | None = None,
    default_unit: str | None = None,
) -> ParsedValue | None:
    """Parse an engineering value string into base-unit magnitude and SI unit.

    Examples:
        parse_engineering_value("10k", ref="R11")        -> ParsedValue(10000.0, "ohm", "10k")
        parse_engineering_value("4R7", ref="R1")         -> ParsedValue(4.7, "ohm", "4R7")
        parse_engineering_value("100n", ref="C8")        -> ParsedValue(1e-7, "farad", "100n")
        parse_engineering_value("4.7uF 16V", ref="C1")   -> ParsedValue(4.7e-6, "farad", "4.7uF 16V")
        parse_engineering_value("3V3")                   -> ParsedValue(3.3, "volt", "3V3")
        parse_engineering_value("STM32F103", ref="U1")   -> None
    """
    raw = text.strip()
    if not raw:
        return None

    fallback_unit = default_unit if default_unit is not None else infer_unit_from_ref(ref)

    # 1. Try RKM notation first (e.g. 4R7, 0R, 4k7, 3V3, 2u2, 100R, 4k7Ω)
    m_rkm = _COMPONENT_RKM_RE.match(raw)
    if m_rkm:
        sign = -1.0 if m_rkm.group("sign") == "-" else 1.0
        int_part = m_rkm.group("int")
        letter = m_rkm.group("letter")
        frac_part = m_rkm.group("frac")
        tail_unit = m_rkm.group("tail_unit")

        # Require either a fractional digit (4k7, 3V3, 4R7) OR an explicit unit letter (0R, 47R, 5V, 2A)
        # Note: bare "10k" has frac="" and letter="k" (unit is None), which is ALSO valid here!
        scale, letter_unit = RKM_MAP[letter]
        if frac_part:
            numeric = float(f"{int_part}.{frac_part}") * scale * sign
        else:
            numeric = float(int_part) * scale * sign

        if tail_unit:
            unit = BASE_UNIT_MAP[tail_unit]
        elif letter_unit is not None:
            unit = letter_unit
        else:
            unit = fallback_unit
        return ParsedValue(value=numeric, unit=unit, raw=raw)

    # 2. Try standard number + optional prefix/unit (e.g. 10k, 100nF, 4.7uF, 3.3V, 16MHz, 100)
    m_num = _COMPONENT_NUM_UNIT_RE.match(raw)
    if m_num:
        base_num = float(m_num.group("num"))
        prefix = m_num.group("prefix")
        unit_tok = m_num.group("unit")
        unit_only = m_num.group("unit_only")
        prefix_only = m_num.group("prefix_only")

        if prefix and unit_tok:
            val = base_num * SI_PREFIX_FACTORS[prefix]
            unit = BASE_UNIT_MAP[unit_tok]
        elif unit_only:
            val = base_num
            unit = BASE_UNIT_MAP[unit_only]
        elif prefix_only:
            val = base_num * SI_PREFIX_FACTORS[prefix_only]
            unit = fallback_unit
        else:
            val = base_num
            unit = fallback_unit

        return ParsedValue(value=val, unit=unit, raw=raw)

    return None


def _format_qty_call(value: float, unit: str | None) -> str:
    """Format a parsed literal as a Python-AST-safe expression."""
    if unit is None:
        return repr(value)
    return f"_qty({value!r}, {unit!r})"


def preprocess_expression(expr: str) -> str:
    """Preprocess engineering literals in a DSL math expression.

    Converts tokens like:
      - `3.3V`   -> `_qty(3.3, 'volt')`
      - `3V3`    -> `_qty(3.3, 'volt')`
      - `4R7`    -> `_qty(4.7, 'ohm')`
      - `10kohm` -> `_qty(10000.0, 'ohm')`
      - `100nF`  -> `_qty(1e-07, 'farad')`
      - `10k`    -> `10000.0`
      - `4k7`    -> `4700.0`
      - `2.2p`   -> `2.2e-12`
    While leaving identifiers (`R11`, `C8`, `db20`, `par`, `log10`), string
    literals (`'kHz'`), and plain numbers intact.
    """

    def _replace(match: re.Match[str]) -> str:
        # Pass through strings and identifiers untouched
        if match.group("string") is not None or match.group("ident") is not None:
            return match.group(0)

        # Scientific notation with optional unit (e.g. 1e-6F, 1.5e3ohm, 1e6)
        if match.group("sci") is not None:
            base = float(match.group("sci"))
            sci_prefix = match.group("sci_prefix")
            sci_unit = match.group("sci_unit")
            sci_unit_only = match.group("sci_unit_only")
            if sci_prefix and sci_unit:
                return _format_qty_call(
                    base * SI_PREFIX_FACTORS[sci_prefix], BASE_UNIT_MAP[sci_unit]
                )
            if sci_unit_only:
                return _format_qty_call(base, BASE_UNIT_MAP[sci_unit_only])
            return match.group(0)

        # RKM with fractional digits (e.g. 4R7, 3V3, 4k7, 2u2, 4k7Ω)
        if match.group("rkm_int") is not None:
            letter = match.group("rkm_letter")
            scale, letter_unit = RKM_MAP[letter]
            val = float(f"{match.group('rkm_int')}.{match.group('rkm_frac')}") * scale
            tail = match.group("rkm_tail")
            unit = BASE_UNIT_MAP[tail] if tail else letter_unit
            return _format_qty_call(val, unit)

        # Zero/integer R notation (e.g. 0R, 47R, 100R)
        if match.group("rkm_zero") is not None:
            val = float(match.group("rkm_zero"))
            return _format_qty_call(val, "ohm")

        # Standard number + prefix/unit or bare SI prefix
        if match.group("num") is not None:
            base = float(match.group("num"))
            prefix = match.group("prefix")
            unit_tok = match.group("unit")
            unit_only = match.group("unit_only")
            prefix_only = match.group("prefix_only")
            if prefix and unit_tok:
                return _format_qty_call(
                    base * SI_PREFIX_FACTORS[prefix], BASE_UNIT_MAP[unit_tok]
                )
            if unit_only:
                return _format_qty_call(base, BASE_UNIT_MAP[unit_only])
            if prefix_only:
                return _format_qty_call(base * SI_PREFIX_FACTORS[prefix_only], None)

        return match.group(0)

    return _EXPR_TOKEN_RE.sub(_replace, expr)
