<p align="center">
  <img src="https://raw.githubusercontent.com/KK0571/KiCadSmartNote/main/src/kicad_smartnote/ui/assets/icon.png" width="96" height="96" alt="KiCad SmartNote Logo" />
</p>

<h1 align="center">KiCad SmartNote</h1>

<p align="center">
  <strong>English</strong> | <a href="README-CN.md">简体中文</a> | <a href="CHANGELOG.md">Changelog</a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/License-MIT-green" alt="License: MIT" />
  <img src="https://img.shields.io/badge/KiCad-9%20%2F%2010-1e3a8a" alt="KiCad 9/10" />
  <img src="https://img.shields.io/badge/Co--created%20by-Human%20HW%20Engineer%20%2B%20Gemini%204%20Neon-6366f1" alt="Co-created by Human HW Engineer + Gemini 4 Neon" />
</p>

A parametric engineering calculation and rich-text annotation plugin system for **KiCad 9 / 10**.  
Write **Markdown, GFM engineering tables, LaTeX math (offline KaTeX), and live dimensional component calculations** directly inside your schematics. Both the rendered **4x (384 DPI) PNG** and its editable source metadata are stored losslessly inside the PNG `tEXt` chunk—**zero mandatory sidecar files, 100% offline, and natively compatible with KiCad save/undo, Git version control, and ERC**.

---

## Table of Contents

- [Screenshots](#screenshots)
- [Key Features](#key-features)
- [Quick Start](#quick-start)
  - [Option 1: Standalone PCM Installer (Windows & Linux, Recommended)](#option-1-standalone-pcm-installer-windows--linux-recommended)
  - [Option 2: Install via `pip` / `pipx` / `uv` (Windows / Linux / macOS)](#option-2-install-via-pip--pipx--uv-windows--linux--macos)
  - [Option 3: Install via AUR (Arch Linux)](#option-3-install-via-aur-arch-linux)
  - [Option 4: Run from Source (Developers)](#option-4-run-from-source-developers)
- [Schematic Controls & Hotkeys](#schematic-controls--hotkeys)
- [Formula & Template Syntax Reference](#formula--template-syntax-reference)
- [Development, Testing & Packaging](#development-testing--packaging)
  - [Run Tests](#run-tests)
  - [Install Dev Plugin into KiCad](#install-dev-plugin-into-kicad)
  - [Build KiCad PCM Packages](#build-kicad-pcm-packages)
- [Project Structure](#project-structure)
- [Logs & Troubleshooting](#logs--troubleshooting)
- [Development Note](#development-note)
- [License](#license)

---

## Screenshots

### Docked Schematic Menu Bar & Live Parametric Card
![SmartNote docked menu bar and rendered card in KiCad Schematic Editor](Screenshots/SmartNote%20card%20.png)

### Floating Split-Pane Editor (Markdown + KaTeX + Live Preview)
![SmartNote floating editor window with live preview](Screenshots/ScreenShot2-editor%20window.png)

---

## Key Features

- **Dimensional Engineering Calculation Engine (Pint + Safe AST Evaluator)**
  - Reference schematic component designators and properties directly: `{{ R1 }}`, `{{ R1.pkg }}`, `{{ R1.mpn }}`, `{{ R1.<CustomField> }}`.
  - Automatically parses electronics shorthand values: `10k`, `4R7`, `0R`, `100n`, `4.7u`, `2.2p`, `10uH`, `3V3`, `1A5`, `16MHz`, etc.
  - Built-in engineering functions and formatting filters: `par()`, `db20()`, `db10()`, `sqrt()`, `log10()`, `ln()`, plus `| unit(...)`, `| pct(...)`, `| tol(...)`, `| round(...)`, and `| eng(...)`.
  - Displays a prominent red error badge (`ERR: <Ref> NOT FOUND`) whenever a referenced component is deleted or missing.
- **Floating Rich-Text Editor & Live Preview**
  - Powered by bundled offline **CodeMirror 6 + Marked + KaTeX**; type `{{` or `@` to autocomplete component references, and `R1.` to autocomplete properties.
  - Frameless movable & 8-way resizable window with an integrated menu bar; **blur auto-commit is disabled by default** so you can switch to datasheets freely and commit explicitly via **Finish Render**, `Ctrl+Enter`, or `Esc`.
  - Three card background modes: **Translucent light (default `translucent`)**, **Fully transparent (`transparent`)**, and **Solid white (`solid`)**.
  - **Bilingual UI (English / Simplified Chinese)**: Automatically follows your OS UI language by default, with live switching anytime via the **🌐 Language / 语言** menu (no restart required).
- **Deep KiCad Schematic Integration**
  - **Draggable Docked Menu Bar**: Automatically docks to the top-right corner of the KiCad 9/10 Schematic Editor (remembers custom offsets) and auto-binds the active `.kicad_sch` sheet and hierarchical sub-sheets.
  - **Select-and-Act Workflows**: `Ctrl+Alt+N` (new card), `Ctrl+Alt+E` (edit selected card), `Ctrl+Alt+U` (update selected card), `Ctrl+Alt+R` (recalculate all cards on sheet), and `Ctrl+V` (paste latest card) — all hotkeys are customizable via **⌨️ Hotkey Settings...**.
  - **Auto-Recalculate on Save**: Background `watchdog` monitors `.kicad_sch` writes and automatically recalculates affected cards after pressing `Ctrl+S` in KiCad.
  - **Single-Instance IPC Wake-up**: Re-clicking the KiCad `SN` toolbar icon wakes the existing companion instance instead of spawning duplicates.
- **Bidirectional Markdown Sync (`smartnotes/`) & Project Notes Export**
  - Automatically mirrors card sources to `<project_dir>/smartnotes/<card_name>.md` with lightweight YAML frontmatter for clean Git diffs and external editing (VS Code, Obsidian, etc.).
  - Saving an edited `.md` file automatically re-evaluates formulas, re-renders the 4x PNG, and writes it back losslessly into the `.kicad_sch` file.
  - **One-Click Project Summary Export**: Aggregates all SmartNote cards across multi-sheet KiCad schematics into a single `<project_root>/<project_name>_DesignNotes.md` with Table of Contents and live evaluated values.
- **Built-in Help, Formula Templates & Syntax Reference**
  - Non-modal always-on-top **Help & Templates** window with 7 ready-to-use hardware engineering templates (RC Filter, DC-DC Vout/UVLO, Voltage Divider, Op-Amp Gain, Parallel Shunt Power, LED Resistor, BOM Summary) plus interactive Markdown, LaTeX, and SmartNote expression / KiCad S-expression syntax examples—insert into the editor or create a new card in one click.

---

## Quick Start

### Option 1: Standalone PCM Installer (Windows & Linux, Recommended)

No Python, `uv`, or internet connection required. Download `kicad-smartnote-<version>-win64-pcm.zip` (Windows 10/11 x64) or `kicad-smartnote-<version>-linux64-pcm.zip` (Linux x86_64) from [Releases](https://github.com/KK0571/KiCadSmartNote/releases), open **KiCad 9 → Plugin and Content Manager → Install from File...**, and select the zip archive.

> **Linux note**: On Linux (X11 / Wayland), SmartNote runs with a draggable floating toolbar; after clicking **Finish Render**, the rendered card is copied to the clipboard—press `Ctrl+V` in KiCad Schematic Editor to place it, and `Ctrl+S` auto-recalculation works automatically.

See [INSTALL.md](INSTALL.md) for step-by-step installation and usage instructions (Chinese).

### Option 2: Install via `pip` / `pipx` / `uv` (Windows / Linux / macOS)

```bash
# Recommended isolated install (avoids PEP 668 on Ubuntu 24.04/macOS & global Qt conflicts)
uv tool install kicad-smartnote
# or with pipx:
pipx install kicad-smartnote
# or standard pip (inside a virtualenv or Windows Python 3.11+):
python -m pip install kicad-smartnote

# Register the toolbar launcher icon into KiCad's scripting/plugins directory
kicad-smartnote --install-plugin
# (Works even when Scripts/ is not on PATH:)
python -m kicad_smartnote --install-plugin

# Check environment, dependencies & KiCad plugin binding
kicad-smartnote --doctor

# Launch SmartNote Companion directly from terminal
kicad-smartnote
# Remove the registered KiCad plugin later if needed:
kicad-smartnote --uninstall-plugin
```

> **Note on `pip` installation**: Standard Python packages do not modify KiCad's Plugin and Content Manager (PCM) database during install, so a `pip`-installed `kicad-smartnote` will **not** appear under KiCad PCM's **Installed** tab. Run `kicad-smartnote --install-plugin` once to register the toolbar icon in KiCad's `scripting/plugins/` directory (supports Windows redirected Documents, Linux XDG + Flatpak, and macOS). If you want it managed inside KiCad PCM, use **Option 1** (`.zip` installer).

### Option 3: Install via AUR (Arch Linux)

Maintained on the Arch User Repository as [`python-kicadsmartnote`](https://aur.archlinux.org/packages/python-kicadsmartnote) (thanks to [taotieren](https://aur.archlinux.org/account/taotieren)):

```bash
# Install using yay (or paru)
yay -Syu python-kicadsmartnote

# Register the toolbar launcher icon into KiCad's scripting/plugins directory
kicad-smartnote --install-plugin
```

> **Arch Linux / distro packaging note**: On Arch Linux, `pyside6` treats Qt WebEngine as an optional dependency—ensure `qt6-webengine` is installed (`sudo pacman -S pyside6 qt6-webengine`). In headless chroot/CI test environments, `tests/conftest.py` automatically enables `QT_QPA_PLATFORM=offscreen` when no display is present.

### Option 4: Run from Source (Developers)

#### 1. Requirements
- **OS**: Windows 10 / 11 (64-bit) or Linux (x86_64)
- **KiCad**: KiCad 9.0 or later (Chinese & English UI supported)
- **Python**: Python 3.11+ (managed with [uv](https://docs.astral.sh/uv/))

#### 2. Sync Dependencies

```powershell
# Install core dependencies, PySide6 UI, pytest, and PyInstaller build tools
uv sync --all-extras --all-groups
```

#### 3. Launch Companion App

```powershell
# Full mode (docked schematic menu bar + system tray + global hotkeys + file watcher)
uv run kicad-smartnote

# Pre-bind a specific schematic on startup
uv run kicad-smartnote --sch path/to/project.kicad_sch

# System tray + hotkeys only (without the docked menu bar)
uv run kicad-smartnote --no-dock
```

#### 4. CLI Modes

```powershell
# Environment & KiCad plugin diagnostics
uv run kicad-smartnote --doctor

# One-shot recalculate SmartNote cards in a schematic and exit
uv run kicad-smartnote --recalc path/to/project.kicad_sch

# Force re-render all cards even when component values are unchanged
uv run kicad-smartnote --recalc path/to/project.kicad_sch --force

# Headless watch-only daemon (auto-recalculate on KiCad Ctrl+S)
uv run kicad-smartnote --watch-only path/to/project.kicad_sch

# One-shot aggregate all project SmartNotes into <project_root>/<project>_DesignNotes.md
uv run kicad-smartnote --export-notes path/to/project.kicad_sch
```

---

## Schematic Controls & Hotkeys

When KiCad 9/10 Schematic Editor is active, a draggable docked menu bar appears in the top-right corner:

```text
⋮⋮ [ SmartNote ▾ ]  + Add  ✎ Edit  ↻ Update  📋 Paste
```

| Action | Menu / Button | Hotkey | Description |
| --- | --- | --- | --- |
| **Add Card** | `+ Add` | `Ctrl+Alt+N` | Open the floating editor; render a 4x PNG card and paste it onto the canvas |
| **Edit Selected Card** | `✎ Edit` | `Ctrl+Alt+E` | Select a card in KiCad and press `Ctrl+Alt+E` to edit its embedded source and replace it live |
| **Update Selected Card** | `↻ Update` | `Ctrl+Alt+U` | After changing component values, select a card and press `Ctrl+Alt+U` to save and refresh only that card |
| **Update All Cards** | `SmartNote ▾ → Update All` | `Ctrl+Alt+R` | Batch recalculate and re-render all SmartNote cards in the active schematic |
| **Paste Latest Card** | `📋 Paste` | `Ctrl+V` | Paste the most recently rendered card onto the canvas again |
| **Auto-Watch on Save** | Tray / Menu toggle | `Ctrl+S` | Enabled by default; recalculates affected cards automatically after saving in KiCad |
| **Open Markdown Folder** | `SmartNote ▾ → Open smartnotes/` | — | Open `<project_dir>/smartnotes/` in Windows Explorer |
| **Export Project Notes** | `SmartNote ▾ → Export Project Notes (.md)` | — | Aggregate all SmartNotes across project sheets into `<project_root>/<project>_DesignNotes.md` |
| **Hotkey Settings** | `SmartNote ▾ → ⌨️ Hotkey Settings...` | — | Customize or disable any global hotkey (takes effect immediately) |
| **Help & Templates** | `❓ Help` / `SmartNote ▾ → Help & Templates` | — | Open formula template picker and Markdown / LaTeX / expression syntax reference |

---

## Formula & Template Syntax Reference

| Expression Example | Description | Output Example |
| --- | --- | --- |
| `{{ R1 }}` / `{{ R1.val }}` | Read `R1` value with inferred SI unit | `10.00 kΩ` |
| `{{ R1.pkg }}` | Extract short package name from footprint | `0603` |
| `{{ R1.mpn }}` / `{{ R1.Tolerance }}` | Read custom component field (case-insensitive) | `RC0603FR-0710KL` |
| `{{ 1 / (2 * pi * R1 * C1) \| unit('kHz', 2) }}` | RC cutoff frequency formatted to target unit & decimals | `15.92 kHz` |
| `{{ R1 / (R1 + R2) \| pct(2) }}` | Percentage formatting | `33.33%` |
| `{{ 3.3V * R1 / (R1 + R2) \| tol(0.01, 'V', 3) }}` | Output voltage with tolerance annotation | `1.100 V (±1.0%)` |
| `{{ par(R1, R2) \| unit('kΩ', 2) }}` | Parallel resistance calculation (supports `0R`) | `6.67 kΩ` |
| `{{ db20(R2 / R1) \| unit('dB', 2) }}` | Voltage gain in decibels $20\log_{10}(A_v)$ | `6.02 dB` |
| `{{ 12345 \| eng(2) }}` / `{{ 3.14159 \| round(2) }}` | Engineering notation / fixed decimals | `12.35 k` / `3.14` |

Standard Markdown (headings, lists, blockquotes, code blocks, aligned GFM tables) and LaTeX inline (`$...$`) / display (`$$...$$`) math are fully supported.

---

## Development, Testing & Packaging

### Run Tests

```powershell
uv run pytest
```

### Install Dev Plugin into KiCad

Binds the local `.venv` into KiCad 9's `scripting/plugins` directory and generates `Start_KiCad_SmartNote.bat`:

```powershell
uv run python kicad_plugin/install_plugin.py --kicad-version 9.0
```

### Build KiCad PCM Packages

```powershell
# 1. Lightweight local dev PCM zip (uses local .venv)
uv run python kicad_plugin/build_pcm_zip.py

# 2. Self-contained Windows 64-bit PCM zip (PyInstaller bundle, zero target dependencies)
uv run python kicad_plugin/build_standalone_pcm.py
```

Standalone build outputs in `dist/`:
- `dist/KiCadSmartNote/KiCadSmartNote.exe`
- `dist/kicad-smartnote-<version>-win64-pcm.zip`
- `dist/安装说明.md`

---

## Project Structure

```text
KiCadSmartNote/
├── src/kicad_smartnote/
│   ├── __main__.py                  # `python -m kicad_smartnote` entry point
│   ├── cli.py                       # Pure-stdlib CLI (`--doctor`, `--install-plugin`, etc.)
│   ├── main.py                      # Companion app (docked bar, tray, hotkeys, CLI, IPC)
│   ├── i18n.py                      # Bilingual (zh_CN / en_US) localization & system auto-detect
│   ├── hotkeys.py                   # Customizable global hotkey persistence & parsing
│   ├── engine/
│   │   ├── unit_lexer.py            # Electronics value lexer & SI unit normalizer
│   │   └── evaluator.py             # Pint-powered safe AST evaluator & filter pipeline
│   ├── kicad_bridge/
│   │   ├── sexpr_parser.py          # Lossless .kicad_sch S-Expression & PNG tEXt codec
│   │   ├── clipboard_bridge.py      # Win32 clipboard S-Expression bridge & live paste
│   │   ├── coord_mapper.py          # KiCad window tracking & active schematic auto-binding
│   │   ├── file_watcher.py          # watchdog save monitor & incremental recalculation
│   │   ├── markdown_sync.py         # Bidirectional <project>/smartnotes/*.md sync
│   │   └── plugin_installer.py      # Cross-platform KiCad ActionPlugin installer
│   └── ui/
│       ├── card_renderer.py         # Offline QtWebEngine 4x (384 DPI) PNG card renderer
│       ├── floating_editor.py       # Movable & resizable frameless floating editor
│       ├── docked_menubar.py        # Draggable KiCad schematic docked menu bar
│       ├── help_dialog.py           # Formula templates, syntax guide & Version/About check
│       ├── hotkey_dialog.py         # Global hotkey configuration dialog
│       ├── assets/                  # Bundled brand logo & pre-rendered PNG icons
│       └── web_assets/              # Offline frontend bundles (CodeMirror 6, KaTeX, Marked)
├── kicad_plugin/
│   ├── metadata.json                # KiCad PCM v1 metadata
│   ├── plugins/smartnote_action.py  # KiCad ActionPlugin launcher
│   ├── install_plugin.py            # Dev plugin one-click installer
│   ├── build_pcm_zip.py             # Lightweight local PCM zip builder
│   └── build_standalone_pcm.py      # Standalone win64 PyInstaller + PCM zip builder
├── tests/                           # Unit & integration tests with schematic fixtures
├── INSTALL.md                       # End-user installation guide (Windows standalone)
└── pyproject.toml                   # Project dependencies & pytest configuration
```

---

## Logs & Troubleshooting

- **Source mode log**: `smartnote_runtime.log` in the repository root
- **Standalone build log**: `%USERPROFILE%\.kicad_smartnote.log`

---

## Development Note

Concept design, hardware engineering workflows, and real-world KiCad validation by a human hardware engineer — **Co-created by Human HW Engineer + Gemini 4 Neon**.

---

## License

MIT
