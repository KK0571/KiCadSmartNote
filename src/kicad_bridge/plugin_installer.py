"""KiCad ActionPlugin registration & crisp HiDPI icon generator for pip/CLI installs.

Provides:
- `render_plugin_icon_png(size)`: 4x supersampled anti-aliased RGBA PNG `"SN"` icon
  (64x64 for KiCad PCB Editor toolbar, 128x128 for PCM package card) with zero mosaic.
- `install_kicad_plugin_files(...)`: registers the lightweight KiCad ActionPlugin
  launcher into KiCad 8/9/10's `scripting/plugins/kicad_smartnote/` directory.
- `uninstall_kicad_plugin_files(...)`: cleanly removes the registered plugin directory.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPen,
)

PLUGIN_FOLDER_NAME = "kicad_smartnote"

_PLUGIN_INIT_PY = '''"""KiCad 9/10 ActionPlugin entry point for KiCad SmartNote."""

from .smartnote_action import KiCadSmartNoteActionPlugin

KiCadSmartNoteActionPlugin().register()
'''

_PLUGIN_ACTION_PY = '''"""KiCad 9/10 ActionPlugin launcher registered via `kicad-smartnote --install-plugin`."""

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

    # 1. Prefer self-contained standalone executable bundled inside PCM packages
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

    # 2. Launch via pythonw/python + main.py recorded by `kicad-smartnote --install-plugin`
    cfg = _load_runtime_config()
    python_exe = cfg.get("pythonw") or cfg.get("python") or ""
    main_py = cfg.get("main_py") or ""
    if python_exe and Path(python_exe).is_file() and main_py and Path(main_py).is_file():
        cmd = [str(python_exe), str(main_py)]
        if schematic_path is not None and schematic_path.is_file():
            cmd.extend(["--sch", str(schematic_path)])
        return subprocess.Popen(cmd, **popen_kwargs)  # type: ignore[arg-type]

    # 3. Fallback to installed `kicad-smartnote` CLI executable
    cli_exe = cfg.get("cli_exe") or ""
    if cli_exe and Path(cli_exe).is_file():
        cmd = [str(cli_exe)]
        if schematic_path is not None and schematic_path.is_file():
            cmd.extend(["--sch", str(schematic_path)])
        return subprocess.Popen(cmd, **popen_kwargs)  # type: ignore[arg-type]

    return None


if pcbnew is not None:  # pragma: no cover - runs inside KiCad process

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
                "(Ctrl+Alt+N/E/U/R), and auto-recalc watcher."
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
'''


def resolve_app_icon_path() -> Path | None:
    """Locate the bundled high-res `ui/assets/icon.png` asset (source, wheel, or PyInstaller)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        frozen_icon = Path(sys._MEIPASS) / "ui" / "assets" / "icon.png"
        if frozen_icon.is_file():
            return frozen_icon
    local_icon = Path(__file__).resolve().parent.parent / "ui" / "assets" / "icon.png"
    if local_icon.is_file():
        return local_icon
    return None


def render_plugin_icon_png(size: int = 64) -> bytes:
    """Render a crisp `size x size` RGBA PNG icon for KiCad toolbar & PCM.

    Uses the bundled master `ui/assets/icon.png` downsampled with smooth filtering,
    falling back to a 4x-supersampled programmatic `"SN"` badge if the asset is absent.
    """
    app = QGuiApplication.instance()
    if app is None:
        app = QGuiApplication([])

    target = max(16, int(size))
    icon_path = resolve_app_icon_path()
    if icon_path is not None:
        src_img = QImage(str(icon_path))
        if not src_img.isNull():
            # Multi-step mipmap halving prevents thin diagonal strokes (like the pencil)
            # from aliasing or breaking into dots at 24-32px KiCad toolbar sizes.
            cur = src_img
            while cur.width() > target * 2 and cur.height() > target * 2:
                cur = cur.scaled(
                    max(target, cur.width() // 2),
                    max(target, cur.height() // 2),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            scaled = cur.scaled(
                target,
                target,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            ba = QByteArray()
            buf = QBuffer(ba)
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            scaled.save(buf, "PNG")
            buf.close()
            return bytes(ba.data())

    scale = 4
    work = target * scale

    img = QImage(work, work, QImage.Format.Format_RGBA8888)
    img.fill(Qt.GlobalColor.transparent)

    painter = QPainter(img)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    pad = work * 0.025
    rect = QRectF(pad, pad, work - 2.0 * pad, work - 2.0 * pad)
    radius = work * 0.16

    grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    grad.setColorAt(0.0, QColor("#2563eb"))
    grad.setColorAt(1.0, QColor("#1e3a8a"))
    painter.setBrush(grad)
    pen = QPen(QColor("#93c5fd"))
    pen.setWidthF(max(2.0, work * 0.032))
    painter.setPen(pen)
    painter.drawRoundedRect(rect, radius, radius)

    font = QFont("Segoe UI" if sys.platform == "win32" else "DejaVu Sans")
    font.setPixelSize(int(round(work * 0.56)))
    font.setWeight(QFont.Weight.Bold)
    font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 93.0)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    painter.setFont(font)

    # Subtle drop shadow for crisp legibility on light & dark KiCad toolbars
    shadow_rect = rect.translated(0.0, work * 0.025)
    painter.setPen(QColor(15, 23, 42, 110))
    painter.drawText(shadow_rect, Qt.AlignmentFlag.AlignCenter, "SN")

    painter.setPen(QColor("#ffffff"))
    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "SN")
    painter.end()

    final_img = img.scaled(
        target,
        target,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )

    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    final_img.save(buf, "PNG")
    buf.close()
    return bytes(ba.data())


def _windows_documents_dir() -> Path:
    """Resolve the real Windows 'Documents' Known Folder (supports redirected D:/G:/OneDrive paths)."""
    try:
        import ctypes
        import ctypes.wintypes as wintypes

        CSIDL_PERSONAL = 5
        SHGFP_TYPE_CURRENT = 0
        buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
        shell32 = ctypes.windll.shell32
        shell32.SHGetFolderPathW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.LPWSTR,
        ]
        shell32.SHGetFolderPathW.restype = ctypes.c_long
        hr = shell32.SHGetFolderPathW(None, CSIDL_PERSONAL, None, SHGFP_TYPE_CURRENT, buf)
        if hr == 0 and buf.value:
            return Path(buf.value)
    except Exception:
        pass
    return Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Documents"


def _kicad_user_data_root() -> Path:
    if sys.platform == "win32":
        return _windows_documents_dir() / "KiCad"
    if sys.platform == "darwin":
        return Path.home() / "Documents" / "KiCad"
    xdg_data = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg_data) if xdg_data else (Path.home() / ".local" / "share")
    return base / "kicad"


def detect_kicad_plugin_dirs(
    kicad_version: str | None = None,
    *,
    kicad_root: Path | None = None,
) -> list[Path]:
    """Return KiCad `scripting/plugins/kicad_smartnote` target directories."""
    root = kicad_root or _kicad_user_data_root()
    if kicad_version:
        return [root / kicad_version / "scripting" / "plugins" / PLUGIN_FOLDER_NAME]

    found: list[Path] = []
    if root.is_dir():
        ver_re = re.compile(r"^\d+\.\d+$")
        versions = sorted(
            (p.name for p in root.iterdir() if p.is_dir() and ver_re.match(p.name)),
            key=lambda v: tuple(int(part) for part in v.split(".")),
            reverse=True,
        )
        for ver in versions:
            major = int(ver.split(".")[0])
            if major >= 8:
                found.append(root / ver / "scripting" / "plugins" / PLUGIN_FOLDER_NAME)
    if not found:
        found.append(root / "9.0" / "scripting" / "plugins" / PLUGIN_FOLDER_NAME)
    return found


def _resolve_current_runtime() -> dict[str, str]:
    py_exe = Path(sys.executable).resolve()
    pyw_exe = py_exe
    if sys.platform == "win32":
        cand = py_exe.with_name("pythonw.exe")
        if cand.is_file():
            pyw_exe = cand
    main_py = Path(__file__).resolve().parent.parent / "main.py"
    cli_exe = shutil.which("kicad-smartnote") or ""
    return {
        "python": str(py_exe),
        "pythonw": str(pyw_exe),
        "main_py": str(main_py),
        "cli_exe": str(cli_exe),
    }


def install_kicad_plugin_files(
    *,
    kicad_version: str | None = None,
    target_dir: Path | None = None,
    kicad_root: Path | None = None,
) -> list[Path]:
    """Install the KiCad ActionPlugin launcher into KiCad's `scripting/plugins/` directory."""
    targets = [target_dir] if target_dir is not None else detect_kicad_plugin_dirs(
        kicad_version, kicad_root=kicad_root
    )
    runtime_cfg = _resolve_current_runtime()
    icon_bytes = render_plugin_icon_png(32)

    installed: list[Path] = []
    for dest in targets:
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "__init__.py").write_text(_PLUGIN_INIT_PY, encoding="utf-8")
        (dest / "smartnote_action.py").write_text(_PLUGIN_ACTION_PY, encoding="utf-8")
        (dest / "smartnote_runtime.json").write_text(
            json.dumps(runtime_cfg, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        (dest / "icon.png").write_bytes(icon_bytes)
        installed.append(dest)
    return installed


def uninstall_kicad_plugin_files(
    *,
    kicad_version: str | None = None,
    target_dir: Path | None = None,
    kicad_root: Path | None = None,
) -> list[Path]:
    """Remove previously registered KiCad ActionPlugin launcher directories."""
    targets = [target_dir] if target_dir is not None else detect_kicad_plugin_dirs(
        kicad_version, kicad_root=kicad_root
    )
    removed: list[Path] = []
    for dest in targets:
        if dest.is_dir():
            shutil.rmtree(dest)
            removed.append(dest)
    return removed
