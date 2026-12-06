"""Pure-stdlib CLI dispatcher and `--doctor` diagnostics for KiCad SmartNote.

Keeping lightweight CLI commands (`--doctor`, `--install-plugin`, `--uninstall-plugin`,
`--version`) free of top-level Qt/PySide6 imports guarantees they run instantaneously
even on headless servers or machines missing Linux Qt shared libraries, allowing
`kicad-smartnote --doctor` to diagnose missing dependencies and print exact fix steps.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import platform
import sys
from pathlib import Path

from kicad_smartnote import __version__
from kicad_smartnote.kicad_bridge.plugin_installer import (
    detect_kicad_plugin_dirs,
    install_kicad_plugin_files,
    uninstall_kicad_plugin_files,
)


def resolve_log_paths() -> tuple[Path, Path, Path]:
    """Return `(runtime_log, crash_log, launch_log)` in a guaranteed user-writable location."""
    pkg_dir = Path(__file__).resolve().parent
    src_dir = pkg_dir.parent
    repo_root = src_dir.parent
    launch_log = Path.home() / ".kicad_smartnote_launch.log"
    if (
        not getattr(sys, "frozen", False)
        and src_dir.name == "src"
        and (repo_root / "pyproject.toml").is_file()
    ):
        return (
            repo_root / "smartnote_runtime.log",
            repo_root / "smartnote_crash.log",
            launch_log,
        )
    return (
        Path.home() / ".kicad_smartnote.log",
        Path.home() / ".kicad_smartnote_crash.log",
        launch_log,
    )


def run_doctor(*, kicad_version: str | None = None, plugin_dir: Path | None = None) -> int:
    """Inspect Python runtime, core dependencies, offline assets, and KiCad plugin registration."""
    print(f"KiCad SmartNote v{__version__} — Environment Diagnostics (--doctor)")
    print("=" * 64)
    print(f"OS / Platform : {platform.platform()} ({sys.platform})")
    print(f"Python        : {sys.version.splitlines()[0]}")
    print(f"Executable    : {sys.executable}")
    print(f"Package Dir   : {Path(__file__).resolve().parent}")

    ok = True
    print("\n[1/4] Core Dependencies")
    checks: list[tuple[str, str]] = [
        ("pint", "Physical unit & engineering formula engine"),
        ("platformdirs", "Required by pint unit registry cache"),
        ("sexpdata", "KiCad S-Expression schematic parser"),
        ("watchdog", "Background .kicad_sch / .md file watcher"),
        ("PySide6.QtWidgets", "Qt6 desktop UI framework"),
        ("PySide6.QtWebEngineWidgets", "Offline KaTeX / CodeMirror6 Chromium renderer"),
    ]
    if sys.platform == "win32":
        checks.append(("win32gui", "Win32 window tracking & clipboard bridge (pywin32)"))

    qt_failed = False
    for mod_name, desc in checks:
        try:
            mod = importlib.import_module(mod_name)
            ver = getattr(mod, "__version__", "")
            suffix = f" ({ver})" if ver else ""
            print(f"  [OK]   {mod_name:<28}{suffix} — {desc}")
        except Exception as exc:
            ok = False
            if mod_name.startswith("PySide6"):
                qt_failed = True
            print(f"  [FAIL] {mod_name:<28} — {type(exc).__name__}: {exc}")

    if qt_failed and sys.platform.startswith("linux"):
        print("\n  Hint (Ubuntu/Debian Linux QtWebEngine system libraries):")
        print(
            "    sudo apt install libegl1 libgl1 libxcb-cursor0 libnss3 "
            "libxkbcommon0 libdbus-1-3 libgbm1 libasound2t64"
        )
        print("  Hint (Arch Linux):")
        print("    sudo pacman -S pyside6 qt6-webengine")

    print("\n[2/4] Offline Web & Icon Assets")
    pkg_dir = Path(__file__).resolve().parent
    asset_checks = [
        pkg_dir / "ui" / "web_assets" / "editor.html",
        pkg_dir / "ui" / "web_assets" / "vendor" / "katex.min.js",
        pkg_dir / "ui" / "web_assets" / "vendor" / "codemirror6.bundle.js",
        pkg_dir / "ui" / "assets" / "icon_32.png",
        pkg_dir / "ui" / "assets" / "icon_128.png",
    ]
    for asset in asset_checks:
        if asset.is_file():
            print(f"  [OK]   {asset.relative_to(pkg_dir).as_posix()} ({asset.stat().st_size} B)")
        else:
            ok = False
            print(f"  [FAIL] Missing bundled asset: {asset}")

    print("\n[3/4] KiCad ActionPlugin Registration")
    targets = [plugin_dir] if plugin_dir is not None else detect_kicad_plugin_dirs(kicad_version)
    registered_any = False
    for target in targets:
        action_py = target / "smartnote_action.py"
        cfg_json = target / "smartnote_runtime.json"
        if action_py.is_file():
            registered_any = True
            status_detail = "installed"
            if cfg_json.is_file():
                try:
                    cfg = json.loads(cfg_json.read_text(encoding="utf-8"))
                    py_path = cfg.get("pythonw") or cfg.get("python") or ""
                    if py_path and Path(py_path).is_file():
                        status_detail = f"OK -> {py_path}"
                    else:
                        ok = False
                        status_detail = f"BROKEN runtime path: {py_path!r} (re-run --install-plugin)"
                except Exception as exc:
                    ok = False
                    status_detail = f"INVALID JSON: {exc}"
            print(f"  [OK]   {target} ({status_detail})")
        else:
            print(f"  [INFO] Not registered at: {target}")
    if not registered_any:
        print("  Hint: Run `python -m kicad_smartnote --install-plugin` to register the KiCad toolbar icon.")

    print("\n[4/4] Log Files & Environment")
    runtime_log, crash_log, launch_log = resolve_log_paths()
    print(f"  Runtime log : {runtime_log}")
    print(f"  Crash log   : {crash_log}")
    print(f"  Launch log  : {launch_log}")
    for env_var in ("PYTHONNOUSERSITE", "PYTHONHOME", "PYTHONPATH", "QT_PLUGIN_PATH"):
        val = os.environ.get(env_var)
        if val:
            print(f"  [WARN] Active env {env_var}={val!r} (launcher strips this automatically)")

    print("\nResult:", "ALL CHECKS PASSED" if ok else "ISSUES DETECTED (see [FAIL] items above)")
    return 0 if ok else 1


def build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kicad-smartnote",
        description="KiCad 9/10 Parametric Calculation & Rich-Text Annotation Plugin Companion",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"kicad-smartnote {__version__}",
    )
    parser.add_argument(
        "--sch",
        type=Path,
        default=None,
        help="Path to the target .kicad_sch schematic file to monitor/edit.",
    )
    parser.add_argument(
        "--recalc",
        type=Path,
        default=None,
        metavar="SCH_PATH",
        help="One-shot CLI mode: recalculate & re-render SmartNote cards in SCH_PATH and exit.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="With --recalc, re-render all SmartNote cards even if component values did not change.",
    )
    parser.add_argument(
        "--watch-only",
        type=Path,
        default=None,
        metavar="SCH_PATH",
        help="Headless watcher mode: monitor SCH_PATH and auto-recalculate on every KiCad Ctrl+S.",
    )
    parser.add_argument(
        "--export-notes",
        type=Path,
        default=None,
        metavar="SCH_PATH",
        help="One-shot CLI mode: aggregate all project SmartNotes into one root Markdown file and exit.",
    )
    parser.add_argument(
        "--no-dock",
        action="store_true",
        help="Disable the docked CAD menu bar on KiCad Schematic Editor (use system tray + hotkeys only).",
    )
    parser.add_argument(
        "--install-plugin",
        action="store_true",
        help="Register the KiCad ActionPlugin toolbar launcher into KiCad scripting/plugins and exit.",
    )
    parser.add_argument(
        "--uninstall-plugin",
        action="store_true",
        help="Remove the KiCad ActionPlugin launcher registered by --install-plugin and exit.",
    )
    parser.add_argument(
        "--kicad-version",
        type=str,
        default=None,
        help="Target KiCad version (e.g. 9.0, 10.0) for --install-plugin / --uninstall-plugin / --doctor.",
    )
    parser.add_argument(
        "--plugin-dir",
        type=Path,
        default=None,
        help="Explicit KiCad plugin directory override for --install-plugin / --uninstall-plugin / --doctor.",
    )
    parser.add_argument(
        "--doctor",
        action="store_true",
        help="Run environment, dependency, and KiCad plugin registration diagnostics and exit.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_cli_parser()
    args = parser.parse_args(argv)

    if args.doctor:
        return run_doctor(kicad_version=args.kicad_version, plugin_dir=args.plugin_dir)

    if args.uninstall_plugin:
        removed = uninstall_kicad_plugin_files(
            kicad_version=args.kicad_version,
            target_dir=args.plugin_dir,
        )
        if removed:
            for path in removed:
                print(f"[SmartNote] Removed KiCad plugin: {path}")
        else:
            print("[SmartNote] No registered KiCad plugin found to remove.")
        return 0

    if args.install_plugin:
        installed = install_kicad_plugin_files(
            kicad_version=args.kicad_version,
            target_dir=args.plugin_dir,
        )
        for path in installed:
            print(f"[SmartNote] Installed KiCad plugin -> {path}")
        print("[SmartNote] Restart KiCad PCB Editor (or reload plugins) to see the SmartNote toolbar icon.")
        return 0

    # Lazy-import Qt/PySide6 main runtime only when launching GUI / recalc / watch / export
    from kicad_smartnote.main import main as run_app_main

    return run_app_main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
