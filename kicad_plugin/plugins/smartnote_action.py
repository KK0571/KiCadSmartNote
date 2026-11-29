"""KiCad 9 ActionPlugin launcher packaged for KiCad PCM ("Install from File...").

Clicking the plugin in KiCad 9 launches the SmartNote Companion (single-instance),
which automatically attaches the draggable `[ SmartNote ▾ ]  + 添加  ✎ 编辑  ↻ 更新`
toolbar onto KiCad 9's Schematic Editor and auto-binds the currently open schematic.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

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
    cfg = _load_runtime_config()
    python_exe = cfg.get("pythonw") or cfg.get("python") or sys.executable
    main_py = cfg.get("main_py")
    if not main_py or not Path(main_py).is_file():
        return None

    cmd = [str(python_exe), str(main_py)]
    if schematic_path is not None and schematic_path.is_file():
        cmd.extend(["--sch", str(schematic_path)])

    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen(cmd, creationflags=creation_flags)


if pcbnew is not None:  # pragma: no cover - runs inside KiCad 9 process

    class KiCadSmartNoteActionPlugin(pcbnew.ActionPlugin):
        def defaults(self) -> None:
            self.name = "KiCad SmartNote (原理图参数化图注)"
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
