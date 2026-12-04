"""KiCad SmartNote — Windows 11 Plugin & Desktop Companion Entry Point.

Plugin & Companion Features:
1. Docked CAD Menu Bar on KiCad 9/10 Schematic Editor (`[ SmartNote ▾ ]`, `+ 添加`,
   `✎ 编辑`, `↻ 更新`) — auto-tracks the active KiCad schematic window.
2. Live KiCad Selection & Clipboard S-Expression Bridge:
   - `Alt+N` / Menu「添加 SmartNote」: create a card in Floating Editor and paste
     directly onto the live KiCad canvas (`Ctrl+V`, supports `Ctrl+Z` undo!).
   - `Alt+E` / Menu「编辑选中 SmartNote」: inspect the selected card in KiCad via
     clipboard S-expr (`Ctrl+C`), open its exact `tEXt` source in Floating Editor,
     and replace live on `Ctrl+Enter` / `Esc` / 「完成渲染」.
   - `Alt+U` / Menu「更新选中 SmartNote」: auto-save latest component edits (`Ctrl+S`),
     inspect the selected card, recalculate & re-render its 4x PNG, and replace live!
   - `Alt+R` / Menu「更新图纸全部 SmartNote」: batch recalculate all cards on disk.
3. `watchdog` background save monitor: auto-recalculates cards within <1 s after
   pressing `Ctrl+S` in KiCad.
4. Auto-discovery of the active `.kicad_sch` from KiCad 9/10 window title & config.
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wintypes
import faulthandler
import json
import logging
import os
import sys
import time
import traceback
import uuid as uuid_lib
from pathlib import Path
from typing import Callable

# Allow direct execution via `python src/main.py`, module import, or frozen PyInstaller exe
if getattr(sys, "frozen", False):
    _LOG_PATH = Path.home() / ".kicad_smartnote.log"
    _CRASH_LOG_PATH = Path.home() / ".kicad_smartnote_crash.log"
else:
    _SRC_DIR = Path(__file__).resolve().parent
    _REPO_ROOT = _SRC_DIR.parent
    if str(_SRC_DIR) not in sys.path:
        sys.path.insert(0, str(_SRC_DIR))
    _LOG_PATH = _REPO_ROOT / "smartnote_runtime.log"
    _CRASH_LOG_PATH = _REPO_ROOT / "smartnote_crash.log"

_CRASH_LOG_FILE = None


def _setup_crash_handlers(logger: logging.Logger) -> None:
    """Enable C-level faulthandler dump & unhandled Python exception logging."""
    global _CRASH_LOG_FILE
    try:
        if _CRASH_LOG_FILE is None:
            _CRASH_LOG_FILE = open(_CRASH_LOG_PATH, "a", encoding="utf-8")
            faulthandler.enable(file=_CRASH_LOG_FILE, all_threads=True)
    except Exception:
        pass

    def _excepthook(exc_type, exc_value, exc_tb) -> None:
        logger.critical(
            "Unhandled exception:\n%s",
            "".join(traceback.format_exception(exc_type, exc_value, exc_tb)),
        )
        sys.__excepthook__(exc_type, exc_value, exc_tb)

    sys.excepthook = _excepthook


def _setup_logging() -> logging.Logger:
    logger = logging.getLogger("smartnote")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    try:
        fh = logging.FileHandler(_LOG_PATH, encoding="utf-8")
        fh.setFormatter(fmt)
        logger.addHandler(fh)
    except OSError:
        pass
    if sys.stdout is not None:
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        logger.addHandler(sh)
    return logger


LOG = _setup_logging()
_setup_crash_handlers(LOG)

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, QTimer, QUrl, Qt, Signal  # noqa: E402
from PySide6.QtGui import QAction, QColor, QCursor, QDesktopServices, QFont, QIcon, QPainter, QPixmap  # noqa: E402
from PySide6.QtNetwork import QLocalServer, QLocalSocket  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QFileDialog,
    QInputDialog,
    QMenu,
    QSystemTrayIcon,
)

from kicad_bridge.clipboard_bridge import (  # noqa: E402
    WindowsClipboardBridge,
    _set_clipboard_text_sync,
    format_smartnote_for_clipboard,
)
from kicad_bridge.coord_mapper import (  # noqa: E402
    ViewportTransform,
    bring_kicad_schematic_to_front,
    find_kicad_schematic_windows,
    find_nearest_note_mm,
    find_note_at_mm,
    get_foreground_kicad_window,
    is_point_in_kicad_canvas,
    resolve_schematic_from_kicad_title,
)
from kicad_bridge.file_watcher import (  # noqa: E402
    RecalcSummary,
    SchematicWatcher,
    recalculate_schematic,
)
from kicad_bridge.markdown_sync import (  # noqa: E402
    MarkdownSyncResult,
    export_project_notes_markdown,
    export_schematic_notes_to_markdown,
    find_existing_note_markdown,
    infer_note_name,
    read_note_markdown,
    smartnotes_dir_for,
    write_note_markdown,
)
from hotkeys import (  # noqa: E402
    format_hotkey_suffix,
    get_hotkey,
    get_hotkeys,
    init_hotkeys,
    parse_hotkey_string,
    set_hotkeys,
)
from i18n import (  # noqa: E402
    get_default_new_card_template,
    get_language,
    get_language_pref,
    init_language,
    set_language,
    tr,
)
from kicad_bridge.sexpr_parser import DEFAULT_BG_MODE, SchematicDocument, normalize_bg_mode  # noqa: E402
from ui.card_renderer import CardRenderer  # noqa: E402
from ui.docked_menubar import (  # noqa: E402
    DockedKiCadMenuBar,
    build_bg_mode_submenu,
    build_help_submenu,
    build_language_submenu,
    retranslate_bg_mode_submenu,
    retranslate_help_submenu,
    retranslate_language_submenu,
)
from ui.floating_editor import EditorCommitPayload, FloatingEditorWindow  # noqa: E402
from ui.help_dialog import SmartNoteHelpDialog  # noqa: E402
from ui.hotkey_dialog import HotkeySettingsDialog  # noqa: E402

# Win32 constants for global hotkeys and low-level mouse double-click hook
WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_NOREPEAT = 0x4000
HOTKEY_NEW_NOTE = 1001
HOTKEY_EDIT_NOTE = 1002
HOTKEY_UPDATE_SELECTED = 1003
HOTKEY_RECALC_ALL = 1004

WH_MOUSE_LL = 14
WM_LBUTTONDOWN = 0x0201

SINGLETON_MUTEX_NAME = "Local\\KiCadSmartNoteCompanionSingleton"
SINGLETON_IPC_NAME = "KiCadSmartNoteCompanionIPC"


def _send_wake_to_running_instance(
    schematic_path: Path | None = None,
    *,
    server_name: str = SINGLETON_IPC_NAME,
    timeout_ms: int = 500,
) -> bool:
    """Wake an already-running SmartNote Companion via Qt LocalSocket IPC."""
    sock = QLocalSocket()
    sock.connectToServer(server_name)
    if not sock.waitForConnected(timeout_ms):
        return False
    try:
        payload = json.dumps(
            {"cmd": "wake", "sch": str(schematic_path) if schematic_path else ""},
            ensure_ascii=False,
        ).encode("utf-8")
        sock.write(payload)
        sock.flush()
        sock.waitForBytesWritten(timeout_ms)
        sock.waitForReadyRead(timeout_ms)
        return True
    except Exception:
        return False
    finally:
        sock.disconnectFromServer()

DEFAULT_NEW_CARD_TEMPLATE = r"""### 设计参数校验

> 在此编写说明或公式，输入 `{{` 或 `@` 自动补全当前原理图元件位号。

| 位号 | 参数值 | 封装 | 备注 |
| :--- | ---: | :---: | :--- |
| `R1` | {{ R1 }} | {{ R1.pkg }} | 示例行 |
"""


def _open_local_path(path: Path) -> bool:
    """Open a local file or directory in the OS default handler (Windows/Linux/macOS)."""
    if sys.platform == "win32":
        try:
            os.startfile(str(path))  # type: ignore[attr-defined]
            return True
        except OSError:
            return False
    return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve()))))


def _create_tray_icon() -> QIcon:
    """Create the SmartNote tray icon from bundled `ui/assets/icon.png` with programmatic fallback."""
    from kicad_bridge.plugin_installer import resolve_app_icon_path

    icon_path = resolve_app_icon_path()
    if icon_path is not None:
        icon = QIcon(str(icon_path))
        if not icon.isNull():
            return icon

    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setBrush(QColor("#1e3a8a"))
    painter.setPen(QColor("#93c5fd"))
    painter.drawRoundedRect(4, 4, 56, 56, 12, 12)
    painter.setPen(QColor("#ffffff"))
    font = QFont("Segoe UI", 24, QFont.Weight.Bold)
    painter.setFont(font)
    painter.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, "SN")
    painter.end()
    return QIcon(pix)


class WindowsHotkeyFilter(QAbstractNativeEventFilter):
    """Native Qt event filter capturing Win32 `WM_HOTKEY` messages cleanly."""

    def __init__(self, on_hotkey: callable) -> None:
        super().__init__()
        self._on_hotkey = on_hotkey
        self._registered_ids: list[int] = []

    def register(self, hotkey_id: int, modifiers: int, vk: int) -> bool:
        if sys.platform != "win32":
            return False
        user32 = ctypes.windll.user32
        user32.RegisterHotKey.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            wintypes.UINT,
            wintypes.UINT,
        ]
        user32.RegisterHotKey.restype = wintypes.BOOL
        ok = bool(user32.RegisterHotKey(None, hotkey_id, modifiers, vk))
        if ok:
            self._registered_ids.append(hotkey_id)
        return ok

    def unregister_all(self) -> None:
        if sys.platform != "win32":
            return
        user32 = ctypes.windll.user32
        user32.UnregisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.UnregisterHotKey.restype = wintypes.BOOL
        for hid in self._registered_ids:
            user32.UnregisterHotKey(None, hid)
        self._registered_ids.clear()

    def nativeEventFilter(self, event_type: bytes, message: int):  # type: ignore[override]
        if sys.platform == "win32" and event_type == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY:
                self._on_hotkey(int(msg.wParam))
                return True, 0
        return False, 0


class _MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class KiCadDoubleClickHook(QObject):
    """Non-blocking Win32 WH_MOUSE_LL detector for double-clicks inside KiCad eeschema canvas."""

    doubleClicked = Signal(int, int)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._hook_handle: int | None = None
        self._hook_proc = None
        self._last_click_time: float = 0.0
        self._last_click_pos: tuple[int, int] = (0, 0)
        self._pending_dblclick: tuple[int, int] | None = None
        self._dbl_time_sec: float = (
            ctypes.windll.user32.GetDoubleClickTime() / 1000.0
            if sys.platform == "win32"
            else 0.4
        )
        # Poll pending double-click coordinates safely on Qt's main event loop
        # rather than allocating Qt objects re-entrantly inside WH_MOUSE_LL!
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(30)
        self._poll_timer.timeout.connect(self._drain_pending_dblclick)

    def start(self) -> bool:
        if sys.platform != "win32" or self._hook_handle is not None:
            return False

        HOOKPROC = ctypes.WINFUNCTYPE(
            ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM
        )
        user32 = ctypes.windll.user32
        user32.SetWindowsHookExW.argtypes = [
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        user32.SetWindowsHookExW.restype = ctypes.c_void_p
        user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
        user32.UnhookWindowsHookEx.restype = wintypes.BOOL
        user32.CallNextHookEx.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        user32.CallNextHookEx.restype = ctypes.c_ssize_t

        def _low_level_mouse_proc(n_code: int, w_param: int, l_param: int) -> int:
            if n_code >= 0 and w_param == WM_LBUTTONDOWN:
                info = _MSLLHOOKSTRUCT.from_address(l_param)
                x, y = int(info.pt.x), int(info.pt.y)
                now = time.monotonic()
                dt = now - self._last_click_time
                dx = abs(x - self._last_click_pos[0])
                dy = abs(y - self._last_click_pos[1])
                self._last_click_time = now
                self._last_click_pos = (x, y)
                if dt <= self._dbl_time_sec and dx <= 6 and dy <= 6:
                    self._last_click_time = 0.0
                    self._pending_dblclick = (x, y)
            return user32.CallNextHookEx(None, n_code, w_param, l_param)

        self._hook_proc = HOOKPROC(_low_level_mouse_proc)
        handle = user32.SetWindowsHookExW(WH_MOUSE_LL, self._hook_proc, None, 0)
        if not handle:
            self._hook_proc = None
            return False
        self._hook_handle = int(handle)
        self._poll_timer.start()
        return True

    def _drain_pending_dblclick(self) -> None:
        pt = self._pending_dblclick
        if pt is not None:
            self._pending_dblclick = None
            self._check_and_emit(pt[0], pt[1])

    def _check_and_emit(self, x: int, y: int) -> None:
        if is_point_in_kicad_canvas(x, y) is not None:
            self.doubleClicked.emit(x, y)

    def stop(self) -> None:
        self._poll_timer.stop()
        self._pending_dblclick = None
        if sys.platform == "win32" and self._hook_handle is not None:
            user32 = ctypes.windll.user32
            user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
            user32.UnhookWindowsHookEx.restype = wintypes.BOOL
            user32.UnhookWindowsHookEx(ctypes.c_void_p(self._hook_handle))
            self._hook_handle = None
            self._hook_proc = None


class SmartNoteCompanion(QObject):
    """Main desktop plugin companion coordinating Renderer, Editor, Docked Menu, Clipboard & Watcher."""

    def __init__(
        self,
        app: QApplication,
        schematic_path: Path | None = None,
        *,
        enable_tray: bool = True,
        enable_dock_bar: bool = True,
        enable_hotkeys: bool = True,
        enable_double_click: bool = False,
        enable_ipc_server: bool = True,
        on_release_singleton: Callable[[], None] | None = None,
    ) -> None:
        super().__init__()
        self._app = app
        self._schematic_path: Path | None = schematic_path.resolve() if schematic_path else None
        self._clipboard_bridge = WindowsClipboardBridge()
        self._on_release_singleton = on_release_singleton
        self._shutting_down: bool = False
        self._ipc_server: QLocalServer | None = None

        # Track whether the current editor session should live-paste back into KiCad
        self._edit_target_hwnd: int = 0
        self._edit_replace_selected: bool = False
        self._edit_is_new_paste: bool = False
        self._last_rendered_paste: dict[str, object] | None = None
        self._pending_md_overrides: dict[str, MarkdownSyncResult] = {}
        self._default_bg_mode: str = DEFAULT_BG_MODE
        self._tray_bg_actions: dict[str, QAction] = {}
        self._tray_lang_actions: dict[str, QAction] = {}
        init_language()
        init_hotkeys()

        self._renderer = CardRenderer(dpr=4.0)
        self._renderer.render(
            "### Warmup\n$$H(j\\omega)=\\frac{1}{1+j\\omega RC}$$\n| A | B |\n|---|---|\n| 1 | 2 |",
            status_text="",
        )

        self._editor: FloatingEditorWindow | None = None
        self._help_dialog: SmartNoteHelpDialog | None = None
        self._hotkey_dialog: HotkeySettingsDialog | None = None
        self._watcher: SchematicWatcher | None = None
        self._tray: QSystemTrayIcon | None = None
        self._dock_bar: DockedKiCadMenuBar | None = None
        self._hotkey_filter: WindowsHotkeyFilter | None = None
        self._dblclick_hook: KiCadDoubleClickHook | None = None

        if enable_tray:
            self._setup_tray()

        if enable_dock_bar:
            self._setup_dock_bar()

        if self._schematic_path is not None:
            self.set_schematic(self._schematic_path)
        else:
            # Try auto-discovering currently open KiCad 9 schematic on startup
            self._try_auto_bind_active_kicad()

        if enable_hotkeys:
            self._setup_hotkeys()

        if enable_double_click:
            self._dblclick_hook = KiCadDoubleClickHook(self)
            self._dblclick_hook.doubleClicked.connect(self._on_kicad_double_click)
            self._dblclick_hook.start()

        if enable_ipc_server:
            self._setup_ipc_server()

        if enable_dock_bar:
            QTimer.singleShot(250, self._focus_schematic_on_launch)

    def _setup_ipc_server(self) -> None:
        try:
            QLocalServer.removeServer(SINGLETON_IPC_NAME)
            server = QLocalServer(self)
            if server.listen(SINGLETON_IPC_NAME):
                server.newConnection.connect(self._on_ipc_connection)
                self._ipc_server = server
            else:
                LOG.warning("IPC wake server failed to listen: %s", server.errorString())
        except Exception:
            LOG.warning("Failed to start IPC wake server:\n%s", traceback.format_exc())

    def _on_ipc_connection(self) -> None:
        if self._ipc_server is None:
            return
        while self._ipc_server.hasPendingConnections():
            sock = self._ipc_server.nextPendingConnection()
            if sock is None:
                continue
            try:
                if sock.bytesAvailable() > 0 or sock.waitForReadyRead(300):
                    raw = bytes(sock.readAll()).decode("utf-8", errors="ignore").strip()
                else:
                    raw = ""
                sock.write(b"OK\n")
                sock.flush()
                sock.waitForBytesWritten(200)
            except Exception:
                raw = ""
            finally:
                sock.disconnectFromServer()
                sock.deleteLater()

            sch_arg: Path | None = None
            if raw:
                try:
                    msg = json.loads(raw)
                    if isinstance(msg, dict) and msg.get("sch"):
                        cand = Path(str(msg["sch"]))
                        if cand.is_file():
                            sch_arg = cand
                except Exception:
                    pass
            self.wake_up(sch_arg)

    def _focus_schematic_on_launch(self) -> None:
        if self._shutting_down:
            return
        if self._dock_bar is not None:
            self._dock_bar.set_dock_enabled(True)
        win = bring_kicad_schematic_to_front()
        if win is not None and self._schematic_path is None:
            self._try_auto_bind_active_kicad(win.title, silent=True)

    def wake_up(self, schematic_path: Path | None = None) -> None:
        """Called when the user clicks the KiCad SN icon while SmartNote is already running."""
        LOG.info("Received wake_up request (sch=%s)", schematic_path)
        if schematic_path is not None and schematic_path.is_file():
            if schematic_path.resolve() != self._schematic_path:
                self.set_schematic(schematic_path, silent=True)
        if self._tray is not None:
            self._act_dock.blockSignals(True)
            self._act_dock.setChecked(True)
            self._act_dock.blockSignals(False)
        if self._dock_bar is not None:
            self._dock_bar.set_dock_enabled(True)
        win = bring_kicad_schematic_to_front()
        if win is not None and self._dock_bar is not None:
            QTimer.singleShot(100, self._dock_bar._sync_to_kicad_window)
        hk_parts = [
            p
            for p in (
                get_hotkey("new_note"),
                get_hotkey("edit_note"),
                get_hotkey("update_selected"),
            )
            if p
        ]
        summary = " / ".join(hk_parts) if hk_parts else "SmartNote"
        self._notify(
            tr("notify.wake_title"),
            tr("notify.wake_msg", summary=summary),
        )

    def _ensure_editor(self) -> FloatingEditorWindow:
        if self._editor is None:
            editor = FloatingEditorWindow()
            editor.commitRequested.connect(self._on_editor_commit)
            editor.visibilityChanged.connect(self._on_editor_visibility_changed)
            editor.bgModeChanged.connect(self._on_bg_mode_changed)

            bar = editor.menu_bar
            bar.addRequested.connect(self.open_new_note)
            bar.editSelectedRequested.connect(self.open_edit_note)
            bar.updateSelectedRequested.connect(self.update_selected_note)
            bar.updateAllRequested.connect(lambda: self.recalc_now(force=True))
            bar.pasteLatestRequested.connect(self.paste_latest_note)
            bar.openNotesDirRequested.connect(self.open_smartnotes_dir)
            bar.exportNotesRequested.connect(self.export_project_notes)
            bar.openTemplatesRequested.connect(self.open_help_templates)
            bar.openSyntaxHelpRequested.connect(self.open_help_syntax)
            bar.hotkeySettingsRequested.connect(self.open_hotkey_settings)
            bar.selectSchematicRequested.connect(self.choose_schematic_dialog)
            bar.watchToggled.connect(self._on_watch_toggled)
            bar.bgModeChanged.connect(self._on_bg_mode_changed)
            bar.languageChanged.connect(self._on_language_changed)
            bar.quitRequested.connect(self.shutdown)
            if self._schematic_path is not None:
                bar.set_schematic_label(self._schematic_path.name)
            if self._tray is not None:
                bar.set_watch_checked(self._act_watch.isChecked())
            bar.set_bg_mode_checked(self._default_bg_mode)
            bar.set_language_checked(get_language_pref())

            self._editor = editor
        return self._editor

    def _on_language_changed(self, pref: str) -> None:
        set_language(pref, persist=True)
        resolved_pref = get_language_pref()
        for lang_pref, act in self._tray_lang_actions.items():
            act.blockSignals(True)
            act.setChecked(lang_pref == resolved_pref)
            act.blockSignals(False)
        if self._tray is not None:
            self._retranslate_tray()
        if self._dock_bar is not None:
            self._dock_bar.retranslate_ui()
        if self._editor is not None:
            self._editor.apply_locale()
        if self._help_dialog is not None:
            self._help_dialog.retranslate_ui()
        if self._hotkey_dialog is not None:
            self._hotkey_dialog.retranslate_ui()

    def _ensure_hotkey_dialog(self) -> HotkeySettingsDialog:
        if self._hotkey_dialog is None:
            dlg = HotkeySettingsDialog()
            dlg.hotkeysSaved.connect(self._on_hotkeys_saved)
            self._hotkey_dialog = dlg
        return self._hotkey_dialog

    def open_hotkey_settings(self) -> None:
        self._ensure_hotkey_dialog().open_dialog()

    def _on_hotkeys_saved(self, bindings: dict[str, str]) -> None:
        set_hotkeys(bindings, persist=True)
        failed = self._register_configured_hotkeys()
        if self._tray is not None:
            self._retranslate_tray()
        if self._dock_bar is not None:
            self._dock_bar.retranslate_ui()
        if self._editor is not None:
            self._editor.menu_bar.retranslate_ui()
        if failed:
            self._notify(
                tr("notify.hotkeys_conflict_title"),
                tr("notify.hotkeys_conflict_msg", failed=", ".join(failed)),
            )
        else:
            self._notify(tr("notify.hotkeys_saved_title"), tr("notify.hotkeys_saved_msg"))

    def _ensure_help_dialog(self) -> SmartNoteHelpDialog:
        if self._help_dialog is None:
            dlg = SmartNoteHelpDialog()
            dlg.insertTextRequested.connect(self._on_help_insert_text)
            dlg.newCardRequested.connect(self._on_help_new_card)
            self._help_dialog = dlg
        return self._help_dialog

    def open_help_templates(self) -> None:
        self._ensure_help_dialog().open_tab(0)

    def open_help_syntax(self) -> None:
        self._ensure_help_dialog().open_tab(1)

    def _on_help_insert_text(self, text: str) -> None:
        if self._editor is not None and self._editor.is_editing:
            self._editor.insert_text(text)
            self._editor.raise_()
            self._editor.activateWindow()
        else:
            self._on_help_new_card("", text)

    def _on_help_new_card(self, name: str, source: str) -> None:
        if not self._ensure_schematic_bound():
            return
        assert self._schematic_path is not None
        hwnd = self._active_kicad_hwnd()
        if hwnd:
            self._clipboard_bridge.trigger_kicad_save(hwnd, wait_sec=0.15)
        doc = SchematicDocument.load(self._schematic_path)
        comps = doc.get_components(recursive=True)
        cursor = QCursor.pos()
        x_mm, y_mm = 150.0, 120.0
        win = is_point_in_kicad_canvas(cursor.x(), cursor.y())
        if win is not None:
            x_mm, y_mm = ViewportTransform.fit_sheet(win).screen_to_mm(cursor.x(), cursor.y())

        self._edit_target_hwnd = hwnd
        self._edit_replace_selected = False
        self._edit_is_new_paste = bool(hwnd)
        self._ensure_editor().open_note(
            note_id=str(uuid_lib.uuid4()),
            name=name,
            source=source,
            components=comps,
            x_mm=x_mm,
            y_mm=y_mm,
            theme="light",
            bg_mode=self._default_bg_mode,
            screen_pos=(cursor.x(), cursor.y()),
        )

    def export_project_notes(self) -> None:
        """Aggregate all SmartNote cards across the KiCad project into one root `.md` file."""
        if not self._ensure_schematic_bound():
            return
        assert self._schematic_path is not None
        hwnd = self._active_kicad_hwnd()
        if hwnd:
            self._clipboard_bridge.trigger_kicad_save(
                hwnd, wait_sec=0.25, schematic_path=self._schematic_path
            )
        try:
            res = export_project_notes_markdown(
                self._schematic_path,
                lang=get_language(),
            )
            LOG.info(
                "Exported project notes: %d note(s) from %d schematic(s) -> %s",
                res.note_count,
                res.schematic_count,
                res.output_path,
            )
            if res.note_count > 0:
                self._notify(
                    tr("notify.export_ok_title"),
                    tr(
                        "notify.export_ok_msg",
                        sheets=res.schematic_count,
                        notes=res.note_count,
                        filename=res.output_path.name,
                    ),
                )
            else:
                self._notify(
                    tr("notify.export_empty_title"),
                    tr(
                        "notify.export_empty_msg",
                        sheets=res.schematic_count,
                        filename=res.output_path.name,
                    ),
                )
            if not _open_local_path(res.output_path):
                _open_local_path(res.project_root)
        except Exception as exc:
            LOG.error("Failed to export project notes:\n%s", traceback.format_exc())
            self._notify(tr("notify.export_fail_title"), str(exc))

    def _on_bg_mode_changed(self, bg_mode: str) -> None:
        resolved = normalize_bg_mode(bg_mode)
        self._default_bg_mode = resolved
        for mode, act in self._tray_bg_actions.items():
            act.blockSignals(True)
            act.setChecked(mode == resolved)
            act.blockSignals(False)
        if self._dock_bar is not None:
            self._dock_bar.set_bg_mode_checked(resolved)
        if self._editor is not None:
            self._editor.set_bg_mode(resolved)

    def _on_editor_visibility_changed(self, visible: bool) -> None:
        if self._dock_bar is not None:
            self._dock_bar.set_suspended(visible)

    def _active_kicad_hwnd(self) -> int:
        fg = get_foreground_kicad_window()
        if fg is not None:
            return fg.hwnd
        if self._dock_bar is not None and self._dock_bar.last_kicad_hwnd:
            return self._dock_bar.last_kicad_hwnd
        return 0

    def _try_auto_bind_active_kicad(self, title: str | None = None, *, silent: bool = False) -> bool:
        resolved_title = title
        if not resolved_title:
            win = get_foreground_kicad_window()
            if win is not None:
                resolved_title = win.title
            elif self._dock_bar is not None and self._dock_bar.last_kicad_title:
                resolved_title = self._dock_bar.last_kicad_title
            else:
                # When launched from a desktop script (.bat), Explorer/cmd is foreground —
                # fall back to enumerating any visible KiCad Schematic Editor window.
                open_wins = find_kicad_schematic_windows()
                if open_wins:
                    resolved_title = open_wins[0].title
        if not resolved_title:
            return False

        resolved = resolve_schematic_from_kicad_title(resolved_title)
        if resolved is not None:
            if resolved != self._schematic_path:
                self.set_schematic(resolved, silent=silent)
            return True
        return False

    def _ensure_schematic_bound(self) -> bool:
        # Always prefer the currently active KiCad schematic/sub-sheet automatically
        # so the user never needs to pick a file manually when clicking "+ 添加".
        if self._try_auto_bind_active_kicad(silent=True):
            return True
        if self._schematic_path is not None and self._schematic_path.is_file():
            return True
        self.choose_schematic_dialog()
        return self._schematic_path is not None and self._schematic_path.is_file()

    def _setup_dock_bar(self) -> None:
        bar = DockedKiCadMenuBar()
        bar.addRequested.connect(self.open_new_note)
        bar.editSelectedRequested.connect(self.open_edit_note)
        bar.updateSelectedRequested.connect(self.update_selected_note)
        bar.updateAllRequested.connect(lambda: self.recalc_now(force=True))
        bar.pasteLatestRequested.connect(self.paste_latest_note)
        bar.openNotesDirRequested.connect(self.open_smartnotes_dir)
        bar.exportNotesRequested.connect(self.export_project_notes)
        bar.openTemplatesRequested.connect(self.open_help_templates)
        bar.openSyntaxHelpRequested.connect(self.open_help_syntax)
        bar.hotkeySettingsRequested.connect(self.open_hotkey_settings)
        bar.selectSchematicRequested.connect(self.choose_schematic_dialog)
        bar.watchToggled.connect(self._on_watch_toggled)
        bar.bgModeChanged.connect(self._on_bg_mode_changed)
        bar.languageChanged.connect(self._on_language_changed)
        bar.quitRequested.connect(self.shutdown)
        bar.kicadTitleChanged.connect(
            lambda title: self._try_auto_bind_active_kicad(title, silent=True)
        )
        bar.start_tracking()
        self._dock_bar = bar

    def _setup_tray(self) -> None:
        tray = QSystemTrayIcon(_create_tray_icon(), self)
        tray.setToolTip("KiCad SmartNote")

        menu = QMenu()
        self._act_status = QAction("", menu)
        self._act_status.setEnabled(False)
        menu.addAction(self._act_status)
        menu.addSeparator()

        self._act_open = QAction("", menu)
        self._act_open.triggered.connect(self.choose_schematic_dialog)
        menu.addAction(self._act_open)

        self._act_new = QAction("", menu)
        self._act_new.triggered.connect(self.open_new_note)
        menu.addAction(self._act_new)

        self._act_edit = QAction("", menu)
        self._act_edit.triggered.connect(self.open_edit_note)
        menu.addAction(self._act_edit)

        self._act_upd_sel = QAction("", menu)
        self._act_upd_sel.triggered.connect(self.update_selected_note)
        menu.addAction(self._act_upd_sel)

        self._act_recalc = QAction("", menu)
        self._act_recalc.triggered.connect(lambda: self.recalc_now(force=True))
        menu.addAction(self._act_recalc)

        self._act_paste = QAction("", menu)
        self._act_paste.triggered.connect(self.paste_latest_note)
        menu.addAction(self._act_paste)

        self._act_notes_dir = QAction("", menu)
        self._act_notes_dir.triggered.connect(self.open_smartnotes_dir)
        menu.addAction(self._act_notes_dir)

        self._act_export_notes = QAction("", menu)
        self._act_export_notes.triggered.connect(self.export_project_notes)
        menu.addAction(self._act_export_notes)

        menu.addSeparator()
        self._act_dock = QAction("", menu)
        self._act_dock.setCheckable(True)
        self._act_dock.setChecked(True)
        self._act_dock.toggled.connect(self._on_dock_toggled)
        menu.addAction(self._act_dock)

        self._act_watch = QAction("", menu)
        self._act_watch.setCheckable(True)
        self._act_watch.setChecked(True)
        self._act_watch.toggled.connect(self._on_watch_toggled)
        menu.addAction(self._act_watch)

        self._tray_bg_actions = build_bg_mode_submenu(
            menu, self._on_bg_mode_changed, initial_mode=self._default_bg_mode
        )
        self._tray_lang_actions = build_language_submenu(
            menu, self._on_language_changed, initial_pref=get_language_pref()
        )

        self._act_hotkeys = QAction("", menu)
        self._act_hotkeys.triggered.connect(self.open_hotkey_settings)
        menu.addAction(self._act_hotkeys)

        self._tray_help_submenu, self._tray_act_help_tpl, self._tray_act_help_syn = (
            build_help_submenu(menu, self.open_help_templates, self.open_help_syntax)
        )

        menu.addSeparator()
        self._act_quit = QAction("", menu)
        self._act_quit.triggered.connect(self.shutdown)
        menu.addAction(self._act_quit)

        tray.setContextMenu(menu)
        self._tray = tray
        self._retranslate_tray()
        tray.show()

    def _retranslate_tray(self) -> None:
        if self._tray is None:
            return
        if self._schematic_path is not None:
            self._act_status.setText(tr("tray.watching", name=self._schematic_path.name))
        else:
            self._act_status.setText(tr("tray.unbound"))
        self._act_open.setText(tr("tray.select_sch"))
        self._act_new.setText(tr("tray.add_note", hk=format_hotkey_suffix("new_note")))
        self._act_edit.setText(tr("tray.edit_selected", hk=format_hotkey_suffix("edit_note")))
        self._act_upd_sel.setText(
            tr("tray.update_selected", hk=format_hotkey_suffix("update_selected"))
        )
        self._act_recalc.setText(tr("tray.update_all", hk=format_hotkey_suffix("recalc_all")))
        self._act_paste.setText(tr("tray.paste_latest"))
        self._act_notes_dir.setText(tr("tray.open_notes_dir"))
        self._act_export_notes.setText(tr("tray.export_notes"))
        self._act_dock.setText(tr("tray.show_dock"))
        self._act_watch.setText(tr("tray.auto_watch"))
        self._act_hotkeys.setText(tr("tray.hotkey_settings"))
        self._act_quit.setText(tr("tray.quit"))
        retranslate_bg_mode_submenu(self._tray_bg_actions)
        retranslate_language_submenu(self._tray_lang_actions)
        retranslate_help_submenu(
            self._tray_help_submenu, self._tray_act_help_tpl, self._tray_act_help_syn
        )

    def _setup_hotkeys(self) -> None:
        hf = WindowsHotkeyFilter(self._on_hotkey)
        self._app.installNativeEventFilter(hf)
        self._hotkey_filter = hf
        failed = self._register_configured_hotkeys()
        if failed:
            LOG.warning("Some global hotkeys could not be registered: %s", failed)

    def _register_configured_hotkeys(self) -> list[str]:
        if self._hotkey_filter is None:
            return []
        self._hotkey_filter.unregister_all()
        action_ids = (
            ("new_note", HOTKEY_NEW_NOTE),
            ("edit_note", HOTKEY_EDIT_NOTE),
            ("update_selected", HOTKEY_UPDATE_SELECTED),
            ("recalc_all", HOTKEY_RECALC_ALL),
        )
        bindings = get_hotkeys()
        failed: list[str] = []
        for action, hid in action_ids:
            combo = bindings.get(action, "")
            if not combo:
                continue
            parsed = parse_hotkey_string(combo)
            if parsed is None:
                failed.append(combo)
                continue
            mods, vk = parsed
            if not self._hotkey_filter.register(hid, mods, vk):
                failed.append(combo)
        return failed

    def _on_hotkey(self, hotkey_id: int) -> None:
        LOG.info("Global hotkey triggered: id=%d", hotkey_id)
        if hotkey_id == HOTKEY_NEW_NOTE:
            self.open_new_note()
        elif hotkey_id == HOTKEY_EDIT_NOTE:
            self.open_edit_note()
        elif hotkey_id == HOTKEY_UPDATE_SELECTED:
            self.update_selected_note()
        elif hotkey_id == HOTKEY_RECALC_ALL:
            self.recalc_now(force=True)

    def _notify(self, title: str, message: str) -> None:
        LOG.info("%s: %s", title, message)
        if self._tray is not None:
            self._tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 3500)

    def set_schematic(self, path: Path | str, *, silent: bool = False) -> None:
        resolved = Path(path).resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"Schematic file not found: {resolved}")
        self._schematic_path = resolved

        if self._watcher is None:
            self._watcher = SchematicWatcher(resolved, self._renderer, parent=self)
            self._watcher.recalculated.connect(self._on_watcher_recalculated)
            self._watcher.markdownSynced.connect(self._on_markdown_synced)
            self._watcher.errorOccurred.connect(lambda err: self._notify(tr("notify.recalc_error_title"), err))
            self._watcher.start()
        else:
            self._watcher.set_schematic(resolved)

        # Ensure any existing SmartNotes in this schematic have `.md` mirrors in `<project>/smartnotes/`
        self._export_project_markdowns_quietly()

        if self._tray is not None:
            self._act_status.setText(tr("tray.watching", name=resolved.name))
            self._tray.setToolTip(f"KiCad SmartNote — {resolved.name}")
        if self._dock_bar is not None:
            self._dock_bar.set_schematic_label(resolved.name)
        if self._editor is not None:
            self._editor.menu_bar.set_schematic_label(resolved.name)
        if not silent:
            self._notify(tr("notify.bound_title"), tr("notify.bound_msg", name=resolved.name))
        else:
            print(f"[SmartNote] Auto-bound active schematic: {resolved.name}", flush=True)

    def choose_schematic_dialog(self) -> None:
        start_dir = str(self._schematic_path.parent) if self._schematic_path else ""
        selected, _ = QFileDialog.getOpenFileName(
            None,
            tr("dialog.select_sch_title"),
            start_dir,
            tr("dialog.select_sch_filter"),
        )
        if selected:
            self.set_schematic(selected)

    def _on_dock_toggled(self, checked: bool) -> None:
        if self._dock_bar is not None:
            self._dock_bar.set_dock_enabled(checked)

    def _on_watch_toggled(self, checked: bool) -> None:
        if self._tray is not None:
            self._act_watch.blockSignals(True)
            self._act_watch.setChecked(checked)
            self._act_watch.blockSignals(False)
        if self._dock_bar is not None:
            self._dock_bar.set_watch_checked(checked)
        if self._editor is not None:
            self._editor.menu_bar.set_watch_checked(checked)
        if self._watcher is None:
            return
        if checked:
            self._watcher.start()
        else:
            self._watcher.stop()

    def _on_watcher_recalculated(self, summary: RecalcSummary) -> None:
        if not summary.wrote_file:
            return
        # Keep `_last_rendered_paste` synchronized with the freshly recalculated card on disk
        # so clicking "📋 粘贴" after Ctrl+S always pastes the latest calculated parameters.
        try:
            if summary.updated_note_ids and self._schematic_path and self._schematic_path.is_file():
                doc = SchematicDocument.load(self._schematic_path)
                fresh = doc.get_smartnote(summary.updated_note_ids[-1])
                if fresh is not None:
                    self._last_rendered_paste = {
                        "note_uuid": fresh.canonical_id,
                        "name": fresh.meta.name,
                        "source": fresh.meta.source,
                        "theme": fresh.meta.theme,
                        "bg_mode": fresh.meta.bg_mode,
                        "transparent_bg": fresh.meta.bg_mode == "transparent",
                        "x": fresh.x,
                        "y": fresh.y,
                        "scale": fresh.scale,
                        "png_bytes": fresh.png_bytes,
                    }
        except Exception:
            LOG.warning("Failed to refresh _last_rendered_paste after watchdog recalc")

        changes_desc = ", ".join(
            f"{ref}: {old}→{new}" for ref, (old, new) in summary.changed_refs.items()
        )
        detail = f" ({changes_desc})" if changes_desc else ""
        self._notify(
            tr("notify.auto_recalc_title"),
            tr(
                "notify.auto_recalc_msg",
                count=len(summary.updated_note_ids),
                detail=detail,
                elapsed=summary.elapsed_ms,
            ),
        )

    def _export_project_markdowns_quietly(self) -> None:
        if self._schematic_path is None or not self._schematic_path.is_file():
            return
        try:
            written = export_schematic_notes_to_markdown(
                self._schematic_path, overwrite_existing=False
            )
            if self._watcher is not None:
                for md_path in written:
                    self._watcher.mark_md_self_write(md_path)
            if written:
                LOG.info(
                    "Exported %d SmartNote markdown file(s) under %s",
                    len(written),
                    smartnotes_dir_for(self._schematic_path),
                )
        except Exception:
            LOG.warning("Failed to export project markdown mirrors:\n%s", traceback.format_exc())

    def _save_note_markdown_quietly(
        self,
        note_id: str,
        source: str,
        name: str = "",
        theme: str = "light",
        bg_mode: str | None = None,
        transparent_bg: bool | None = None,
    ) -> Path | None:
        if self._schematic_path is None:
            return None
        try:
            md_path, did_write = write_note_markdown(
                self._schematic_path,
                note_id=note_id,
                source=source,
                name=name,
                theme=theme,
                bg_mode=bg_mode,
                transparent_bg=transparent_bg,
            )
            if self._watcher is not None:
                self._watcher.mark_md_self_write(md_path)
            self._pending_md_overrides.pop(note_id, None)
            if did_write:
                LOG.info("Saved SmartNote markdown source -> %s", md_path)
            return md_path
        except Exception:
            LOG.warning("Failed to save SmartNote markdown source:\n%s", traceback.format_exc())
            return None

    def open_smartnotes_dir(self) -> None:
        """Open `<kicad_project_dir>/smartnotes/` in Windows Explorer (exporting missing `.md` files first)."""
        if not self._ensure_schematic_bound():
            return
        assert self._schematic_path is not None
        notes_dir = smartnotes_dir_for(self._schematic_path)
        notes_dir.mkdir(parents=True, exist_ok=True)
        self._export_project_markdowns_quietly()
        try:
            _open_local_path(notes_dir)
            LOG.info("Opened smartnotes directory: %s", notes_dir)
        except OSError as exc:
            self._notify(tr("notify.open_dir_error_title"), f"{notes_dir}\n{exc}")

    def _resolve_latest_md_fields(
        self,
        note_id: str,
        *,
        fallback_source: str,
        fallback_name: str,
        fallback_theme: str,
        fallback_bg_mode: str = DEFAULT_BG_MODE,
        consume_override: bool = False,
    ) -> tuple[str, str, str, str]:
        """Return `(source, name, theme, bg_mode)`, preferring external `.md` edits if present."""
        md_override = (
            self._pending_md_overrides.pop(note_id, None)
            if consume_override
            else self._pending_md_overrides.get(note_id)
        )
        if md_override is not None:
            return (
                md_override.source,
                md_override.name or fallback_name,
                md_override.theme,
                normalize_bg_mode(md_override.bg_mode, md_override.transparent_bg),
            )
        if self._schematic_path is not None:
            disk_md = find_existing_note_markdown(self._schematic_path, note_id)
            if disk_md is not None and disk_md.is_file():
                try:
                    parsed_md = read_note_markdown(
                        disk_md, fallback_schematic=self._schematic_path.name
                    )
                    if parsed_md.source.strip():
                        return (
                            parsed_md.source,
                            parsed_md.name or fallback_name,
                            parsed_md.theme,
                            normalize_bg_mode(parsed_md.bg_mode, parsed_md.transparent_bg),
                        )
                except OSError:
                    pass
        return fallback_source, fallback_name, fallback_theme, normalize_bg_mode(fallback_bg_mode)

    def _on_markdown_synced(self, result: MarkdownSyncResult) -> None:
        """Handle external `.md` edit reverse-synced by `SchematicWatcher`."""
        if not result.updated:
            return
        self._pending_md_overrides[result.note_id] = result
        resolved_bg = normalize_bg_mode(result.bg_mode, result.transparent_bg)
        self._last_rendered_paste = {
            "note_uuid": result.note_id,
            "name": result.name,
            "source": result.source,
            "theme": result.theme,
            "bg_mode": resolved_bg,
            "transparent_bg": resolved_bg == "transparent",
            "x": result.x,
            "y": result.y,
            "scale": result.scale,
            "png_bytes": result.png_bytes,
        }
        status_note = "Synced" if not result.errors else ", ".join(result.errors)
        if result.wrote_schematic:
            self._notify(
                tr("notify.md_synced_title"),
                tr(
                    "notify.md_synced_msg",
                    name=result.md_path.name,
                    elapsed=result.elapsed_ms,
                    status=status_note,
                ),
            )
        else:
            self._notify(
                tr("notify.md_rendered_title"),
                tr(
                    "notify.md_rendered_msg",
                    name=result.md_path.name,
                    elapsed=result.elapsed_ms,
                    status=status_note,
                ),
            )

    def recalc_now(self, *, force: bool = False) -> RecalcSummary | None:
        if not self._ensure_schematic_bound():
            return None
        hwnd = self._active_kicad_hwnd()
        if hwnd:
            self._clipboard_bridge.trigger_kicad_save(
                hwnd, wait_sec=0.3, schematic_path=self._schematic_path
            )
        if self._watcher is not None:
            return self._watcher.trigger_recalc(force=force)
        return recalculate_schematic(self._schematic_path, self._renderer, force=force)

    def update_selected_note(self) -> None:
        """Hotkey `Alt+U` / Menu「↻ 更新」: save latest KiCad edits, recalc selected (or latest) card, and paste live."""
        LOG.info("update_selected_note invoked")
        if not self._ensure_schematic_bound():
            return
        assert self._schematic_path is not None

        hwnd = self._active_kicad_hwnd()
        if not hwnd:
            self._notify(tr("notify.tip_title"), tr("notify.no_kicad_recalc_all"))
            self.recalc_now(force=True)
            return

        # 1. Check whether a SmartNote card is currently selected in KiCad BEFORE saving
        selected = self._clipboard_bridge.inspect_selected_smartnote(hwnd)

        # 2. Auto-save KiCad first so `.kicad_sch` on disk reflects newly edited component values!
        if self._watcher is not None:
            self._watcher.mark_self_write(cooldown_sec=1.2)
        self._clipboard_bridge.trigger_kicad_save(
            hwnd, wait_sec=0.35, schematic_path=self._schematic_path
        )

        # 3. Load latest components from the saved schematic
        doc = SchematicDocument.load(self._schematic_path)
        comps = doc.get_components(recursive=True)

        # Resolve target card using its stable `canonical_id` (`meta.note_id`, preserved
        # across KiCad 9 Ctrl+V paste UUID regenerations!): selected > disk > last rendered.
        replace_selected = selected is not None
        if selected is not None:
            target_id = selected.canonical_id
            target_name = selected.meta.name
            target_source = selected.meta.source
            target_theme = selected.meta.theme
            target_bg_mode = normalize_bg_mode(selected.meta.bg_mode)
            target_x, target_y = selected.x, selected.y
        else:
            disk_notes = doc.list_smartnotes()
            if disk_notes:
                last_id = (
                    str(self._last_rendered_paste.get("note_uuid", ""))
                    if self._last_rendered_paste
                    else ""
                )
                n = next(
                    (item for item in disk_notes if item.canonical_id == last_id or item.uuid == last_id),
                    disk_notes[-1],
                )
                target_id = n.canonical_id
                target_name = n.meta.name
                target_source = n.meta.source
                target_theme = n.meta.theme
                target_bg_mode = normalize_bg_mode(n.meta.bg_mode)
                target_x, target_y = n.x, n.y
            elif self._last_rendered_paste is not None and self._last_rendered_paste.get("source"):
                d = self._last_rendered_paste
                target_id = str(d["note_uuid"])
                target_name = str(d.get("name", ""))
                target_source = str(d["source"])
                target_theme = str(d.get("theme", "light"))
                target_bg_mode = normalize_bg_mode(
                    str(d["bg_mode"]) if "bg_mode" in d else None,
                    bool(d["transparent_bg"]) if "transparent_bg" in d and "bg_mode" not in d else None,
                )
                target_x = float(d["x"])
                target_y = float(d["y"])
            else:
                self._notify(
                    tr("notify.no_note_to_update_title"),
                    tr("notify.no_note_to_update_msg"),
                )
                return

        # Always check for external `.md` edits (both pending watcher overrides and live on-disk
        # `<project>/smartnotes/<name>.md`) so external edits ALWAYS refresh the card image!
        target_source, target_name, target_theme, target_bg_mode = (
            self._resolve_latest_md_fields(
                target_id,
                fallback_source=target_source,
                fallback_name=target_name,
                fallback_theme=target_theme,
                fallback_bg_mode=target_bg_mode,
                consume_override=True,
            )
        )

        # 4. Re-evaluate & re-render with the latest component values
        try:
            card, meta, eval_res = self._renderer.render_smartnote(
                target_source,
                comps,
                note_id=target_id,
                name=target_name,
                theme=target_theme,
                bg_mode=target_bg_mode,
                dpr=4.0,
                show_status=True,
            )
        except TypeError:
            card, meta, eval_res = self._renderer.render_smartnote(
                target_source,
                comps,
                note_id=target_id,
                theme=target_theme,
                transparent_bg=(target_bg_mode == "transparent"),
                dpr=4.0,
                show_status=True,
            )
            meta.name = target_name
            meta.bg_mode = target_bg_mode

        # 5. Update cached latest paste payload + live-paste into KiCad
        self._last_rendered_paste = {
            "note_uuid": meta.note_id,
            "name": target_name,
            "source": target_source,
            "theme": target_theme,
            "bg_mode": target_bg_mode,
            "transparent_bg": target_bg_mode == "transparent",
            "x": target_x,
            "y": target_y,
            "scale": card.kicad_scale,
            "png_bytes": card.png_bytes,
        }
        self._save_note_markdown_quietly(
            meta.note_id,
            target_source,
            name=target_name,
            theme=target_theme,
            bg_mode=target_bg_mode,
        )
        self._clipboard_bridge.paste_smartnote_into_kicad(
            hwnd,
            note_uuid=meta.note_id,
            x=target_x,
            y=target_y,
            scale=card.kicad_scale,
            png_bytes=card.png_bytes,
            replace_selected=replace_selected,
            defer_ms=100,
        )
        status_note = "Synced" if eval_res.ok else ", ".join(eval_res.errors)
        title_key = (
            "notify.updated_replaced_title" if replace_selected else "notify.updated_ready_title"
        )
        self._notify(
            tr(title_key),
            tr("notify.updated_msg", elapsed=card.render_time_ms, status=status_note),
        )

    def paste_latest_note(self) -> None:
        """Menu「📋 粘贴最新卡片到画布」: copy latest rendered SmartNote to clipboard and (on Win32) send Ctrl+V."""
        if self._last_rendered_paste is None:
            self._notify(tr("notify.no_paste_title"), tr("notify.no_paste_msg"))
            return
        data = self._last_rendered_paste
        if sys.platform != "win32":
            sexpr = format_smartnote_for_clipboard(
                note_uuid=str(data["note_uuid"]),
                x=float(data["x"]),
                y=float(data["y"]),
                scale=float(data["scale"]),
                png_bytes=bytes(data["png_bytes"]),  # type: ignore[arg-type]
                wrap_kicad_sch=False,
            )
            _set_clipboard_text_sync(sexpr)
            self._notify(tr("notify.copied_paste_title"), tr("notify.copied_paste_msg"))
            return
        hwnd = self._active_kicad_hwnd()
        if not hwnd:
            self._notify(tr("notify.no_kicad_paste_title"), tr("notify.no_kicad_paste_msg"))
            return
        ok = self._clipboard_bridge.paste_smartnote_into_kicad(
            hwnd,
            note_uuid=str(data["note_uuid"]),
            x=float(data["x"]),
            y=float(data["y"]),
            scale=float(data["scale"]),
            png_bytes=bytes(data["png_bytes"]),  # type: ignore[arg-type]
            replace_selected=False,
            defer_ms=100,
        )
        LOG.info("paste_latest_note hwnd=%s ok=%s", hwnd, ok)

    def _on_kicad_double_click(self, screen_x: int, screen_y: int) -> None:
        if not self._ensure_schematic_bound():
            return
        assert self._schematic_path is not None
        win = is_point_in_kicad_canvas(screen_x, screen_y)
        if win is None:
            return
        # Only inspect the actively selected SmartNote via clipboard (avoid inaccurate
        # un-zoomed fit_sheet coordinate fallback that causes false positives when zoomed/panned).
        hit = self._clipboard_bridge.inspect_selected_smartnote(win.hwnd)
        LOG.info(
            "kicad_double_click pos=(%d,%d) hwnd=%s hit=%s",
            screen_x,
            screen_y,
            win.hwnd,
            hit.canonical_id if hit is not None else None,
        )
        if hit is not None:
            doc = SchematicDocument.load(self._schematic_path)
            comps = doc.get_components(recursive=True)
            hit_id = hit.canonical_id
            edit_source, edit_name, edit_theme, edit_bg_mode = (
                self._resolve_latest_md_fields(
                    hit_id,
                    fallback_source=hit.meta.source,
                    fallback_name=hit.meta.name,
                    fallback_theme=hit.meta.theme,
                    fallback_bg_mode=hit.meta.bg_mode,
                )
            )
            self._edit_target_hwnd = win.hwnd
            self._edit_replace_selected = True
            self._edit_is_new_paste = False
            self._ensure_editor().open_note(
                note_id=hit_id,
                name=edit_name,
                source=edit_source,
                components=comps,
                x_mm=hit.x,
                y_mm=hit.y,
                theme=edit_theme,
                bg_mode=edit_bg_mode,
                screen_pos=(screen_x, screen_y),
            )

    def open_new_note(self) -> None:
        """Hotkey `Alt+N` / Menu「添加 SmartNote」: open floating editor and paste live into KiCad."""
        LOG.info("open_new_note invoked")
        if not self._ensure_schematic_bound():
            return
        assert self._schematic_path is not None

        hwnd = self._active_kicad_hwnd()
        if hwnd:
            self._clipboard_bridge.trigger_kicad_save(hwnd, wait_sec=0.15)

        doc = SchematicDocument.load(self._schematic_path)
        comps = doc.get_components(recursive=True)
        cursor = QCursor.pos()
        x_mm, y_mm = 150.0, 120.0
        win = is_point_in_kicad_canvas(cursor.x(), cursor.y())
        if win is not None:
            x_mm, y_mm = ViewportTransform.fit_sheet(win).screen_to_mm(cursor.x(), cursor.y())

        self._edit_target_hwnd = hwnd
        self._edit_replace_selected = False
        self._edit_is_new_paste = bool(hwnd)

        self._ensure_editor().open_note(
            note_id=str(uuid_lib.uuid4()),
            name="",
            source=get_default_new_card_template(),
            components=comps,
            x_mm=x_mm,
            y_mm=y_mm,
            theme="light",
            bg_mode=self._default_bg_mode,
            screen_pos=(cursor.x(), cursor.y()),
        )

    def open_edit_note(self) -> None:
        """Hotkey `Alt+E` / Menu「编辑选中卡片」: inspect selected card in KiCad and edit live."""
        LOG.info("open_edit_note invoked")
        if not self._ensure_schematic_bound():
            return
        assert self._schematic_path is not None

        hwnd = self._active_kicad_hwnd()
        cursor = QCursor.pos()

        # 1. Best path: read the exact selected SmartNote directly from KiCad via Ctrl+C
        selected = (
            self._clipboard_bridge.inspect_selected_smartnote(hwnd) if hwnd else None
        )
        # Ensure latest unsaved KiCad edits are flushed so live preview shows current component values
        if hwnd:
            self._clipboard_bridge.trigger_kicad_save(
                hwnd, wait_sec=0.25, schematic_path=self._schematic_path
            )
        if selected is not None:
            doc = SchematicDocument.load(self._schematic_path)
            comps = doc.get_components(recursive=True)
            sel_id = selected.canonical_id
            edit_source, edit_name, edit_theme, edit_bg_mode = (
                self._resolve_latest_md_fields(
                    sel_id,
                    fallback_source=selected.meta.source,
                    fallback_name=selected.meta.name,
                    fallback_theme=selected.meta.theme,
                    fallback_bg_mode=selected.meta.bg_mode,
                )
            )
            self._edit_target_hwnd = hwnd
            self._edit_replace_selected = True
            self._edit_is_new_paste = False
            self._ensure_editor().open_note(
                note_id=sel_id,
                name=edit_name,
                source=edit_source,
                components=comps,
                x_mm=selected.x,
                y_mm=selected.y,
                theme=edit_theme,
                bg_mode=edit_bg_mode,
                screen_pos=(cursor.x(), cursor.y()),
            )
            return

        # 2. Fallback: pick from cards saved in `.kicad_sch`
        doc = SchematicDocument.load(self._schematic_path)
        notes = doc.list_smartnotes()
        if not notes:
            self.open_new_note()
            return

        target = notes[0]
        if len(notes) > 1:
            win = is_point_in_kicad_canvas(cursor.x(), cursor.y())
            if win is not None:
                x_mm, y_mm = ViewportTransform.fit_sheet(win).screen_to_mm(cursor.x(), cursor.y())
                nearest = find_nearest_note_mm(notes, x_mm, y_mm)
                if nearest is not None:
                    target = nearest
            else:
                labels = [
                    f"{i + 1}. {infer_note_name(n.meta.name, n.meta.source, n.canonical_id)} ({n.x:.1f}, {n.y:.1f})"
                    for i, n in enumerate(notes)
                ]
                chosen, ok = QInputDialog.getItem(
                    None,
                    tr("dialog.pick_note_title"),
                    tr("dialog.pick_note_label"),
                    labels,
                    0,
                    False,
                )
                if not ok:
                    return
                target = notes[labels.index(chosen)]

        comps = doc.get_components(recursive=True)
        tgt_id = target.canonical_id
        edit_source, edit_name, edit_theme, edit_bg_mode = self._resolve_latest_md_fields(
            tgt_id,
            fallback_source=target.meta.source,
            fallback_name=target.meta.name,
            fallback_theme=target.meta.theme,
            fallback_bg_mode=target.meta.bg_mode,
        )
        self._edit_target_hwnd = 0
        self._edit_replace_selected = False
        self._edit_is_new_paste = False
        self._ensure_editor().open_note(
            note_id=tgt_id,
            name=edit_name,
            source=edit_source,
            components=comps,
            x_mm=target.x,
            y_mm=target.y,
            theme=edit_theme,
            bg_mode=edit_bg_mode,
            screen_pos=(cursor.x(), cursor.y()),
        )

    def _on_editor_commit(self, payload: EditorCommitPayload) -> None:
        if self._schematic_path is None or not payload.source.strip():
            LOG.warning("commit skipped: schematic=%s empty_source=%s", self._schematic_path, not payload.source.strip())
            return
        try:
            doc = SchematicDocument.load(self._schematic_path)
            comps = doc.get_components(recursive=True)
            note_name = payload.name.strip() or infer_note_name("", payload.source, payload.note_id)
            resolved_bg = normalize_bg_mode(payload.bg_mode, payload.transparent_bg)
            card, meta, _ = self._renderer.render_smartnote(
                payload.source,
                comps,
                note_id=payload.note_id,
                name=note_name,
                theme=payload.theme,
                bg_mode=resolved_bg,
                dpr=4.0,
                show_status=True,
            )
            LOG.info(
                "rendered note=%s name=%s bg=%s %dx%d px (%.1f ms) target_hwnd=%s new_paste=%s replace=%s",
                meta.note_id,
                note_name,
                resolved_bg,
                card.width_px,
                card.height_px,
                card.render_time_ms,
                self._edit_target_hwnd,
                self._edit_is_new_paste,
                self._edit_replace_selected,
            )

            self._last_rendered_paste = {
                "note_uuid": meta.note_id,
                "name": note_name,
                "source": payload.source,
                "theme": payload.theme,
                "bg_mode": resolved_bg,
                "transparent_bg": resolved_bg == "transparent",
                "x": payload.x_mm,
                "y": payload.y_mm,
                "scale": card.kicad_scale,
                "png_bytes": card.png_bytes,
            }
            # Mirror editable Markdown source into `<kicad_project>/smartnotes/<name>.md`
            self._save_note_markdown_quietly(
                meta.note_id,
                payload.source,
                name=note_name,
                theme=payload.theme,
                bg_mode=resolved_bg,
            )

            # Live KiCad paste mode (Add or Edit-Selected): enters KiCad's live canvas & Undo stack!
            if self._edit_target_hwnd and (self._edit_is_new_paste or self._edit_replace_selected):
                pasted = self._clipboard_bridge.paste_smartnote_into_kicad(
                    self._edit_target_hwnd,
                    note_uuid=meta.note_id,
                    x=payload.x_mm,
                    y=payload.y_mm,
                    scale=card.kicad_scale,
                    png_bytes=card.png_bytes,
                    replace_selected=self._edit_replace_selected,
                    defer_ms=140,
                )
                LOG.info("paste_smartnote_into_kicad returned=%s", pasted)
                if pasted:
                    title_key = (
                        "notify.pasted_replaced_title"
                        if self._edit_replace_selected
                        else "notify.pasted_added_title"
                    )
                    self._notify(
                        tr(title_key),
                        tr(
                            "notify.pasted_msg",
                            elapsed=card.render_time_ms,
                            width=card.width_px,
                            height=card.height_px,
                        ),
                    )
                    return

            # On Linux/macOS, also place the KiCad `(image ...)` S-expr onto clipboard for easy Ctrl+V
            if sys.platform != "win32":
                sexpr = format_smartnote_for_clipboard(
                    note_uuid=meta.note_id,
                    x=payload.x_mm,
                    y=payload.y_mm,
                    scale=card.kicad_scale,
                    png_bytes=card.png_bytes,
                    wrap_kicad_sch=False,
                )
                _set_clipboard_text_sync(sexpr)

            # Direct lossless `.kicad_sch` writeback fallback (when KiCad window wasn't active)
            doc.upsert_smartnote(
                note_id=meta.note_id,
                x=payload.x_mm,
                y=payload.y_mm,
                scale=card.kicad_scale,
                png_bytes=card.png_bytes,
                meta=meta,
            )
            doc.save()
            if self._watcher is not None:
                self._watcher.mark_self_write(cooldown_sec=1.5)
            self._notify(
                tr("notify.writeback_title"),
                tr(
                    "notify.writeback_msg",
                    width=card.width_px,
                    height=card.height_px,
                    elapsed=card.render_time_ms,
                ),
            )
        except Exception:
            err_txt = traceback.format_exc()
            LOG.error("Error in _on_editor_commit:\n%s", err_txt)
            self._notify(tr("notify.render_failed_title"), tr("notify.render_failed_msg"))

    def shutdown(self) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        LOG.info("SmartNote Companion shutting down (pid=%d)", os.getpid())

        # Release IPC server & singleton mutex FIRST so an immediate relaunch from
        # KiCad's SN button never collides with QtWebEngine / watchdog teardown!
        if self._ipc_server is not None:
            try:
                self._ipc_server.close()
                QLocalServer.removeServer(SINGLETON_IPC_NAME)
            except Exception:
                pass
            self._ipc_server = None
        if self._on_release_singleton is not None:
            try:
                self._on_release_singleton()
            except Exception:
                pass
            self._on_release_singleton = None

        if self._dblclick_hook is not None:
            self._dblclick_hook.stop()
            self._dblclick_hook = None
        if self._hotkey_filter is not None:
            self._hotkey_filter.unregister_all()
            self._app.removeNativeEventFilter(self._hotkey_filter)
            self._hotkey_filter = None
        if self._dock_bar is not None:
            self._dock_bar.stop_tracking()
            self._dock_bar.close()
            self._dock_bar = None
        if self._watcher is not None:
            self._watcher.stop()
            self._watcher = None
        if self._editor is not None:
            self._editor.close()
            self._editor = None
        if self._help_dialog is not None:
            self._help_dialog.close()
            self._help_dialog = None
        if self._hotkey_dialog is not None:
            self._hotkey_dialog.close()
            self._hotkey_dialog = None
        self._renderer.close()
        if self._tray is not None:
            self._tray.hide()
            self._tray = None
        self._app.quit()


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kicad-smartnote",
        description="KiCad 9/10 Parametric Calculation & Rich-Text Annotation Plugin Companion",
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
        help="Target KiCad version (e.g. 9.0, 10.0) for --install-plugin / --uninstall-plugin.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    # Mode -1: Uninstall registered KiCad ActionPlugin launcher (no GUI needed)
    if args.uninstall_plugin:
        from kicad_bridge.plugin_installer import uninstall_kicad_plugin_files

        removed = uninstall_kicad_plugin_files(kicad_version=args.kicad_version)
        if removed:
            for path in removed:
                print(f"[SmartNote] Removed KiCad plugin: {path}")
        else:
            print("[SmartNote] No registered KiCad plugin found to remove.")
        return 0

    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
    app = QApplication(sys.argv if argv is None else ["kicad-smartnote", *argv])
    app.setQuitOnLastWindowClosed(False)

    # Mode -1b: Register KiCad ActionPlugin launcher into KiCad scripting/plugins
    if args.install_plugin:
        from kicad_bridge.plugin_installer import install_kicad_plugin_files

        installed = install_kicad_plugin_files(kicad_version=args.kicad_version)
        for path in installed:
            print(f"[SmartNote] Installed KiCad plugin -> {path}")
        print("[SmartNote] Restart KiCad PCB Editor (or reload plugins) to see the SN toolbar icon.")
        return 0

    # Mode 0: One-shot CLI export project notes summary
    if args.export_notes is not None:
        init_language()
        res = export_project_notes_markdown(args.export_notes, lang=get_language())
        print(
            f"[SmartNote] Exported {res.note_count} note(s) from {res.schematic_count} schematic(s) "
            f"-> {res.output_path}"
        )
        return 0

    # Mode 1: One-shot CLI recalc
    if args.recalc is not None:
        renderer = CardRenderer(dpr=4.0)
        try:
            summary = recalculate_schematic(args.recalc, renderer, force=args.force)
            print(
                f"[SmartNote] Scanned {summary.total_notes} note(s), "
                f"updated {len(summary.updated_note_ids)} in {summary.elapsed_ms:.1f} ms"
            )
            if summary.changed_refs:
                print(f"[SmartNote] Changed refs: {summary.changed_refs}")
            if summary.missing_refs:
                print(f"[SmartNote] Missing refs: {summary.missing_refs}")
        finally:
            renderer.close()
        return 0

    # Mode 2: Headless watch-only daemon
    if args.watch_only is not None:
        renderer = CardRenderer(dpr=4.0)
        watcher = SchematicWatcher(args.watch_only, renderer)

        def _log_summary(summary: RecalcSummary) -> None:
            if summary.wrote_file:
                print(
                    f"[SmartNote] Auto-updated {len(summary.updated_note_ids)} card(s) "
                    f"in {summary.elapsed_ms:.1f} ms | changes={summary.changed_refs}",
                    flush=True,
                )

        watcher.recalculated.connect(_log_summary)
        watcher.errorOccurred.connect(lambda e: print(f"[SmartNote ERROR] {e}", flush=True))
        watcher.start()
        print(f"[SmartNote] Watching {args.watch_only.resolve()} (Ctrl+C to stop)...", flush=True)
        try:
            return app.exec()
        finally:
            watcher.stop()
            renderer.close()

    # Mode 3: Full KiCad 9/10 Plugin Companion (Docked Menu Bar + Tray + Global Hotkeys + Watchdog)
    # Prevent duplicate tray/hotkey instances when launched repeatedly from KiCad plugin button;
    # if an instance is already running, wake it up so the floating bar re-appears immediately!
    _mutex_handle: list[int | None] = [None]

    def _release_mutex() -> None:
        h = _mutex_handle[0]
        if h and sys.platform == "win32":
            _mutex_handle[0] = None
            kernel32 = ctypes.windll.kernel32
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = wintypes.BOOL
            kernel32.CloseHandle(ctypes.c_void_p(h))

    if sys.platform == "win32":
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = wintypes.BOOL
        ERROR_ALREADY_EXISTS = 183
        for _attempt in range(15):
            handle = kernel32.CreateMutexW(None, False, SINGLETON_MUTEX_NAME)
            last_err = kernel32.GetLastError()
            if last_err != ERROR_ALREADY_EXISTS:
                _mutex_handle[0] = int(handle) if handle else None
                break
            # Another instance holds the mutex — try waking it up via IPC!
            if handle:
                kernel32.CloseHandle(ctypes.c_void_p(handle))
            if _send_wake_to_running_instance(args.sch):
                LOG.info("Woke existing SmartNote Companion instance via IPC (sch=%s)", args.sch)
                return 0
            # Previous instance is mid-shutdown (IPC closed, teardown still running): wait & retry
            time.sleep(0.15)
        else:
            LOG.warning("Singleton mutex still held after retries; exiting duplicate launch")
            return 0
    else:
        if _send_wake_to_running_instance(args.sch):
            LOG.info("Woke existing SmartNote Companion instance via IPC (sch=%s)", args.sch)
            return 0

    LOG.info("SmartNote Companion starting (pid=%d, sch=%s)", os.getpid(), args.sch)
    companion = SmartNoteCompanion(
        app,
        schematic_path=args.sch,
        enable_dock_bar=not args.no_dock,
        on_release_singleton=_release_mutex,
    )
    app.aboutToQuit.connect(companion.shutdown)
    try:
        return app.exec()
    finally:
        _release_mutex()


if __name__ == "__main__":
    raise SystemExit(main())
