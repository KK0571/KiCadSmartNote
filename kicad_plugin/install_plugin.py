"""One-click installer for KiCad 9 SmartNote plugin and silent Windows launcher.

Usage:
    uv run python kicad_plugin/install_plugin.py [--kicad-version 9.0] [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_SRC_DIR = REPO_ROOT / "kicad_plugin" / "plugins"


def default_kicad_plugins_dir(kicad_version: str = "9.0") -> Path:
    docs = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Documents"
    return docs / "KiCad" / kicad_version / "scripting" / "plugins" / "kicad_smartnote"


def resolve_venv_executables(repo_root: Path = REPO_ROOT) -> tuple[Path, Path]:
    scripts = repo_root / ".venv" / "Scripts"
    py = scripts / "python.exe"
    pyw = scripts / "pythonw.exe"
    return (py if py.is_file() else Path(sys.executable)), (
        pyw if pyw.is_file() else (py if py.is_file() else Path(sys.executable))
    )


def install_kicad_plugin(
    *,
    target_dir: Path | None = None,
    kicad_version: str = "9.0",
    launcher_bat_path: Path | None = None,
    dry_run: bool = False,
) -> dict[str, str]:
    """Install SmartNote ActionPlugin launcher into KiCad 9 scripting/plugins and generate `.bat`."""
    dest = target_dir or default_kicad_plugins_dir(kicad_version)
    py_exe, pyw_exe = resolve_venv_executables(REPO_ROOT)
    main_py = REPO_ROOT / "src" / "kicad_smartnote" / "main.py"
    bat_path = launcher_bat_path or (REPO_ROOT / "Start_KiCad_SmartNote.bat")

    runtime_cfg = {
        "repo_root": str(REPO_ROOT),
        "python": str(py_exe),
        "pythonw": str(pyw_exe),
        "main_py": str(main_py),
    }

    bat_content = (
        "@echo off\r\n"
        "REM Silent launcher for KiCad SmartNote Plugin Companion (Docked Menu + Tray + Hotkeys)\r\n"
        'start "" "%~dp0.venv\\Scripts\\pythonw.exe" "%~dp0src\\kicad_smartnote\\main.py" %*\r\n'
    )

    if not dry_run:
        dest.mkdir(parents=True, exist_ok=True)
        for fname in ("__init__.py", "smartnote_action.py"):
            shutil.copy2(PLUGIN_SRC_DIR / fname, dest / fname)
        (dest / "smartnote_runtime.json").write_text(
            json.dumps(runtime_cfg, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        bat_path.write_text(bat_content, encoding="utf-8")

    return {
        "plugin_dir": str(dest),
        "launcher_bat": str(bat_path),
        "pythonw": str(pyw_exe),
        "main_py": str(main_py),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install KiCad SmartNote plugin for KiCad 9/10")
    parser.add_argument("--kicad-version", default="9.0", help="Target KiCad version (default: 9.0)")
    parser.add_argument("--target-dir", type=Path, default=None, help="Override plugin install path")
    parser.add_argument("--dry-run", action="store_true", help="Print planned install paths only")
    args = parser.parse_args(argv)

    info = install_kicad_plugin(
        target_dir=args.target_dir,
        kicad_version=args.kicad_version,
        dry_run=args.dry_run,
    )
    prefix = "[DRY-RUN]" if args.dry_run else "[INSTALLED]"
    print(f"{prefix} KiCad Plugin Dir : {info['plugin_dir']}")
    print(f"{prefix} Silent Launcher  : {info['launcher_bat']}")
    print(f"{prefix} Runtime PythonW  : {info['pythonw']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
