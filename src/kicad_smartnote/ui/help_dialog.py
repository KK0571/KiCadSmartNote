"""Help, Formula Template Picker, Syntax Reference & Version/About Dialog for KiCad SmartNote.

Provides an always-on-top, non-modal bilingual (zh_CN / en_US) reference window with 5 tabs:
  0. Formula Template Picker (common hardware engineering calculation templates)
  1. SmartNote Expressions & KiCad S-Expression Field Reference
  2. Markdown Syntax Examples
  3. LaTeX (KaTeX) Math Examples
  4. Version & About (version info, online GitHub Releases update check, repository links)

Users can insert any template or snippet directly into the active FloatingEditorWindow,
create a new SmartNote card from a template, or copy it to the clipboard.
"""

from __future__ import annotations

import json
import re
import sys
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from kicad_smartnote import (
    GITHUB_LATEST_RELEASE_API,
    GITHUB_RELEASES_URL,
    GITHUB_REPO_URL,
    __version__,
)
from kicad_smartnote.i18n import LANG_ZH_CN, get_language, tr
from kicad_smartnote.ui.docked_menubar import load_brand_logo_pixmap


def parse_version_tuple(version_str: str) -> tuple[int, ...]:
    """Parse a version tag like `'v0.5.1'` or `'0.5.0-rc1'` into a comparable int tuple."""
    cleaned = str(version_str or "").strip().lstrip("vV")
    nums = [int(m) for m in re.findall(r"\d+", cleaned.split("-", 1)[0])]
    return tuple(nums) if nums else (0,)


def is_newer_version(latest: str, current: str = __version__) -> bool:
    """Return True if `latest` represents a strictly higher numeric version than `current`."""
    lt = parse_version_tuple(latest)
    ct = parse_version_tuple(current)
    max_len = max(len(lt), len(ct))
    lt_pad = lt + (0,) * (max_len - len(lt))
    ct_pad = ct + (0,) * (max_len - len(ct))
    return lt_pad > ct_pad


def detect_install_mode_key() -> str:
    """Return the i18n key describing how KiCad SmartNote is currently running."""
    if getattr(sys, "frozen", False):
        return "help.about_mode_frozen"
    pkg_dir = Path(__file__).resolve().parent.parent
    if any(part.lower() in ("site-packages", "dist-packages") for part in pkg_dir.parts):
        return "help.about_mode_pip"
    return "help.about_mode_source"


def fetch_latest_github_release(
    api_url: str = GITHUB_LATEST_RELEASE_API,
    timeout: float = 6.0,
) -> tuple[str, str]:
    """Query GitHub Releases API and return `(tag_name, html_url)`."""
    req = urllib.request.Request(
        api_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"KiCad-SmartNote/{__version__}",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    tag = str(payload.get("tag_name") or "").strip()
    html_url = str(payload.get("html_url") or GITHUB_RELEASES_URL).strip()
    if not tag:
        raise ValueError("Empty tag_name in GitHub release response")
    return tag, html_url


@dataclass(frozen=True)
class FormulaTemplate:
    id: str
    title_zh: str
    title_en: str
    desc_zh: str
    desc_en: str
    name_zh: str
    name_en: str
    body_zh: str
    body_en: str


@dataclass(frozen=True)
class SyntaxSnippet:
    title_zh: str
    title_en: str
    desc_zh: str
    desc_en: str
    code: str


FORMULA_TEMPLATES: tuple[FormulaTemplate, ...] = (
    FormulaTemplate(
        id="rc_filter",
        title_zh="RC 低通 / 高通滤波器",
        title_en="RC Low-Pass / High-Pass Filter",
        desc_zh="计算一阶 RC 截止频率 f_c 与时间常数 τ",
        desc_en="Calculate 1st-order RC cutoff frequency f_c and time constant τ",
        name_zh="RC滤波参数计算",
        name_en="RC Filter Calc",
        body_zh=(
            "### RC 滤波器参数计算\n\n"
            "$$f_c = \\frac{1}{2\\pi R_1 C_1} = \\mathbf{ {{ 1 / (2 * pi * R1 * C1) | unit('kHz', 2) }} }$$\n\n"
            "| 位号 | 参数值 | 封装 | 说明 |\n"
            "| :--- | ---: | :---: | :--- |\n"
            "| `R1` | {{ R1 }} | {{ R1.pkg }} | 滤波电阻 |\n"
            "| `C1` | {{ C1 }} | {{ C1.pkg }} | 滤波电容 |\n"
            "| $\\tau$ | {{ R1 * C1 | unit('us', 2) }} | — | 时间常数 $R_1 C_1$ |\n"
        ),
        body_en=(
            "### RC Filter Calculation\n\n"
            "$$f_c = \\frac{1}{2\\pi R_1 C_1} = \\mathbf{ {{ 1 / (2 * pi * R1 * C1) | unit('kHz', 2) }} }$$\n\n"
            "| Ref | Value | Package | Notes |\n"
            "| :--- | ---: | :---: | :--- |\n"
            "| `R1` | {{ R1 }} | {{ R1.pkg }} | Filter resistor |\n"
            "| `C1` | {{ C1 }} | {{ C1.pkg }} | Filter capacitor |\n"
            "| $\\tau$ | {{ R1 * C1 | unit('us', 2) }} | — | Time constant $R_1 C_1$ |\n"
        ),
    ),
    FormulaTemplate(
        id="dcdc_fb_uvlo",
        title_zh="DC-DC 输出电压与 UVLO",
        title_en="DC-DC Output Voltage & UVLO",
        desc_zh="基于反馈基准 V_FB 与 EN 分压电阻计算输出电压和欠压锁存阈值",
        desc_en="Calculate buck/boost output voltage from V_FB and UVLO threshold",
        name_zh="DCDC参数设计",
        name_en="DCDC Design Note",
        body_zh=(
            "## DC-DC 单元参数设计\n\n"
            "### 输出电压 ($V_{FB} = 0.8\\text{V}$)\n"
            "$$V_{OUT} = 0.8\\text{V} \\times \\frac{R_1 + R_2}{R_2} = \\mathbf{ {{ 0.8V * (R1 + R2) / R2 | unit('V', 2) }} }$$\n\n"
            "### 欠压锁存 UVLO ($V_{EN} = 1.2\\text{V}$)\n"
            "$$V_{UVLO} = 1.2\\text{V} \\times \\frac{R_3 + R_4}{R_4} = \\mathbf{ {{ 1.2V * (R3 + R4) / R4 | unit('V', 2) }} }$$\n"
        ),
        body_en=(
            "## DC-DC Unit Design\n\n"
            "### Output Voltage ($V_{FB} = 0.8\\text{V}$)\n"
            "$$V_{OUT} = 0.8\\text{V} \\times \\frac{R_1 + R_2}{R_2} = \\mathbf{ {{ 0.8V * (R1 + R2) / R2 | unit('V', 2) }} }$$\n\n"
            "### UVLO Threshold ($V_{EN} = 1.2\\text{V}$)\n"
            "$$V_{UVLO} = 1.2\\text{V} \\times \\frac{R_3 + R_4}{R_4} = \\mathbf{ {{ 1.2V * (R3 + R4) / R4 | unit('V', 2) }} }$$\n"
        ),
    ),
    FormulaTemplate(
        id="voltage_divider",
        title_zh="电阻分压与公差分析",
        title_en="Voltage Divider & Tolerance",
        desc_zh="计算分压比、输出电压及 ±1% 电阻公差范围",
        desc_en="Calculate divider ratio, output voltage, and ±1% tolerance band",
        name_zh="电阻分压计算",
        name_en="Voltage Divider Calc",
        body_zh=(
            "### 电阻分压网络 ($V_{IN} = 3.3\\text{V}$)\n\n"
            "$$V_{OUT} = V_{IN} \\cdot \\frac{R_2}{R_1 + R_2} = \\mathbf{ {{ 3.3V * R2 / (R1 + R2) | tol(0.01, 'V', 3) }} }$$\n\n"
            "- **分压比**：{{ R2 / (R1 + R2) | pct(2) }}\n"
            "- **等效输出阻抗**：$R_1 \\parallel R_2 =$ {{ par(R1, R2) | unit('kΩ', 2) }}\n"
            "- **静态电流**：{{ 3.3V / (R1 + R2) | unit('uA', 1) }}\n"
        ),
        body_en=(
            "### Resistor Voltage Divider ($V_{IN} = 3.3\\text{V}$)\n\n"
            "$$V_{OUT} = V_{IN} \\cdot \\frac{R_2}{R_1 + R_2} = \\mathbf{ {{ 3.3V * R2 / (R1 + R2) | tol(0.01, 'V', 3) }} }$$\n\n"
            "- **Divider Ratio**: {{ R2 / (R1 + R2) | pct(2) }}\n"
            "- **Thevenin Impedance**: $R_1 \\parallel R_2 =$ {{ par(R1, R2) | unit('kΩ', 2) }}\n"
            "- **Quiescent Current**: {{ 3.3V / (R1 + R2) | unit('uA', 1) }}\n"
        ),
    ),
    FormulaTemplate(
        id="opamp_gain",
        title_zh="运放同相 / 反相放大器增益",
        title_en="Op-Amp Non-Inverting / Inverting Gain",
        desc_zh="计算电压增益倍数与分贝值 (dB)",
        desc_en="Calculate linear voltage gain and decibel gain (dB)",
        name_zh="运放增益计算",
        name_en="Op-Amp Gain Calc",
        body_zh=(
            "### 运放同相放大器增益\n\n"
            "$$A_v = 1 + \\frac{R_2}{R_1} = \\mathbf{ {{ 1 + R2 / R1 | round(2) }} } \\quad (\\mathbf{ {{ db20(1 + R2 / R1) | unit('dB', 2) }} })$$\n\n"
            "| 参数 | 位号 | 数值 | 封装 |\n"
            "| :--- | :---: | ---: | :---: |\n"
            "| 接地电阻 | `R1` | {{ R1 }} | {{ R1.pkg }} |\n"
            "| 反馈电阻 | `R2` | {{ R2 }} | {{ R2.pkg }} |\n"
        ),
        body_en=(
            "### Non-Inverting Op-Amp Gain\n\n"
            "$$A_v = 1 + \\frac{R_2}{R_1} = \\mathbf{ {{ 1 + R2 / R1 | round(2) }} } \\quad (\\mathbf{ {{ db20(1 + R2 / R1) | unit('dB', 2) }} })$$\n\n"
            "| Role | Ref | Value | Package |\n"
            "| :--- | :---: | ---: | :---: |\n"
            "| Ground Resistor | `R1` | {{ R1 }} | {{ R1.pkg }} |\n"
            "| Feedback Resistor | `R2` | {{ R2 }} | {{ R2.pkg }} |\n"
        ),
    ),
    FormulaTemplate(
        id="shunt_parallel",
        title_zh="电阻并联与采样功耗",
        title_en="Parallel Resistors & Shunt Power",
        desc_zh="计算多电阻并联等效阻值及大电流采样功耗",
        desc_en="Calculate parallel equivalent resistance and shunt power dissipation",
        name_zh="采样电阻功耗计算",
        name_en="Shunt Power Calc",
        body_zh=(
            "### 并联采样电阻功耗 ($I_{MAX} = 2\\text{A}$)\n\n"
            "- **等效阻值**：$R_{eq} = R_1 \\parallel R_2 =$ **{{ par(R1, R2) | unit('mΩ', 2) }}**\n"
            "- **满载压降**：$V_{shunt} =$ **{{ 2A * par(R1, R2) | unit('mV', 1) }}**\n"
            "- **总功耗**：$P = I^2 R_{eq} =$ **{{ (2A ** 2) * par(R1, R2) | unit('mW', 1) }}**\n"
        ),
        body_en=(
            "### Parallel Shunt Power ($I_{MAX} = 2\\text{A}$)\n\n"
            "- **Equivalent R**: $R_{eq} = R_1 \\parallel R_2 =$ **{{ par(R1, R2) | unit('mΩ', 2) }}**\n"
            "- **Full-Scale Drop**: $V_{shunt} =$ **{{ 2A * par(R1, R2) | unit('mV', 1) }}**\n"
            "- **Total Power**: $P = I^2 R_{eq} =$ **{{ (2A ** 2) * par(R1, R2) | unit('mW', 1) }}**\n"
        ),
    ),
    FormulaTemplate(
        id="led_resistor",
        title_zh="LED 限流电阻与功耗",
        title_en="LED Current-Limiting Resistor",
        desc_zh="根据电源电压与 LED 正向压降计算工作电流及电阻功耗",
        desc_en="Calculate LED forward current and resistor power dissipation",
        name_zh="LED限流计算",
        name_en="LED Current Calc",
        body_zh=(
            "### LED 限流电阻校验 ($V_{CC}=3.3\\text{V},\\ V_F=2.0\\text{V}$)\n\n"
            "$$I_{LED} = \\frac{V_{CC} - V_F}{R_1} = \\mathbf{ {{ (3.3V - 2.0V) / R1 | unit('mA', 2) }} }$$\n\n"
            "- **限流电阻**：`R1` = {{ R1 }} ({{ R1.pkg }})\n"
            "- **电阻功耗**：$P_R =$ {{ ((3.3V - 2.0V) ** 2) / R1 | unit('mW', 2) }}\n"
        ),
        body_en=(
            "### LED Current Check ($V_{CC}=3.3\\text{V},\\ V_F=2.0\\text{V}$)\n\n"
            "$$I_{LED} = \\frac{V_{CC} - V_F}{R_1} = \\mathbf{ {{ (3.3V - 2.0V) / R1 | unit('mA', 2) }} }$$\n\n"
            "- **Resistor**: `R1` = {{ R1 }} ({{ R1.pkg }})\n"
            "- **Resistor Power**: $P_R =$ {{ ((3.3V - 2.0V) ** 2) / R1 | unit('mW', 2) }}\n"
        ),
    ),
    FormulaTemplate(
        id="bom_summary",
        title_zh="关键元件 BOM 参数表",
        title_en="Key Component Parameter Table",
        desc_zh="汇总展示原理图中关键元件的阻容值、封装与 MPN 料号",
        desc_en="Summarize values, footprints, and MPN fields of key schematic parts",
        name_zh="关键元件参数表",
        name_en="Key Components Table",
        body_zh=(
            "### 关键元件参数汇总\n\n"
            "| 位号 | 参数值 | 封装 | 料号 (MPN) |\n"
            "| :--- | ---: | :---: | :--- |\n"
            "| `R1` | {{ R1 }} | {{ R1.pkg }} | `{{ R1.mpn }}` |\n"
            "| `R2` | {{ R2 }} | {{ R2.pkg }} | `{{ R2.mpn }}` |\n"
            "| `C1` | {{ C1 }} | {{ C1.pkg }} | `{{ C1.mpn }}` |\n"
        ),
        body_en=(
            "### Key Component Summary\n\n"
            "| Ref | Value | Package | MPN |\n"
            "| :--- | ---: | :---: | :--- |\n"
            "| `R1` | {{ R1 }} | {{ R1.pkg }} | `{{ R1.mpn }}` |\n"
            "| `R2` | {{ R2 }} | {{ R2.pkg }} | `{{ R2.mpn }}` |\n"
            "| `C1` | {{ C1 }} | {{ C1.pkg }} | `{{ C1.mpn }}` |\n"
        ),
    ),
)


EXPR_SNIPPETS: tuple[SyntaxSnippet, ...] = (
    SyntaxSnippet(
        title_zh="元件参数与属性引用（自动解析 KiCad S-Expression 字段）",
        title_en="Component & Property References (from KiCad S-Expression)",
        desc_zh="读取 .kicad_sch 中 (symbol (property \"Value\" / \"Footprint\" / 自定义字段))；支持大小写不敏感",
        desc_en="Reads (property \"Value\" / \"Footprint\" / custom fields) from .kicad_sch S-expressions (case-insensitive)",
        code="{{ R1 }}  |  {{ R1.val }}  |  {{ R1.pkg }}  |  {{ R1.mpn }}  |  {{ R1.Tolerance }}",
    ),
    SyntaxSnippet(
        title_zh="电子工程简写字面量",
        title_en="Electronics Engineering Shorthand Literals",
        desc_zh="支持直接书写带 SI 前缀的阻容感压流频数值，自动带物理量纲运算",
        desc_en="Write SI engineering literals directly with full dimensional arithmetic",
        code="{{ 3.3V / 10k | unit('uA', 1) }}   |   {{ 1 / (2 * pi * 4k7 * 100n) | unit('Hz', 1) }}",
    ),
    SyntaxSnippet(
        title_zh="单位换算与小数位管道 | unit(unit, decimals)",
        title_en="Unit Conversion Filter | unit(unit, decimals)",
        desc_zh="将 Pint 量纲计算结果转换为目标单位（如 kHz / mV / uA / mW / kΩ / dB）",
        desc_en="Convert Pint quantity to target unit (kHz, mV, uA, mW, kΩ, dB, etc.)",
        code="{{ 1 / (2 * pi * R1 * C1) | unit('kHz', 2) }}",
    ),
    SyntaxSnippet(
        title_zh="百分比与公差管道 | pct() / | tol()",
        title_en="Percentage & Tolerance Filters | pct() / | tol()",
        desc_zh="输出分压比百分比或带 ±公差范围的电压/阻值",
        desc_en="Format ratios as percentages or values with ±tolerance annotations",
        code="{{ R2 / (R1 + R2) | pct(2) }}   |   {{ 3.3V * R2 / (R1 + R2) | tol(0.01, 'V', 3) }}",
    ),
    SyntaxSnippet(
        title_zh="内置工程数学函数 par() / db20() / db10() / sqrt() / log10()",
        title_en="Built-in Engineering Functions par() / db20() / db10() / sqrt()",
        desc_zh="支持多电阻并联（含 0R）、电压/功率分贝、开方、对数与工程计数法 | eng(2)",
        desc_en="Parallel resistance (incl. 0R), voltage/power dB, sqrt, log10, and | eng(2)",
        code="{{ par(R1, R2) | unit('kΩ', 2) }}   |   {{ db20(R2 / R1) | unit('dB', 2) }}",
    ),
    SyntaxSnippet(
        title_zh="KiCad S-Expression 原理图数据结构说明",
        title_en="KiCad S-Expression Mapping Note",
        desc_zh="SmartNote 无损读取 .kicad_sch 中的 (symbol ...) 元件属性，并将渲染结果写入 (image ... (data ...))，零外部依赖",
        desc_en="SmartNote reads (symbol (property ...)) from .kicad_sch and stores rendered cards in native (image (data ...)) blocks",
        code="(property \"Reference\" \"R1\") -> {{ R1 }}\n(property \"Value\" \"10k\") -> {{ R1.val }}\n(property \"Footprint\" \"Resistor_SMD:R_0603_1608Metric\") -> {{ R1.pkg }}",
    ),
)

MARKDOWN_SNIPPETS: tuple[SyntaxSnippet, ...] = (
    SyntaxSnippet(
        title_zh="标题与强调",
        title_en="Headings & Emphasis",
        desc_zh="支持多级标题、加粗、斜体与行内代码高亮",
        desc_en="Multi-level headings, bold, italic, and inline code spans",
        code="## 模块标题\n### 子章节\n**加粗结论** / *斜体说明* / `R1`",
    ),
    SyntaxSnippet(
        title_zh="GFM 对齐工程表格",
        title_en="Aligned GFM Engineering Table",
        desc_zh="使用 :--- 左对齐、---: 右对齐、:---: 居中对齐",
        desc_en="Use :--- (left), ---: (right), and :---: (center) column alignments",
        code="| 位号 | 参数值 | 封装 | 备注 |\n| :--- | ---: | :---: | :--- |\n| `R1` | {{ R1 }} | {{ R1.pkg }} | 1% 精度 |",
    ),
    SyntaxSnippet(
        title_zh="提示引用块与列表",
        title_en="Blockquotes & Lists",
        desc_zh="适合标注设计注意事项、选型依据与检查清单",
        desc_en="Great for design cautions, component rationale, and checklists",
        code="> **注意**：反馈电阻靠近芯片 FB 引脚布局，避免引入开关噪声。\n\n- 额定功率余量 ≥ 2x\n- 优先选用 0603 1% 金属膜电阻",
    ),
)

LATEX_SNIPPETS: tuple[SyntaxSnippet, ...] = (
    SyntaxSnippet(
        title_zh="行内公式与块级公式",
        title_en="Inline & Display Math",
        desc_zh="单个 $...$ 嵌入正文，双 $$...$$ 居中独立成行",
        desc_en="Use $...$ for inline math and $$...$$ for centered display equations",
        code="截止频率 $f_c$ 计算如下：\n\n$$f_c = \\frac{1}{2\\pi R C}$$",
    ),
    SyntaxSnippet(
        title_zh="公式与 SmartNote 计算结果混排",
        title_en="Mixing LaTeX Math with Live SmartNote Expressions",
        desc_zh="在 $$...$$ 内直接嵌入 {{ ... }}，实时显示带量纲的计算数值",
        desc_en="Embed {{ ... }} directly inside $$...$$ to display live calculated values",
        code="$$V_{OUT} = 0.8\\text{V} \\times \\frac{R_1 + R_2}{R_2} = \\mathbf{ {{ 0.8V * (R1 + R2) / R2 | unit('V', 2) }} }$$",
    ),
    SyntaxSnippet(
        title_zh="常用电子工程符号（希腊字母、并联、误差）",
        title_en="Common EE Symbols (Greek, Parallel, Tolerance)",
        desc_zh="欧姆、微、角频率、并联符号、约等于、正负误差",
        desc_en="Ohm, micro, angular frequency, parallel, approx, plus-minus",
        code="$\\Omega,\\ \\mu\\text{F},\\ \\pi,\\ \\omega,\\ \\Delta V,\\ R_1 \\parallel R_2 \\approx 6.67\\text{k}\\Omega\\ (\\pm 1\\%)$",
    ),
)


class SmartNoteHelpDialog(QDialog):
    """Non-modal always-on-top Help, Formula Template Picker & Syntax Reference window."""

    insertTextRequested = Signal(str)
    newCardRequested = Signal(str, str)  # (suggested_name, markdown_source)
    _updateCheckFinished = Signal(bool, str, str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._update_check_state: tuple[str, dict[str, str]] | None = None
        self._latest_release_url: str = GITHUB_RELEASES_URL
        self._update_check_in_progress: bool = False

        self.setObjectName("SmartNoteHelpDialog")
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.resize(820, 560)
        self.setMinimumSize(640, 440)
        win_pm = load_brand_logo_pixmap(32)
        if win_pm is not None:
            self.setWindowIcon(QIcon(win_pm))
        self._updateCheckFinished.connect(self._on_update_check_finished)

        self.setStyleSheet(
            """
            QDialog#SmartNoteHelpDialog {
                background: #f8fafc;
                color: #0f172a;
                font-family: "Segoe UI", "Microsoft YaHei UI", sans-serif;
            }
            QTabWidget::pane {
                border: 1px solid #cbd5e1;
                background: #ffffff;
                border-radius: 4px;
            }
            QTabBar::tab {
                background: #e2e8f0;
                color: #334155;
                padding: 6px 14px;
                margin-right: 2px;
                border-top-left-radius: 4px;
                border-top-right-radius: 4px;
                font-weight: 600;
            }
            QTabBar::tab:selected {
                background: #1e3a8a;
                color: #ffffff;
            }
            QListWidget {
                border: 1px solid #cbd5e1;
                border-radius: 4px;
                background: #f8fafc;
                outline: none;
            }
            QListWidget::item {
                padding: 8px 10px;
                border-bottom: 1px solid #e2e8f0;
            }
            QListWidget::item:selected {
                background: #dbeafe;
                color: #1e3a8a;
                font-weight: 600;
            }
            QPlainTextEdit {
                border: 1px solid #cbd5e1;
                border-radius: 4px;
                background: #f8fafc;
                color: #0f172a;
                padding: 6px;
            }
            QFrame.SnSnippetCard {
                background: #f8fafc;
                border: 1px solid #cbd5e1;
                border-radius: 5px;
            }
            QPushButton {
                background: #e2e8f0;
                color: #0f172a;
                border: 1px solid #94a3b8;
                border-radius: 4px;
                padding: 5px 12px;
                font-weight: 600;
            }
            QPushButton:hover {
                background: #cbd5e1;
            }
            QPushButton#SnPrimaryBtn {
                background: #1e3a8a;
                color: #ffffff;
                border-color: #1e3a8a;
            }
            QPushButton#SnPrimaryBtn:hover {
                background: #1d4ed8;
            }
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        self._tabs = QTabWidget(self)
        root.addWidget(self._tabs, 1)

        # Tab 0: Formula Templates
        self._tab_templates = self._build_templates_tab()
        self._tabs.addTab(self._tab_templates, "")

        # Tabs 1..3: Syntax Reference tabs (rebuilt cleanly on retranslate_ui)
        self._expr_container = QWidget(self)
        self._md_container = QWidget(self)
        self._latex_container = QWidget(self)
        self._tabs.addTab(self._expr_container, "")
        self._tabs.addTab(self._md_container, "")
        self._tabs.addTab(self._latex_container, "")

        # Tab 4: Version & About
        self._tab_about = self._build_about_tab()
        self._tabs.addTab(self._tab_about, "")

        # Bottom status + repo link + close bar
        footer = QHBoxLayout()
        self._status_lbl = QLabel("", self)
        self._status_lbl.setStyleSheet("color: #15803d; font-weight: 600;")
        footer.addWidget(self._status_lbl, 1)

        self._footer_repo_lbl = QLabel("", self)
        self._footer_repo_lbl.setOpenExternalLinks(True)
        self._footer_repo_lbl.setTextFormat(Qt.TextFormat.RichText)
        self._footer_repo_lbl.setStyleSheet("color: #475569; font-size: 11.5px; padding-right: 8px;")
        footer.addWidget(self._footer_repo_lbl)

        self._btn_close = QPushButton("", self)
        self._btn_close.clicked.connect(self.close)
        footer.addWidget(self._btn_close)
        root.addLayout(footer)

        self.retranslate_ui()

    def _build_templates_tab(self) -> QWidget:
        page = QWidget(self)
        vbox = QVBoxLayout(page)
        vbox.setContentsMargins(10, 10, 10, 10)
        vbox.setSpacing(8)

        self._tpl_hint = QLabel("", page)
        self._tpl_hint.setWordWrap(True)
        self._tpl_hint.setStyleSheet("color: #475569;")
        vbox.addWidget(self._tpl_hint)

        splitter = QSplitter(Qt.Orientation.Horizontal, page)
        self._tpl_list = QListWidget(splitter)
        self._tpl_list.currentRowChanged.connect(self._on_template_selected)

        right = QWidget(splitter)
        rbox = QVBoxLayout(right)
        rbox.setContentsMargins(6, 0, 0, 0)
        rbox.setSpacing(6)

        self._tpl_desc = QLabel("", right)
        self._tpl_desc.setWordWrap(True)
        self._tpl_desc.setStyleSheet("color: #1e3a8a; font-weight: 600;")
        rbox.addWidget(self._tpl_desc)

        self._tpl_preview = QPlainTextEdit(right)
        self._tpl_preview.setReadOnly(True)
        self._tpl_preview.setFont(QFont("Consolas", 10))
        rbox.addWidget(self._tpl_preview, 1)

        btn_row = QHBoxLayout()
        self._btn_tpl_insert = QPushButton("", right)
        self._btn_tpl_insert.setObjectName("SnPrimaryBtn")
        self._btn_tpl_insert.clicked.connect(self._on_insert_template)
        btn_row.addWidget(self._btn_tpl_insert)

        self._btn_tpl_new = QPushButton("", right)
        self._btn_tpl_new.clicked.connect(self._on_new_card_from_template)
        btn_row.addWidget(self._btn_tpl_new)

        self._btn_tpl_copy = QPushButton("", right)
        self._btn_tpl_copy.clicked.connect(self._on_copy_template)
        btn_row.addWidget(self._btn_tpl_copy)
        btn_row.addStretch(1)
        rbox.addLayout(btn_row)

        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        vbox.addWidget(splitter, 1)
        return page

    def _populate_syntax_tab(
        self, container: QWidget, snippets: tuple[SyntaxSnippet, ...]
    ) -> None:
        # Clear any existing layout cleanly when retranslating
        old_layout = container.layout()
        if old_layout is not None:
            while old_layout.count():
                item = old_layout.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.deleteLater()
            QWidget().setLayout(old_layout)

        is_zh = get_language() == LANG_ZH_CN
        vbox = QVBoxLayout(container)
        vbox.setContentsMargins(10, 10, 10, 10)
        vbox.setSpacing(8)

        hint = QLabel(tr("help.syntax_hint"), container)
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #475569;")
        vbox.addWidget(hint)

        scroll = QScrollArea(container)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        inner = QWidget(scroll)
        ibox = QVBoxLayout(inner)
        ibox.setContentsMargins(0, 0, 6, 0)
        ibox.setSpacing(8)

        mono_font = QFont("Consolas", 9.5)
        for snip in snippets:
            card = QFrame(inner)
            card.setProperty("class", "SnSnippetCard")
            card.setObjectName("SnSnippetCard")
            card.setStyleSheet(
                "QFrame#SnSnippetCard { background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 5px; }"
            )
            cbox = QVBoxLayout(card)
            cbox.setContentsMargins(10, 8, 10, 8)
            cbox.setSpacing(4)

            head = QHBoxLayout()
            title_lbl = QLabel(snip.title_zh if is_zh else snip.title_en, card)
            title_lbl.setStyleSheet("font-weight: 700; color: #0f172a;")
            head.addWidget(title_lbl, 1)

            btn_ins = QPushButton(tr("help.insert_btn"), card)
            btn_ins.setStyleSheet("padding: 2px 8px; font-size: 11px;")
            btn_ins.clicked.connect(lambda checked=False, c=snip.code: self._emit_insert(c))
            head.addWidget(btn_ins)

            btn_cp = QPushButton(tr("help.copy_btn"), card)
            btn_cp.setStyleSheet("padding: 2px 8px; font-size: 11px;")
            btn_cp.clicked.connect(lambda checked=False, c=snip.code: self._copy_text(c))
            head.addWidget(btn_cp)
            cbox.addLayout(head)

            desc_lbl = QLabel(snip.desc_zh if is_zh else snip.desc_en, card)
            desc_lbl.setWordWrap(True)
            desc_lbl.setStyleSheet("color: #475569; font-size: 11.5px;")
            cbox.addWidget(desc_lbl)

            code_box = QPlainTextEdit(snip.code, card)
            code_box.setReadOnly(True)
            code_box.setFont(mono_font)
            line_cnt = max(1, snip.code.count("\n") + 1)
            code_box.setFixedHeight(min(110, 22 * line_cnt + 14))
            cbox.addWidget(code_box)

            ibox.addWidget(card)

        ibox.addStretch(1)
        scroll.setWidget(inner)
        vbox.addWidget(scroll, 1)

    def _build_about_tab(self) -> QWidget:
        page = QWidget(self)
        vbox = QVBoxLayout(page)
        vbox.setContentsMargins(16, 16, 16, 16)
        vbox.setSpacing(12)

        # Brand hero card
        hero = QFrame(page)
        hero.setObjectName("SnAboutHero")
        hero.setStyleSheet(
            "QFrame#SnAboutHero { background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 8px; }"
        )
        hbox = QHBoxLayout(hero)
        hbox.setContentsMargins(16, 14, 16, 14)
        hbox.setSpacing(14)

        self._about_logo_lbl = QLabel(hero)
        self._about_logo_lbl.setFixedSize(56, 56)
        self._about_logo_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        about_pm = load_brand_logo_pixmap(52)
        if about_pm is not None:
            self._about_logo_lbl.setPixmap(about_pm)
        hbox.addWidget(self._about_logo_lbl)

        title_col = QVBoxLayout()
        title_col.setSpacing(4)
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        self._about_title_lbl = QLabel("KiCad SmartNote", hero)
        self._about_title_lbl.setStyleSheet("font-size: 18px; font-weight: 700; color: #0f172a;")
        title_row.addWidget(self._about_title_lbl)

        self._about_ver_badge = QLabel(f"v{__version__}", hero)
        self._about_ver_badge.setStyleSheet(
            "background: #1e3a8a; color: #ffffff; border-radius: 10px; "
            "padding: 2px 9px; font-size: 11.5px; font-weight: 700;"
        )
        title_row.addWidget(self._about_ver_badge)
        title_row.addStretch(1)
        title_col.addLayout(title_row)

        self._about_tagline_lbl = QLabel("", hero)
        self._about_tagline_lbl.setWordWrap(True)
        self._about_tagline_lbl.setStyleSheet("color: #475569; font-size: 12px;")
        title_col.addWidget(self._about_tagline_lbl)
        hbox.addLayout(title_col, 1)
        vbox.addWidget(hero)

        # Runtime & Repository metadata card
        info_card = QFrame(page)
        info_card.setObjectName("SnAboutInfo")
        info_card.setStyleSheet(
            "QFrame#SnAboutInfo { background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 8px; }"
        )
        grid = QGridLayout(info_card)
        grid.setContentsMargins(16, 12, 16, 12)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(8)

        label_style = "color: #475569; font-weight: 600;"
        val_style = "color: #0f172a; font-family: 'Consolas', 'Segoe UI', monospace;"

        self._about_k_ver = QLabel("", info_card)
        self._about_k_ver.setStyleSheet(label_style)
        self._about_v_ver = QLabel(f"v{__version__}", info_card)
        self._about_v_ver.setStyleSheet(val_style)
        self._about_v_ver.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        grid.addWidget(self._about_k_ver, 0, 0)
        grid.addWidget(self._about_v_ver, 0, 1)

        self._about_k_py = QLabel("", info_card)
        self._about_k_py.setStyleSheet(label_style)
        py_ver = f"Python {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
        self._about_v_py = QLabel(py_ver, info_card)
        self._about_v_py.setStyleSheet(val_style)
        self._about_v_py.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        grid.addWidget(self._about_k_py, 1, 0)
        grid.addWidget(self._about_v_py, 1, 1)

        self._about_k_mode = QLabel("", info_card)
        self._about_k_mode.setStyleSheet(label_style)
        self._about_v_mode = QLabel("", info_card)
        self._about_v_mode.setStyleSheet("color: #0f172a;")
        grid.addWidget(self._about_k_mode, 2, 0)
        grid.addWidget(self._about_v_mode, 2, 1)

        self._about_k_repo = QLabel("", info_card)
        self._about_k_repo.setStyleSheet(label_style)
        self._about_v_repo = QLabel(
            f'<a href="{GITHUB_REPO_URL}" style="color: #1d4ed8; text-decoration: none;">{GITHUB_REPO_URL}</a>',
            info_card,
        )
        self._about_v_repo.setOpenExternalLinks(True)
        self._about_v_repo.setTextFormat(Qt.TextFormat.RichText)
        grid.addWidget(self._about_k_repo, 3, 0)
        grid.addWidget(self._about_v_repo, 3, 1)

        self._about_k_lic = QLabel("", info_card)
        self._about_k_lic.setStyleSheet(label_style)
        self._about_v_lic = QLabel("MIT License", info_card)
        self._about_v_lic.setStyleSheet("color: #0f172a;")
        grid.addWidget(self._about_k_lic, 4, 0)
        grid.addWidget(self._about_v_lic, 4, 1)

        grid.setColumnStretch(1, 1)
        vbox.addWidget(info_card)

        # Update check action row + live status
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self._btn_check_update = QPushButton("", page)
        self._btn_check_update.setObjectName("SnPrimaryBtn")
        self._btn_check_update.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_check_update.clicked.connect(self.check_for_updates)
        btn_row.addWidget(self._btn_check_update)

        self._btn_open_github = QPushButton("", page)
        self._btn_open_github.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_open_github.clicked.connect(
            lambda checked=False: QDesktopServices.openUrl(QUrl(GITHUB_REPO_URL))
        )
        btn_row.addWidget(self._btn_open_github)

        self._btn_open_releases = QPushButton("", page)
        self._btn_open_releases.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_open_releases.clicked.connect(
            lambda checked=False: QDesktopServices.openUrl(QUrl(GITHUB_RELEASES_URL))
        )
        btn_row.addWidget(self._btn_open_releases)

        self._btn_download_release = QPushButton("", page)
        self._btn_download_release.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_download_release.setVisible(False)
        self._btn_download_release.clicked.connect(
            lambda checked=False: QDesktopServices.openUrl(QUrl(self._latest_release_url))
        )
        btn_row.addWidget(self._btn_download_release)
        btn_row.addStretch(1)
        vbox.addLayout(btn_row)

        self._update_status_lbl = QLabel("", page)
        self._update_status_lbl.setWordWrap(True)
        self._update_status_lbl.setStyleSheet("color: #475569; font-weight: 600; padding-top: 2px;")
        vbox.addWidget(self._update_status_lbl)

        vbox.addStretch(1)
        return page

    def check_for_updates(self) -> None:
        """Query GitHub Releases asynchronously without blocking the Qt UI thread."""
        if self._update_check_in_progress:
            return
        self._update_check_in_progress = True
        self._btn_check_update.setEnabled(False)
        self._btn_download_release.setVisible(False)
        self._update_check_state = ("help.about_checking", {})
        self._render_update_status()

        def _worker() -> None:
            try:
                tag, html_url = fetch_latest_github_release()
                self._updateCheckFinished.emit(True, tag, html_url)
            except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
                self._updateCheckFinished.emit(False, str(exc), GITHUB_RELEASES_URL)
            except Exception as exc:
                self._updateCheckFinished.emit(False, str(exc), GITHUB_RELEASES_URL)

        threading.Thread(target=_worker, daemon=True, name="SmartNoteUpdateCheck").start()

    def _on_update_check_finished(self, ok: bool, payload: str, release_url: str) -> None:
        self._update_check_in_progress = False
        self._btn_check_update.setEnabled(True)
        if not ok:
            self._btn_download_release.setVisible(False)
            self._update_check_state = ("help.about_check_failed", {"error": payload})
        elif is_newer_version(payload, __version__):
            self._latest_release_url = release_url or GITHUB_RELEASES_URL
            self._btn_download_release.setVisible(True)
            self._update_check_state = (
                "help.about_update_available",
                {"latest": payload, "current": __version__},
            )
        else:
            self._btn_download_release.setVisible(False)
            self._update_check_state = (
                "help.about_up_to_date",
                {"current": __version__},
            )
        self._render_update_status()

    def _render_update_status(self) -> None:
        if self._update_check_state is None:
            self._update_status_lbl.setText("")
            return
        key, kwargs = self._update_check_state
        color = "#475569"
        if key == "help.about_up_to_date":
            color = "#15803d"
        elif key == "help.about_update_available":
            color = "#1d4ed8"
        elif key == "help.about_check_failed":
            color = "#b45309"
        self._update_status_lbl.setStyleSheet(f"color: {color}; font-weight: 600; padding-top: 2px;")
        self._update_status_lbl.setText(tr(key, **kwargs))

    def _current_template(self) -> FormulaTemplate:
        idx = self._tpl_list.currentRow()
        if idx < 0 or idx >= len(FORMULA_TEMPLATES):
            idx = 0
        return FORMULA_TEMPLATES[idx]

    def _on_template_selected(self, row: int) -> None:
        if row < 0 or row >= len(FORMULA_TEMPLATES):
            return
        tpl = FORMULA_TEMPLATES[row]
        is_zh = get_language() == LANG_ZH_CN
        self._tpl_desc.setText(tpl.desc_zh if is_zh else tpl.desc_en)
        self._tpl_preview.setPlainText(tpl.body_zh if is_zh else tpl.body_en)

    def _flash_status(self, text: str) -> None:
        self._status_lbl.setText(text)
        QTimer.singleShot(2200, lambda: self._status_lbl.setText(""))

    def _copy_text(self, text: str) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(text)
        self._flash_status(tr("help.copied_status"))

    def _emit_insert(self, text: str) -> None:
        self.insertTextRequested.emit(text)
        self._flash_status(tr("help.inserted_status"))

    def _on_insert_template(self) -> None:
        tpl = self._current_template()
        body = tpl.body_zh if get_language() == LANG_ZH_CN else tpl.body_en
        self._emit_insert(body)

    def _on_new_card_from_template(self) -> None:
        tpl = self._current_template()
        is_zh = get_language() == LANG_ZH_CN
        name = tpl.name_zh if is_zh else tpl.name_en
        body = tpl.body_zh if is_zh else tpl.body_en
        self.newCardRequested.emit(name, body)

    def _on_copy_template(self) -> None:
        tpl = self._current_template()
        body = tpl.body_zh if get_language() == LANG_ZH_CN else tpl.body_en
        self._copy_text(body)

    def open_tab(self, tab_index: int = 0) -> None:
        self.retranslate_ui()
        if 0 <= tab_index < self._tabs.count():
            self._tabs.setCurrentIndex(tab_index)
        self.show()
        self.raise_()
        self.activateWindow()

    def retranslate_ui(self) -> None:
        self.setWindowTitle(tr("help.window_title"))
        self._tabs.setTabText(0, tr("help.tab_templates"))
        self._tabs.setTabText(1, tr("help.tab_expr"))
        self._tabs.setTabText(2, tr("help.tab_markdown"))
        self._tabs.setTabText(3, tr("help.tab_latex"))
        self._tabs.setTabText(4, tr("help.tab_about"))

        self._tpl_hint.setText(tr("help.templates_hint"))
        self._btn_tpl_insert.setText(tr("help.insert_btn"))
        self._btn_tpl_new.setText(tr("help.new_card_btn"))
        self._btn_tpl_copy.setText(tr("help.copy_btn"))
        self._btn_close.setText(tr("help.close_btn"))

        # About & Version tab
        self._about_tagline_lbl.setText(tr("help.about_tagline"))
        self._about_k_ver.setText(tr("help.about_version_label"))
        self._about_k_py.setText(tr("help.about_python_label"))
        self._about_k_mode.setText(tr("help.about_mode_label"))
        self._about_v_mode.setText(tr(detect_install_mode_key()))
        self._about_k_repo.setText(tr("help.about_repo_label"))
        self._about_k_lic.setText(tr("help.about_license_label"))
        self._btn_check_update.setText(tr("help.about_check_btn"))
        self._btn_open_github.setText(tr("help.about_open_github"))
        self._btn_open_releases.setText(tr("help.about_open_releases"))
        self._btn_download_release.setText(tr("help.about_download_release"))
        self._render_update_status()

        footer_link_text = tr("help.footer_repo_link", version=__version__)
        self._footer_repo_lbl.setText(
            f'<a href="{GITHUB_REPO_URL}" style="color: #1d4ed8; text-decoration: none;">{footer_link_text}</a>'
        )

        is_zh = get_language() == LANG_ZH_CN
        prev_row = max(0, self._tpl_list.currentRow())
        self._tpl_list.blockSignals(True)
        self._tpl_list.clear()
        for tpl in FORMULA_TEMPLATES:
            item = QListWidgetItem(tpl.title_zh if is_zh else tpl.title_en)
            self._tpl_list.addItem(item)
        self._tpl_list.setCurrentRow(min(prev_row, len(FORMULA_TEMPLATES) - 1))
        self._tpl_list.blockSignals(False)
        self._on_template_selected(self._tpl_list.currentRow())

        self._populate_syntax_tab(self._expr_container, EXPR_SNIPPETS)
        self._populate_syntax_tab(self._md_container, MARKDOWN_SNIPPETS)
        self._populate_syntax_tab(self._latex_container, LATEX_SNIPPETS)
