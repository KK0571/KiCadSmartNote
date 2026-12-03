"""KiCad 9 ActionPlugin launcher packaged for KiCad PCM ("Install from File...").

Clicking the plugin in KiCad 9 launches the SmartNote Companion (single-instance),
which automatically attaches the draggable `[ SmartNote ▾ ]  + 添加  ✎ 编辑  ↻ 更新`
toolbar onto KiCad 9's Schematic Editor and auto-binds the currently open schematic.
"""

from __future__ import annotations

import ctypes
import json
import locale
import os
import stat
import subprocess
import sys
from pathlib import Path


def _is_chinese_ui_locale() -> bool:
    if sys.platform == "win32":
        try:
            lang_id = int(ctypes.windll.kernel32.GetUserDefaultUILanguage())
            return (lang_id & 0x3FF) == 0x04
        except Exception:
            pass
    try:
        loc = locale.getlocale()[0] or ""
        return str(loc).lower().startswith("zh")
    except Exception:
        return False

try:
    import pcbnew
except ImportError:  # pragma: no cover - outside KiCad's embedded Python
    pcbnew = None


def _load_runtime_config() -> dict[str, str]:
    cfg_path = Path(__file__).parent / "smartnote_runtime.json"
    if cfg_path.is_file():
        return json.loads(cfg_path.read_text(encoding="utf-8"))
    return {}


def launch_smartnote_companion(schematic_path: Path | None = None) -> subprocess.Popen | None:
    plugin_dir = Path(__file__).parent
    popen_kwargs: dict[str, object] = {}
    if sys.platform == "win32":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        popen_kwargs["start_new_session"] = True

    # 1. Prefer self-contained standalone executable bundled inside the PCM package (portable!)
    exe_name = "KiCadSmartNote.exe" if sys.platform == "win32" else "KiCadSmartNote"
    bundled_exe = plugin_dir / "bin" / exe_name
    if bundled_exe.is_file():
        if sys.platform != "win32":
            try:
                mode = bundled_exe.stat().st_mode
                if not (mode & stat.S_IXUSR):
                    os.chmod(bundled_exe, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            except OSError:
                pass
        cmd = [str(bundled_exe)]
        if schematic_path is not None and schematic_path.is_file():
            cmd.extend(["--sch", str(schematic_path)])
        return subprocess.Popen(cmd, cwd=str(bundled_exe.parent), **popen_kwargs)  # type: ignore[arg-type]

    # 2. Fallback to dev-mode runtime JSON pointing to local venv pythonw + src/main.py
    cfg = _load_runtime_config()
    python_exe = cfg.get("pythonw") or cfg.get("python") or sys.executable
    main_py = cfg.get("main_py")
    if not main_py or not Path(main_py).is_file():
        return None

    cmd = [str(python_exe), str(main_py)]
    if schematic_path is not None and schematic_path.is_file():
        cmd.extend(["--sch", str(schematic_path)])

    return subprocess.Popen(cmd, **popen_kwargs)  # type: ignore[arg-type]


if pcbnew is not None:  # pragma: no cover - runs inside KiCad 9 process

    class KiCadSmartNoteActionPlugin(pcbnew.ActionPlugin):
        def defaults(self) -> None:
            self.name = (
                "KiCad SmartNote (原理图参数化图注)"
                if _is_chinese_ui_locale()
                else "KiCad SmartNote (Parametric Schematic Notes)"
            )
            self.category = "Documentation"
            self.description = (
                "Launch KiCad SmartNote draggable schematic toolbar, live floating editor "
                "(Alt+N/E/U/R), and auto-recalc watcher."
            )
            self.show_toolbar_button = True
            icon_path = Path(__file__).parent / "icon.png"
            if icon_path.is_file():
                self.icon_file_name = str(icon_path)

        def Run(self) -> None:
            board = pcbnew.GetBoard()
            sch_path: Path | None = None
            if board is not None and board.GetFileName():
                candidate = Path(board.GetFileName()).with_suffix(".kicad_sch")
                if candidate.is_file():
                    sch_path = candidate
            launch_smartnote_companion(sch_path)

else:

    class KiCadSmartNoteActionPlugin:  # Stub for non-KiCad unit testing
        def register(self) -> None:
            pass
