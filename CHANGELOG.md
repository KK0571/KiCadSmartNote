# Changelog

All notable changes to **KiCad SmartNote** are documented in this file.  
Every tagged release (`v*`) automatically publishes its corresponding section below to **GitHub Releases**.

---

## [0.5.1] - 2026-12-06

### ✨ New Features
- **Headless Linux Pytest Auto-Bootstrap** (`tests/conftest.py`): Automatically defaults `QT_QPA_PLATFORM=offscreen` on Linux when neither `DISPLAY` nor `WAYLAND_DISPLAY` is present, allowing clean chroot / Docker / AUR packaging builds to run plain `pytest` directly.
- **Version Synchronization Guard**: Added `test_version_numbers_are_synchronized` to verify `pyproject.toml`, `kicad_smartnote.__version__`, and `kicad_plugin/metadata.json` stay in sync before release.
- **Arch Linux Diagnostics & Packaging Hints**: Added `sudo pacman -S pyside6 qt6-webengine` guidance to `kicad-smartnote --doctor` and READMEs.
- **Automated Release Notes**: Added `CHANGELOG.md`, `.github/release.yml`, and automatic Release Notes extraction in GitHub Actions so every GitHub Release displays structured **New Features** and **Bug Fixes**.

### 🐛 Bug Fixes
- **POSIX Schematic Path Resolution (#1)**: Extended `coord_mapper.py` window-title direct path regex (`_extract_direct_schematic_path`) to match both Windows (`C:\` / `C:/`) and POSIX (`/`) absolute `.kicad_sch` paths, with cross-platform unit tests.
- **Cross-Platform Win32 Save Test (#1)**: Mocked `cb.sys.platform = "win32"` in `test_trigger_kicad_save_skips_clean_window_and_waits_for_mtime_on_dirty` so the test executes and passes reliably on Linux/macOS/Windows.
- **PCM Icon Docstring & Toolbar Size Check (#1)**: Synced `kicad_plugin/build_pcm_zip.py` header comments (`128x128` PCM icon / `32x32` toolbar icon) and added explicit `(32, 32)` verification for `plugins/icon.png`.
- **Headless Software-Rendering Latency Budget (#1)**: Made `test_renderer.py`'s render timing budget environment-aware (1500 ms default sanity ceiling for zero-flake packaging/CI runs; opt-in strict `< 150 ms` PRD benchmark via `SMARTNOTE_STRICT_PERF=1`, custom `SMARTNOTE_RENDER_BUDGET_MS`, or `SMARTNOTE_SKIP_PERF_BUDGET=1`) while keeping all functional, pixel, and PNG metadata assertions mandatory.
- **Defensive Shutdown Cleanup (#1)**: Hardened `SmartNoteCompanion.shutdown()` with `getattr(..., None)` guards to prevent `AttributeError` during partial initialization teardown.

### 📚 Documentation
- Added GitHub-compatible Table of Contents to both `README.md` and `README-CN.md`, and updated the project directory tree to reflect the `src/kicad_smartnote/` package layout.
- Special thanks to [@taotieren](https://github.com/taotieren) for the detailed Arch Linux chroot packaging feedback in [#1](https://github.com/KK0571/KiCadSmartNote/issues/1)!

---

## [0.5.0] - 2026-12-05

### ✨ New Features
- **Single-Namespace Package Refactor (`kicad_smartnote`)**: Consolidated all source modules cleanly under `src/kicad_smartnote/`, eliminating top-level `site-packages` namespace pollution (`ui`, `engine`, `main`, etc.) for `pip` / `pipx` / `uv tool` installs.
- **Pure-Stdlib CLI & Environment Diagnostics**: Added `python -m kicad_smartnote` and `kicad-smartnote` CLI with `--doctor`, `--install-plugin`, `--uninstall-plugin`, `--plugin-dir`, and `--version` (zero Qt imports required for diagnostics/plugin registration).
- **Brand Logo on Menubars**: Added crisp 2x HiDPI SmartNote brand logo to the leftmost side of both the KiCad docked toolbar and the floating editor header bar.
- **Help Menu Version Check & GitHub Links**: Added **Version & About (`v0.5.0`)** tab (with non-blocking online GitHub Releases update check, runtime environment info, and Releases links) plus direct **GitHub Repository** links across Help submenus and the Help dialog footer.
- **Cross-Platform KiCad Plugin Discovery**: Added Linux Flatpak (`~/.var/app/org.kicad.KiCad/data/kicad`) detection and pre-rendered static `icon_32.png` / `icon_128.png` assets.

### 🐛 Bug Fixes
- **Universal `pip` Launch Crash Under KiCad (`PYTHONNOUSERSITE=1`)**: Sanitized KiCad's injected Python/Qt environment variables (`PYTHONNOUSERSITE`, `PYTHONHOME`, `PYTHONPATH`, `QT_PLUGIN_PATH`, etc.) in the ActionPlugin launcher, and added an early-exit watchdog with `wx.MessageBox` error dialogs + `~/.kicad_smartnote_launch.log` so startup failures never fail silently.
- **User-Writable Logs for `pip` Installs**: Routed `pip`-installed logs to `~/.kicad_smartnote.log` instead of read-only `site-packages`.
- **Test Suite Hardening**: Updated PCM icon size test to `(128, 128)`, initialized `_help_dialog` / `_hotkey_dialog` in `shutdown` test, and migrated IPC wake test to a genuine child subprocess.

---

## [0.4.3] - 2026-12-04

### ✨ New Features
- Added `--install-plugin` / `--uninstall-plugin` CLI commands and refreshed KiCad SmartNote icon (128×128 PCM / 32×32 toolbar).

---

## [0.4.2] - 2026-12-04

### 🐛 Bug Fixes
- Hardened renderer stability, isolated zoom & tile guard, and restored clipboard reliability.

---

## [0.4.1] - 2026-12-03

### ✨ New Features
- Added Linux x86_64 support, standard PyPI packaging, and multi-platform GitHub Actions CI/Release workflow (Windows PCM + Linux PCM + PyPI Trusted Publishing).

---

## [0.4.0] - 2026-12-03

### ✨ New Features
- Pruned standalone PCM bundle (-48 MB), added GitHub Actions CI/Release pipelines, and synced PRD roadmap.
