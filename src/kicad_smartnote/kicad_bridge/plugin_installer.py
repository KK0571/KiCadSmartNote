"""Pure-stdlib KiCad ActionPlugin registration & cross-platform icon loader.

Design guarantees for universal `pip` / `pipx` / `uv tool` installations:
- Zero top-level Qt/PySide6 imports: `--install-plugin` and `--uninstall-plugin`
  run instantaneously using pre-rendered static PNG icons (`icon_32.png` / `icon_128.png`)
  even on headless Linux machines without Qt display libraries.
- Strips KiCad's embedded Python / Qt environment variables (`PYTHONNOUSERSITE`,
  `PYTHONHOME`, `PYTHONPATH`, `QT_PLUGIN_PATH`, etc.) before spawning the external
  companion so `pip install --user` and Linux Flatpak/AppImage installs never fail.
- Surfaces actionable `wx.MessageBox` error dialogs inside KiCad if the configured
  Python runtime is missing or exits immediately with a startup error.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

PLUGIN_FOLDER_NAME = "kicad_smartnote"

_PLUGIN_INIT_PY = '''"""KiCad 9/10 ActionPlugin entry point for KiCad SmartNote."""

from .smartnote_action import KiCadSmartNoteActionPlugin

KiCadSmartNoteActionPlugin().register()
'''

_PLUGIN_ACTION_PY = '''"""KiCad 9/10 ActionPlugin launcher registered via `kicad-smartnote --install-plugin` or PCM."""

from __future__ import annotations

import ctypes
import json
import locale
import os
import stat
import subprocess
import sys
import threading
import time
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


def _clean_subprocess_env() -> dict[str, str]:
    """Strip KiCad's embedded Python & Qt env vars so external runtimes load cleanly."""
    env = os.environ.copy()
    for var in (
        "PYTHONHOME",
        "PYTHONPATH",
        "PYTHONNOUSERSITE",
        "PYTHONUSERBASE",
        "PYTHONEXECUTABLE",
        "VIRTUAL_ENV",
        "QT_PLUGIN_PATH",
        "QT_QPA_PLATFORM_PLUGIN_PATH",
        "QML2_IMPORT_PATH",
    ):
        env.pop(var, None)
    if sys.platform.startswith("linux") and (env.get("APPIMAGE") or env.get("FLATPAK_ID")):
        env.pop("LD_LIBRARY_PATH", None)
    return env


def _launch_log_path() -> Path:
    return Path.home() / ".kicad_smartnote_launch.log"


def _show_kicad_error(title: str, message: str) -> None:
    """Display a user-visible error dialog inside KiCad (never fail silently!)."""
    try:
        import wx

        wx.CallAfter(wx.MessageBox, message, title, wx.OK | wx.ICON_ERROR)
    except Exception:
        try:
            sys.stderr.write(f"[SmartNote] {title}: {message}\\n")
        except Exception:
            pass


def _watch_early_exit(proc: subprocess.Popen, log_path: Path, stderr_fh: object) -> None:
    """Monitor a freshly spawned companion for ~1.8s; alert user if it crashes immediately."""
    try:
        deadline = time.monotonic() + 1.8
        rc = None
        while time.monotonic() < deadline:
            rc = proc.poll()
            if rc is not None:
                break
            time.sleep(0.15)
        try:
            stderr_fh.close()  # type: ignore[attr-defined]
        except Exception:
            pass
        if rc is not None and rc != 0:
            tail = ""
            try:
                lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
                tail = "\\n".join(lines[-10:]).strip()
            except OSError:
                pass
            if _is_chinese_ui_locale():
                msg = (
                    f"KiCad SmartNote 启动失败（退出码 {rc}）。\\n\\n"
                    f"请在终端运行 `python -m kicad_smartnote --doctor` 排查环境，"
                    f"或查看启动日志：\\n{log_path}"
                )
            else:
                msg = (
                    f"KiCad SmartNote failed to start (exit code {rc}).\\n\\n"
                    f"Run `python -m kicad_smartnote --doctor` to diagnose, "
                    f"or check the launch log:\\n{log_path}"
                )
            if tail:
                msg += f"\\n\\n--- Details ---\\n{tail}"
            _show_kicad_error("KiCad SmartNote", msg)
    except Exception:
        pass


def _spawn_with_diagnostics(
    cmd: list[str],
    *,
    cwd: str | None = None,
) -> subprocess.Popen:
    popen_kwargs: dict[str, object] = {"env": _clean_subprocess_env()}
    if cwd:
        popen_kwargs["cwd"] = cwd
    if sys.platform == "win32":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        popen_kwargs["start_new_session"] = True

    log_path = _launch_log_path()
    stderr_fh = None
    try:
        stderr_fh = open(log_path, "w", encoding="utf-8")
        popen_kwargs["stderr"] = stderr_fh
    except OSError:
        stderr_fh = None

    proc = subprocess.Popen(cmd, **popen_kwargs)  # type: ignore[arg-type]
    if stderr_fh is not None:
        t = threading.Thread(
            target=_watch_early_exit,
            args=(proc, log_path, stderr_fh),
            daemon=True,
        )
        t.start()
    return proc


def launch_smartnote_companion(
    schematic_path: Path | None = None,
    *,
    notify_on_missing: bool = False,
) -> subprocess.Popen | None:
    plugin_dir = Path(__file__).parent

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
        return _spawn_with_diagnostics(cmd, cwd=str(bundled_exe.parent))

    # 2. Launch via pythonw/python + `-m kicad_smartnote` (v0.5.0+ pip/pipx/uv installs)
    cfg = _load_runtime_config()
    python_exe = cfg.get("pythonw") or cfg.get("python") or ""
    module_name = cfg.get("module") or ""
    main_py = cfg.get("main_py") or ""
    if python_exe and Path(python_exe).is_file():
        if module_name:
            cmd = [str(python_exe), "-m", str(module_name)]
            if schematic_path is not None and schematic_path.is_file():
                cmd.extend(["--sch", str(schematic_path)])
            return _spawn_with_diagnostics(cmd)
        if main_py and Path(main_py).is_file():
            cmd = [str(python_exe), str(main_py)]
            if schematic_path is not None and schematic_path.is_file():
                cmd.extend(["--sch", str(schematic_path)])
            return _spawn_with_diagnostics(cmd)

    # 3. Fallback to installed `kicad-smartnote` CLI executable
    cli_exe = cfg.get("cli_exe") or ""
    if cli_exe and Path(cli_exe).is_file():
        cmd = [str(cli_exe)]
        if schematic_path is not None and schematic_path.is_file():
            cmd.extend(["--sch", str(schematic_path)])
        return _spawn_with_diagnostics(cmd)

    if notify_on_missing:
        if _is_chinese_ui_locale():
            msg = (
                "未找到有效的 KiCad SmartNote 运行环境（原 Python 虚拟环境可能已移动或删除）。\\n\\n"
                "请在终端重新运行以下命令刷新绑定：\\n"
                "  python -m kicad_smartnote --install-plugin"
            )
        else:
            msg = (
                "KiCad SmartNote runtime not found (your Python/venv may have been moved or upgraded).\\n\\n"
                "Please re-register the plugin from your terminal:\\n"
                "  python -m kicad_smartnote --install-plugin"
            )
        _show_kicad_error("KiCad SmartNote", msg)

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
            launch_smartnote_companion(sch_path, notify_on_missing=True)

else:

    class KiCadSmartNoteActionPlugin:  # Stub for non-KiCad unit testing
        def register(self) -> None:
            pass
'''


def _assets_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        for rel in (Path("kicad_smartnote") / "ui" / "assets", Path("ui") / "assets"):
            cand = Path(sys._MEIPASS) / rel
            if cand.is_dir():
                return cand
    return Path(__file__).resolve().parent.parent / "ui" / "assets"


def resolve_app_icon_path() -> Path | None:
    """Locate the bundled high-res `ui/assets/icon.png` asset (source, wheel, or PyInstaller)."""
    cand = _assets_dir() / "icon.png"
    return cand if cand.is_file() else None


def render_plugin_icon_png(size: int = 32) -> bytes:
    """Return a crisp `size x size` RGBA PNG icon for KiCad toolbar (32px) or PCM (128px).

    Uses pre-rendered static `icon_<size>.png` assets with zero Qt dependency when
    available, falling back to lazy PySide6 mipmap scaling only for custom sizes.
    """
    target = max(16, int(size))
    assets = _assets_dir()

    # 1. Pure-stdlib fast path: pre-rendered mipmap PNG assets (`icon_32.png`, `icon_128.png`)
    prebuilt = assets / f"icon_{target}.png"
    if prebuilt.is_file():
        return prebuilt.read_bytes()

    # 2. Lazy PySide6 fallback for custom sizes
    try:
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

        app = QGuiApplication.instance()
        if app is None:
            app = QGuiApplication([])

        icon_path = resolve_app_icon_path()
        if icon_path is not None:
            src_img = QImage(str(icon_path))
            if not src_img.isNull():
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
        pad = work * 0.025
        rect = QRectF(pad, pad, work - 2.0 * pad, work - 2.0 * pad)
        grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        grad.setColorAt(0.0, QColor("#2563eb"))
        grad.setColorAt(1.0, QColor("#1e3a8a"))
        painter.setBrush(grad)
        pen = QPen(QColor("#93c5fd"))
        pen.setWidthF(max(2.0, work * 0.032))
        painter.setPen(pen)
        painter.drawRoundedRect(rect, work * 0.16, work * 0.16)
        font = QFont("Segoe UI" if sys.platform == "win32" else "DejaVu Sans")
        font.setPixelSize(int(round(work * 0.56)))
        font.setWeight(QFont.Weight.Bold)
        painter.setFont(font)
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
    except Exception:
        fallback = resolve_app_icon_path()
        if fallback is not None:
            return fallback.read_bytes()
        raise


def _windows_documents_dir() -> Path:
    """Resolve the real Windows 'Documents' Known Folder (supports redirected D:/F:/OneDrive paths)."""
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


def _kicad_user_data_roots() -> list[Path]:
    """Return candidate KiCad user data roots (including Linux Flatpak when installed)."""
    if sys.platform == "win32":
        return [_windows_documents_dir() / "KiCad"]
    if sys.platform == "darwin":
        return [Path.home() / "Documents" / "KiCad"]

    roots: list[Path] = []
    xdg_data = os.environ.get("XDG_DATA_HOME")
    native_root = (Path(xdg_data) if xdg_data else (Path.home() / ".local" / "share")) / "kicad"
    roots.append(native_root)

    flatpak_root = Path.home() / ".var" / "app" / "org.kicad.KiCad" / "data" / "kicad"
    if flatpak_root.is_dir():
        roots.append(flatpak_root)
    return roots


def detect_kicad_plugin_dirs(
    kicad_version: str | None = None,
    *,
    kicad_root: Path | None = None,
) -> list[Path]:
    """Return KiCad `scripting/plugins/kicad_smartnote` target directories."""
    roots = [kicad_root] if kicad_root is not None else _kicad_user_data_roots()
    if kicad_version:
        return [r / kicad_version / "scripting" / "plugins" / PLUGIN_FOLDER_NAME for r in roots]

    found: list[Path] = []
    ver_re = re.compile(r"^\d+\.\d+$")
    for root in roots:
        if not root.is_dir():
            continue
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
        found.append(roots[0] / "9.0" / "scripting" / "plugins" / PLUGIN_FOLDER_NAME)
    return found


def _resolve_current_runtime() -> dict[str, str]:
    py_exe = Path(sys.executable).resolve()
    pyw_exe = py_exe
    if sys.platform == "win32":
        cand = py_exe.with_name("pythonw.exe")
        if cand.is_file():
            pyw_exe = cand
    main_py = Path(__file__).resolve().parent.parent / "main.py"
    cli_exe = shutil.which("kicad-smartnote-gui") or shutil.which("kicad-smartnote") or ""
    return {
        "python": str(py_exe),
        "pythonw": str(pyw_exe),
        "module": "kicad_smartnote",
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
    targets = (
        [target_dir]
        if target_dir is not None
        else detect_kicad_plugin_dirs(kicad_version, kicad_root=kicad_root)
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
    targets = (
        [target_dir]
        if target_dir is not None
        else detect_kicad_plugin_dirs(kicad_version, kicad_root=kicad_root)
    )
    removed: list[Path] = []
    for dest in targets:
        if dest.is_dir():
            shutil.rmtree(dest)
            removed.append(dest)
    return removed
