"""KiCad 9/10 ActionPlugin launcher packaged for KiCad PCM ("Install from File...") or CLI."""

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
            sys.stderr.write(f"[SmartNote] {title}: {message}\n")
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
                tail = "\n".join(lines[-10:]).strip()
            except OSError:
                pass
            if _is_chinese_ui_locale():
                msg = (
                    f"KiCad SmartNote 启动失败（退出码 {rc}）。\n\n"
                    f"请在终端运行 `python -m kicad_smartnote --doctor` 排查环境，"
                    f"或查看启动日志：\n{log_path}"
                )
            else:
                msg = (
                    f"KiCad SmartNote failed to start (exit code {rc}).\n\n"
                    f"Run `python -m kicad_smartnote --doctor` to diagnose, "
                    f"or check the launch log:\n{log_path}"
                )
            if tail:
                msg += f"\n\n--- Details ---\n{tail}"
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

    # 1. Prefer self-contained standalone executable bundled inside PCM packages (portable!)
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

    # 2. Launch via pythonw/python + `-m kicad_smartnote` or `main_py`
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
                "未找到有效的 KiCad SmartNote 运行环境（原 Python 虚拟环境可能已移动或删除）。\n\n"
                "请在终端重新运行以下命令刷新绑定：\n"
                "  python -m kicad_smartnote --install-plugin"
            )
        else:
            msg = (
                "KiCad SmartNote runtime not found (your Python/venv may have been moved or upgraded).\n\n"
                "Please re-register the plugin from your terminal:\n"
                "  python -m kicad_smartnote --install-plugin"
            )
        _show_kicad_error("KiCad SmartNote", msg)

    return None


if pcbnew is not None:  # pragma: no cover - runs inside KiCad 9/10 process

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
