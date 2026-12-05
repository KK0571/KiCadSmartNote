"""Unit tests for engineering unit lexing, dimensional evaluation, and template rendering."""

from __future__ import annotations

import pytest

from kicad_smartnote.engine.evaluator import ComponentInfo, evaluate_expression, render_template
from kicad_smartnote.engine.unit_lexer import (
    infer_unit_from_ref,
    normalize_unit_name,
    parse_engineering_value,
    preprocess_expression,
)


@pytest.fixture
def sample_components() -> dict[str, ComponentInfo]:
    return {
        "R11": ComponentInfo(
            ref="R11",
            value="10k",
            footprint="Resistor_SMD:R_0603_1608Metric",
            pkg="0603",
            fields={"MPN": "RC0603FR-0710KL", "Tolerance": "1%", "TempCo": "100ppm"},
        ),
        "R12": ComponentInfo(
            ref="R12",
            value="20k",
            footprint="Resistor_SMD:R_0603_1608Metric",
            pkg="0603",
            fields={"MPN": "RC0603FR-0720KL"},
        ),
        "R13": ComponentInfo(
            ref="R13",
            value="4R7",
            footprint="Resistor_SMD:R_0805_2012Metric",
            pkg="0805",
        ),
        "R14": ComponentInfo(
            ref="R14",
            value="0R",
            footprint="Resistor_SMD:R_0603_1608Metric",
            pkg="0603",
        ),
        "C8": ComponentInfo(
            ref="C8",
            value="1n",
            footprint="Capacitor_SMD:C_0402_1005Metric",
            pkg="0402",
        ),
        "C9": ComponentInfo(
            ref="C9",
            value="100nF 50V X7R",
            footprint="Capacitor_SMD:C_0603_1608Metric",
            pkg="0603",
        ),
        "C10": ComponentInfo(
            ref="C10",
            value="4.7u",
            footprint="Capacitor_SMD:C_0805_2012Metric",
            pkg="0805",
        ),
        "L1": ComponentInfo(
            ref="L1",
            value="10u",
            footprint="Inductor_SMD:L_0805_2012Metric",
            pkg="0805",
        ),
        "U1": ComponentInfo(
            ref="U1",
            value="LM358",
            footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
            pkg="SOIC-8_3.9x4.9mm_P1.27mm",
            fields={"MPN": "LM358DR"},
        ),
    }


# ---------------------------------------------------------------------------
# unit_lexer tests
# ---------------------------------------------------------------------------


class TestUnitLexer:
    @pytest.mark.parametrize(
        ("text", "ref", "expected_val", "expected_unit"),
        [
            ("10k", "R11", 10_000.0, "ohm"),
            ("4R7", "R1", 4.7, "ohm"),
            ("0R", "R0", 0.0, "ohm"),
            ("47R", "R2", 47.0, "ohm"),
            ("4k7", "R3", 4_700.0, "ohm"),
            ("2M2", "R4", 2_200_000.0, "ohm"),
            ("100mR", "R5", 0.1, "ohm"),
            ("10kΩ", "R6", 10_000.0, "ohm"),
            ("10k 1%", "R7", 10_000.0, "ohm"),
            ("100n", "C1", 1e-7, "farad"),
            ("4.7u", "C2", 4.7e-6, "farad"),
            ("2.2p", "C3", 2.2e-12, "farad"),
            ("100nF 50V X7R", "C4", 1e-7, "farad"),
            ("4.7µF/16V", "C5", 4.7e-6, "farad"),
            ("10uH", "L1", 10e-6, "henry"),
            ("10u", "L2", 10e-6, "henry"),
            ("3V3", None, 3.3, "volt"),
            ("3.3V", None, 3.3, "volt"),
            ("500mV", None, 0.5, "volt"),
            ("1A5", None, 1.5, "ampere"),
            ("16MHz", "Y1", 16e6, "hertz"),
            ("50Hz", None, 50.0, "hertz"),
            ("10ms", None, 0.01, "second"),
            ("0.25W", None, 0.25, "watt"),
        ],
    )
    def test_parse_engineering_value(
        self, text: str, ref: str | None, expected_val: float, expected_unit: str
    ) -> None:
        parsed = parse_engineering_value(text, ref=ref)
        assert parsed is not None
        assert parsed.value == pytest.approx(expected_val, rel=1e-9)
        assert parsed.unit == expected_unit

    def test_non_numeric_values_return_none(self) -> None:
        assert parse_engineering_value("STM32F103C8T6", ref="U1") is None
        assert parse_engineering_value("LM358", ref="U2") is None
        assert parse_engineering_value("DNP", ref="R99") is None
        assert parse_engineering_value("", ref="R1") is None

    def test_infer_unit_from_ref(self) -> None:
        assert infer_unit_from_ref("R11") == "ohm"
        assert infer_unit_from_ref("RV1") == "ohm"
        assert infer_unit_from_ref("C8") == "farad"
        assert infer_unit_from_ref("L1") == "henry"
        assert infer_unit_from_ref("FB2") == "henry"
        assert infer_unit_from_ref("Y1") == "hertz"
        assert infer_unit_from_ref("U1") is None

    def test_normalize_unit_name(self) -> None:
        assert normalize_unit_name("kHz") == "khertz"
        assert normalize_unit_name("kΩ") == "kohm"
        assert normalize_unit_name("µF") == "ufarad"
        assert normalize_unit_name("mV") == "mvolt"
        assert normalize_unit_name("dB") == "dB"

    def test_preprocess_expression_preserves_identifiers_and_strings(self) -> None:
        out = preprocess_expression("3.3V * R11 / (R11 + R12)")
        assert "_qty(3.3, 'volt')" in out
        assert "R11" in out
        assert "R12" in out

        out_rkm = preprocess_expression("3V3 / (4R7 + 10kohm)")
        assert "_qty(3.3, 'volt')" in out_rkm
        assert "_qty(4.7, 'ohm')" in out_rkm
        assert "_qty(10000.0, 'ohm')" in out_rkm

        out_sci = preprocess_expression("db20(1e3 / 1e2) + log10(1e-3)")
        assert "db20(" in out_sci
        assert "log10(" in out_sci
        assert "1e3" in out_sci
        assert "1e-3" in out_sci


# ---------------------------------------------------------------------------
# evaluator tests (PRD specification & edge cases)
# ---------------------------------------------------------------------------


class TestEvaluator:
    def test_component_reference_and_attributes(
        self, sample_components: dict[str, ComponentInfo]
    ) -> None:
        # {{ R11 }} and {{ R11.val }} resolve to 10000 ohm
        r1 = evaluate_expression("R11", sample_components)
        assert r1.error is None
        assert r1.value.to("ohm").magnitude == pytest.approx(10_000.0)
        assert r1.formatted == "10.00 kΩ"
        assert r1.referenced_refs == ["R11"]

        r1_val = evaluate_expression("R11.val | unit('ohm', 0)", sample_components)
        assert r1_val.error is None
        assert r1_val.formatted == "10000 ohm"

        # {{ R11.pkg }} -> 0603
        r1_pkg = evaluate_expression("R11.pkg", sample_components)
        assert r1_pkg.error is None
        assert r1_pkg.formatted == "0603"

        # {{ R11.mpn }} (case-insensitive custom field lookup)
        r1_mpn = evaluate_expression("R11.mpn", sample_components)
        assert r1_mpn.error is None
        assert r1_mpn.formatted == "RC0603FR-0710KL"

        # Custom field exact case
        r1_tol = evaluate_expression("R11.Tolerance", sample_components)
        assert r1_tol.error is None
        assert r1_tol.formatted == "1%"

        # Non-numeric IC component
        u1 = evaluate_expression("U1", sample_components)
        assert u1.error is None
        assert u1.formatted == "LM358"

    def test_prd_filter_examples(self, sample_components: dict[str, ComponentInfo]) -> None:
        # 1. RC cutoff frequency: 1 / (2 * pi * 10k * 1n) = 15.915494... kHz -> 15.92 kHz
        rc = evaluate_expression(
            "1 / (2 * pi * R11 * C8) | unit('kHz', 2)", sample_components
        )
        assert rc.error is None
        assert rc.formatted == "15.92 kHz"
        assert rc.referenced_refs == ["R11", "C8"]

        # 2. Voltage divider ratio: 10k / (10k + 20k) = 33.33%
        pct = evaluate_expression("R11 / (R11 + R12) | pct(2)", sample_components)
        assert pct.error is None
        assert pct.formatted == "33.33%"

        # 3. Voltage divider output with tolerance: 3.3V * 10k / 30k = 1.100 V (±1.0%)
        tol = evaluate_expression(
            "3.3V * R11 / (R11 + R12) | tol(0.01, 'V', 3)", sample_components
        )
        assert tol.error is None
        assert tol.formatted == "1.100 V (±1.0%)"

        # RKM 3V3 syntax gives identical result
        tol_rkm = evaluate_expression(
            "3V3 * R11 / (R11 + R12) | tol(0.01, 'V', 3)", sample_components
        )
        assert tol_rkm.error is None
        assert tol_rkm.formatted == "1.100 V (±1.0%)"

    def test_engineering_functions(self, sample_components: dict[str, ComponentInfo]) -> None:
        # par(R11, R12) = 10k || 20k = 6.6667 kOhm
        p2 = evaluate_expression("par(R11, R12) | unit('kΩ', 2)", sample_components)
        assert p2.error is None
        assert p2.formatted == "6.67 kΩ"

        # 3-way parallel with bare SI prefixes
        p3 = evaluate_expression("par(10k, 10k, 10k) | round(1)", sample_components)
        assert p3.error is None
        assert p3.formatted == "3333.3"

        # Parallel with 0R short-circuits cleanly without ZeroDivisionError
        p0 = evaluate_expression("par(R14, R11) | unit('ohm', 1)", sample_components)
        assert p0.error is None
        assert p0.formatted == "0.0 ohm"

        # db20(R12 / R11) = 20 * log10(2) = 6.02 dB
        gain_db = evaluate_expression("db20(R12 / R11) | unit('dB', 2)", sample_components)
        assert gain_db.error is None
        assert gain_db.formatted == "6.02 dB"

        # LC resonant frequency: 1 / (2*pi*sqrt(10uH * 1nF)) = 1.5915 MHz
        f_lc = evaluate_expression(
            "1 / (2 * pi * sqrt(L1 * C8)) | unit('MHz', 2)", sample_components
        )
        assert f_lc.error is None
        assert f_lc.formatted == "1.59 MHz"

        # Current through R13 (4.7 ohm) at 3.3V -> 702.13 mA
        curr = evaluate_expression("3.3V / R13 | unit('mA', 2)", sample_components)
        assert curr.error is None
        assert curr.formatted == "702.13 mA"

        # log10 and constants
        res_log = evaluate_expression("log10(1000) + e - e", sample_components)
        assert res_log.error is None
        assert res_log.value == pytest.approx(3.0)

    def test_error_handling_and_security(
        self, sample_components: dict[str, ComponentInfo]
    ) -> None:
        # Missing component produces standard PRD error format
        missing = evaluate_expression("R99 / (R99 + R12)", sample_components)
        assert missing.error == "ERR: R99 NOT FOUND"
        assert missing.formatted == "ERR: R99 NOT FOUND"
        assert missing.missing_refs == ["R99"]

        # Dimensionality mismatch (ohm + farad)
        dim_err = evaluate_expression("R11 + C8", sample_components)
        assert dim_err.error is not None
        assert "Dimensionality" in dim_err.error

        # Division by zero
        div0 = evaluate_expression("3.3V / R14", sample_components)
        assert div0.error is not None

        # Code injection / unsafe AST must be rejected
        for unsafe in [
            "__import__('os').system('echo pwned')",
            "R11.__class__.__mro__",
            "(lambda x: x)(1)",
            "[x for x in range(10)]",
            "open('pyproject.toml')",
        ]:
            res = evaluate_expression(unsafe, sample_components)
            assert res.error is not None, f"Unsafe expression was not blocked: {unsafe}"

    def test_render_template_full_card(
        self, sample_components: dict[str, ComponentInfo]
    ) -> None:
        card_source = (
            "### 分压与 RC 滤波设计校验\n"
            "- 分压电阻：`R11` ({{ R11 }}, {{ R11.pkg }}, MPN: {{ R11.mpn }})\n"
            "- 分压比：$$K = {{ R11 / (R11 + R12) | pct(2) }}$$\n"
            "- 输出电压：{{ 3.3V * R11 / (R11 + R12) | tol(0.01, 'V', 3) }}\n"
            "- 截止频率：{{ 1 / (2 * pi * R11 * C8) | unit('kHz', 2) }}\n"
        )
        result = render_template(card_source, sample_components)
        assert result.ok
        assert result.missing_refs == []
        assert result.referenced_refs == ["R11", "R12", "C8"]
        assert "10.00 kΩ" in result.rendered
        assert "0603" in result.rendered
        assert "RC0603FR-0710KL" in result.rendered
        assert "33.33%" in result.rendered
        assert "1.100 V (±1.0%)" in result.rendered
        assert "15.92 kHz" in result.rendered

    def test_render_template_reports_missing_ref(
        self, sample_components: dict[str, ComponentInfo]
    ) -> None:
        source = "Vout = {{ 3.3V * R404 / (R404 + R12) | unit('V', 2) }}"
        result = render_template(source, sample_components)
        assert not result.ok
        assert result.missing_refs == ["R404"]
        assert "ERR: R404 NOT FOUND" in result.rendered
        assert result.errors == ["ERR: R404 NOT FOUND"]

    def test_stray_double_brace_in_prose_does_not_swallow_real_expressions(
        self, sample_components: dict[str, ComponentInfo]
    ) -> None:
        # Regression test for DEFAULT_NEW_CARD_TEMPLATE prose containing literal `{{`
        source = (
            "### 设计参数校验\n\n"
            "> 在此编写说明或公式，输入 `{{` 或 `@` 自动补全当前原理图元件位号。\n\n"
            "| 位号 | 参数值 | 封装 |\n"
            "| :--- | ---: | :---: |\n"
            "| `R11` | {{ R11 }} | {{ R11.pkg }} |\n"
            "同行为例：输入 {{ 触发补全，值 = {{ R11 }}\n"
            "```\n{{ R999_IN_FENCE }}\n```\n"
        )
        result = render_template(source, sample_components)
        assert result.ok, f"Unexpected template errors: {result.errors}"
        assert "输入 `{{` 或 `@`" in result.rendered
        assert "10.00 kΩ" in result.rendered
        assert "0603" in result.rendered
        assert "{{ R999_IN_FENCE }}" in result.rendered
        assert result.referenced_refs == ["R11"]
