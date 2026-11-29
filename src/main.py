"""KiCad SmartNote — Windows 11 Desktop Companion Entry Point.

Supports three modes:
1. Interactive Desktop Companion (default):
   - System tray icon + Windows global hotkeys (`Alt+N` new card, `Alt+E` edit card,
     `Alt+R` force recalculate all cards) + optional KiCad canvas double-click hook.
   - `watchdog` background save watcher: automatically recalculates & re-renders
     affected 4x PNG cards within <1 s after pressing `Ctrl+S` in KiCad 9/10.
   - Frameless floating CodeMirror 6 + KaTeX editor with `@`/`{{` autocomplete
     and automatic render/write-back on focus-out (`WindowDeactivate`).
2. One-shot CLI Recalc:
   `uv run python src/main.py --recalc path/to/file.kicad_sch [--force]`
3. Headless Watch-Only Daemon:
   `uv run python src/main.py --watch-only path/to/file.kicad_sch`
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wintypes
import sys
import time
import uuid as uuid_lib
from pathlib import Path

# Allow direct execution via `python src/main.py` as well as module import
_SRC_DIR = Path(__file__).resolve().parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, QTimer, Qt, Signal  # noqa: E402
from PySide6.QtGui import QAction, QColor, QCursor, QFont, QIcon, QPainter, QPixmap  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QFileDialog,
    QInputDialog,
    QMenu,
    QSystemTrayIcon,
)

from kicad_bridge.coord_mapper import (  # noqa: E402
    ViewportTransform,
    find_nearest_note_mm,
    find_note_at_mm,
    is_point_in_kicad_canvas,
)
from kicad_bridge.file_watcher import (  # noqa: E402
    RecalcSummary,
    SchematicWatcher,
    recalculate_schematic,
)
from kicad_bridge.sexpr_parser import SchematicDocument  # noqa: E402
from ui.card_renderer import CardRenderer  # noqa: E402
from ui.floating_editor import EditorCommitPayload, FloatingEditorWindow  # noqa: E402

# Win32 constants for global hotkeys and low-level mouse double-click hook
WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_NOREPEAT = 0x4000
HOTKEY_NEW_NOTE = 1001
HOTKEY_EDIT_NOTE = 1002
HOTKEY_RECALC_ALL = 1003

WH_MOUSE_LL = 14
WM_LBUTTONDOWN = 0x0201

DEFAULT_NEW_CARD_TEMPLATE = r"""### 设计参数校验

> 在此编写说明或公式，输入 `{{` 或 `@` 自动补全当前原理图元件位号。

| 位号 | 参数值 | 封装 | 备注 |
| :--- | ---: | :---: | :--- |
| `R1` | {{ R1 }} | {{ R1.pkg }} | 示例行 |
"""


def _create_tray_icon() -> QIcon:
    """Create a crisp programmatic SmartNote icon (no external .ico asset required)."""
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
        ok = bool(ctypes.windll.user32.RegisterHotKey(None, hotkey_id, modifiers, vk))
        if ok:
            self._registered_ids.append(hotkey_id)
        return ok

    def unregister_all(self) -> None:
        if sys.platform != "win32":
            return
        for hid in self._registered_ids:
            ctypes.windll.user32.UnregisterHotKey(None, hid)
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
        self._dbl_time_sec: float = (
            ctypes.windll.user32.GetDoubleClickTime() / 1000.0
            if sys.platform == "win32"
            else 0.4
        )

    def start(self) -> bool:
        if sys.platform != "win32" or self._hook_handle is not None:
            return False

        HOOKPROC = ctypes.WINFUNCTYPE(
            ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM
        )
        user32 = ctypes.windll.user32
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
                    # Reset so triple-click doesn't double-fire
                    self._last_click_time = 0.0
                    # Dispatch asynchronously so we never stall Windows mouse input
                    QTimer.singleShot(0, lambda px=x, py=y: self._check_and_emit(px, py))
            return user32.CallNextHookEx(None, n_code, w_param, l_param)

        self._hook_proc = HOOKPROC(_low_level_mouse_proc)
        handle = user32.SetWindowsHookExW(WH_MOUSE_LL, self._hook_proc, None, 0)
        if not handle:
            self._hook_proc = None
            return False
        self._hook_handle = int(handle)
        return True

    def _check_and_emit(self, x: int, y: int) -> None:
        if is_point_in_kicad_canvas(x, y) is not None:
            self.doubleClicked.emit(x, y)

    def stop(self) -> None:
        if sys.platform == "win32" and self._hook_handle is not None:
            ctypes.windll.user32.UnhookWindowsHookEx(self._hook_handle)
            self._hook_handle = None
            self._hook_proc = None


class SmartNoteCompanion(QObject):
    """Main desktop companion coordinating Renderer, FloatingEditor, Watcher, Tray & Hotkeys."""

    def __init__(
        self,
        app: QApplication,
        schematic_path: Path | None = None,
        *,
        enable_tray: bool = True,
        enable_hotkeys: bool = True,
        enable_double_click: bool = True,
    ) -> None:
        super().__init__()
        self._app = app
        self._schematic_path: Path | None = schematic_path.resolve() if schematic_path else None

        self._renderer = CardRenderer(dpr=4.0)
        # Warm up offscreen renderer once at startup so interactive edits feel instant (<150ms)
        self._renderer.render(
            "### Warmup\n$$H(j\\omega)=\\frac{1}{1+j\\omega RC}$$\n| A | B |\n|---|---|\n| 1 | 2 |",
            status_text="✓ Synced",
        )

        self._editor: FloatingEditorWindow | None = None
        self._watcher: SchematicWatcher | None = None
        self._tray: QSystemTrayIcon | None = None
        self._hotkey_filter: WindowsHotkeyFilter | None = None
        self._dblclick_hook: KiCadDoubleClickHook | None = None

        if enable_tray:
            self._setup_tray()

        if self._schematic_path is not None:
            self.set_schematic(self._schematic_path)

        if enable_hotkeys:
            self._setup_hotkeys()

        if enable_double_click:
            self._dblclick_hook = KiCadDoubleClickHook(self)
            self._dblclick_hook.doubleClicked.connect(self._on_kicad_double_click)
            self._dblclick_hook.start()

    def _ensure_editor(self) -> FloatingEditorWindow:
        if self._editor is None:
            self._editor = FloatingEditorWindow()
            self._editor.commitRequested.connect(self._on_editor_commit)
        return self._editor

    def _setup_tray(self) -> None:
        tray = QSystemTrayIcon(_create_tray_icon(), self)
        tray.setToolTip("KiCad SmartNote")

        menu = QMenu()
        self._act_status = QAction("未绑定原理图", menu)
        self._act_status.setEnabled(False)
        menu.addAction(self._act_status)
        menu.addSeparator()

        act_open = QAction("选择原理图 (.kicad_sch)...", menu)
        act_open.triggered.connect(self.choose_schematic_dialog)
        menu.addAction(act_open)

        act_new = QAction("新建 SmartNote 卡片 (Alt+N)", menu)
        act_new.triggered.connect(self.open_new_note)
        menu.addAction(act_new)

        act_edit = QAction("编辑 SmartNote 卡片 (Alt+E)", menu)
        act_edit.triggered.connect(self.open_edit_note)
        menu.addAction(act_edit)

        act_recalc = QAction("立即重算全部卡片 (Alt+R)", menu)
        act_recalc.triggered.connect(lambda: self.recalc_now(force=True))
        menu.addAction(act_recalc)

        menu.addSeparator()
        self._act_watch = QAction("自动监听 KiCad 保存 (watchdog)", menu)
        self._act_watch.setCheckable(True)
        self._act_watch.setChecked(True)
        self._act_watch.toggled.connect(self._on_watch_toggled)
        menu.addAction(self._act_watch)

        menu.addSeparator()
        act_quit = QAction("退出 SmartNote", menu)
        act_quit.triggered.connect(self.shutdown)
        menu.addAction(act_quit)

        tray.setContextMenu(menu)
        tray.show()
        self._tray = tray

    def _setup_hotkeys(self) -> None:
        hf = WindowsHotkeyFilter(self._on_hotkey)
        hf.register(HOTKEY_NEW_NOTE, MOD_ALT | MOD_NOREPEAT, ord("N"))
        hf.register(HOTKEY_EDIT_NOTE, MOD_ALT | MOD_NOREPEAT, ord("E"))
        hf.register(HOTKEY_RECALC_ALL, MOD_ALT | MOD_NOREPEAT, ord("R"))
        self._app.installNativeEventFilter(hf)
        self._hotkey_filter = hf

    def _on_hotkey(self, hotkey_id: int) -> None:
        if hotkey_id == HOTKEY_NEW_NOTE:
            self.open_new_note()
        elif hotkey_id == HOTKEY_EDIT_NOTE:
            self.open_edit_note()
        elif hotkey_id == HOTKEY_RECALC_ALL:
            self.recalc_now(force=True)

    def _notify(self, title: str, message: str) -> None:
        print(f"[SmartNote] {title}: {message}", flush=True)
        if self._tray is not None:
            self._tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 3500)

    def set_schematic(self, path: Path | str) -> None:
        resolved = Path(path).resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"Schematic file not found: {resolved}")
        self._schematic_path = resolved

        if self._watcher is None:
            self._watcher = SchematicWatcher(resolved, self._renderer, parent=self)
            self._watcher.recalculated.connect(self._on_watcher_recalculated)
            self._watcher.errorOccurred.connect(
                lambda err: self._notify("重算出错", err)
            )
            self._watcher.start()
        else:
            self._watcher.set_schematic(resolved)

        if self._tray is not None:
            self._act_status.setText(f"监听中: {resolved.name}")
            self._tray.setToolTip(f"KiCad SmartNote — {resolved.name}")
        self._notify("已绑定原理图", f"正在自动监听 {resolved.name}（在 KiCad 中按 Ctrl+S 即可自动重算）")

    def choose_schematic_dialog(self) -> None:
        start_dir = str(self._schematic_path.parent) if self._schematic_path else ""
        selected, _ = QFileDialog.getOpenFileName(
            None,
            "选择 KiCad 原理图文件",
            start_dir,
            "KiCad Schematic (*.kicad_sch)",
        )
        if selected:
            self.set_schematic(selected)

    def _on_watch_toggled(self, checked: bool) -> None:
        if self._watcher is None:
            return
        if checked:
            self._watcher.start()
        else:
            self._watcher.stop()

    def _on_watcher_recalculated(self, summary: RecalcSummary) -> None:
        if not summary.wrote_file:
            return
        changes_desc = ", ".join(
            f"{ref}: {old}→{new}" for ref, (old, new) in summary.changed_refs.items()
        )
        detail = f" ({changes_desc})" if changes_desc else ""
        self._notify(
            "SmartNote 已自动重算更新",
            f"已刷新 {len(summary.updated_note_ids)} 张卡片{detail}，耗时 {summary.elapsed_ms:.0f} ms。"
            f"在 KiCad 中点击「文件 → 还原」可立即查看最新图元。",
        )

    def recalc_now(self, *, force: bool = False) -> RecalcSummary | None:
        if self._schematic_path is None:
            self.choose_schematic_dialog()
            return None
        if self._watcher is not None:
            return self._watcher.trigger_recalc(force=force)
        return recalculate_schematic(self._schematic_path, self._renderer, force=force)

    def _on_kicad_double_click(self, screen_x: int, screen_y: int) -> None:
        if self._schematic_path is None or not self._schematic_path.is_file():
            return
        win = is_point_in_kicad_canvas(screen_x, screen_y)
        if win is None:
            return
        doc = SchematicDocument.load(self._schematic_path)
        notes = doc.list_smartnotes()
        if not notes:
            return
        transform = ViewportTransform.fit_sheet(win)
        x_mm, y_mm = transform.screen_to_mm(screen_x, screen_y)
        hit = find_note_at_mm(notes, x_mm, y_mm, margin_mm=6.0)
        if hit is not None:
            comps = doc.get_components(recursive=True)
            self._ensure_editor().open_note(
                note_id=hit.uuid,
                source=hit.meta.source,
                components=comps,
                x_mm=hit.x,
                y_mm=hit.y,
                theme=hit.meta.theme,
                screen_pos=(screen_x, screen_y),
            )

    def open_new_note(self) -> None:
        if self._schematic_path is None:
            self.choose_schematic_dialog()
            if self._schematic_path is None:
                return
        doc = SchematicDocument.load(self._schematic_path)
        comps = doc.get_components(recursive=True)
        cursor = QCursor.pos()
        x_mm, y_mm = 150.0, 120.0
        win = is_point_in_kicad_canvas(cursor.x(), cursor.y())
        if win is not None:
            x_mm, y_mm = ViewportTransform.fit_sheet(win).screen_to_mm(cursor.x(), cursor.y())

        self._ensure_editor().open_note(
            note_id=str(uuid_lib.uuid4()),
            source=DEFAULT_NEW_CARD_TEMPLATE,
            components=comps,
            x_mm=x_mm,
            y_mm=y_mm,
            theme="light",
            screen_pos=(cursor.x(), cursor.y()),
        )

    def open_edit_note(self) -> None:
        if self._schematic_path is None:
            self.choose_schematic_dialog()
            if self._schematic_path is None:
                return
        doc = SchematicDocument.load(self._schematic_path)
        notes = doc.list_smartnotes()
        if not notes:
            self.open_new_note()
            return

        cursor = QCursor.pos()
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
                    f"{i + 1}. {n.meta.source.splitlines()[0][:40]} ({n.x:.1f}, {n.y:.1f})"
                    for i, n in enumerate(notes)
                ]
                chosen, ok = QInputDialog.getItem(
                    None, "选择要编辑的 SmartNote 卡片", "卡片列表:", labels, 0, False
                )
                if not ok:
                    return
                target = notes[labels.index(chosen)]

        comps = doc.get_components(recursive=True)
        self._ensure_editor().open_note(
            note_id=target.uuid,
            source=target.meta.source,
            components=comps,
            x_mm=target.x,
            y_mm=target.y,
            theme=target.meta.theme,
            screen_pos=(cursor.x(), cursor.y()),
        )

    def _on_editor_commit(self, payload: EditorCommitPayload) -> None:
        if self._schematic_path is None or not payload.source.strip():
            return
        doc = SchematicDocument.load(self._schematic_path)
        comps = doc.get_components(recursive=True)
        card, meta, _ = self._renderer.render_smartnote(
            payload.source,
            comps,
            note_id=payload.note_id,
            theme=payload.theme,
            transparent_bg=payload.transparent_bg,
            dpr=4.0,
            show_status=True,
        )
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
            "SmartNote 渲染已写回",
            f"卡片已更新 ({card.width_px}×{card.height_px} px, {card.render_time_ms:.0f} ms)。"
            f"在 KiCad 中按「文件 → 还原」刷新画布。",
        )

    def shutdown(self) -> None:
        if self._dblclick_hook is not None:
            self._dblclick_hook.stop()
        if self._hotkey_filter is not None:
            self._hotkey_filter.unregister_all()
            self._app.removeNativeEventFilter(self._hotkey_filter)
        if self._watcher is not None:
            self._watcher.stop()
        if self._editor is not None:
            self._editor.close()
        self._renderer.close()
        if self._tray is not None:
            self._tray.hide()
        self._app.quit()


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kicad-smartnote",
        description="KiCad 9/10 Parametric Calculation & Rich-Text Annotation Companion",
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
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
    app = QApplication(sys.argv if argv is None else ["kicad-smartnote", *argv])
    app.setQuitOnLastWindowClosed(False)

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

    # Mode 3: Full Windows System Tray Companion
    companion = SmartNoteCompanion(app, schematic_path=args.sch)
    app.aboutToQuit.connect(companion.shutdown)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
