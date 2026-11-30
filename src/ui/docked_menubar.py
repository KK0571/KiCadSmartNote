"""Draggable Docked CAD Menu Bar overlay that attaches cleanly to KiCad 9/10 Schematic Editor.

Features:
- Anchors to the top-right of KiCad's Schematic Editor window by default, and
  supports dragging via the left `⋮⋮` grip (or bar background) to reposition
  anywhere inside the KiCad window.
- Stores the user's custom position as an offset relative to KiCad's top-right
  corner (persisted across restarts) so moving/resizing KiCad keeps the bar aligned.
- Automatically emits `kicadTitleChanged(str)` when the user switches sheets or
  projects in KiCad so SmartNote auto-binds the active `.kicad_sch` seamlessly.
"""

from __future__ import annotations

import json
from pathlib import Path

from typing import Callable

from PySide6.QtCore import QPoint, QTimer, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QMouseEvent
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QPushButton, QToolButton, QWidget

from kicad_bridge.coord_mapper import WindowRect, get_foreground_kicad_window
from kicad_bridge.sexpr_parser import DEFAULT_BG_MODE, normalize_bg_mode

_DEFAULT_OFFSET_FROM_RIGHT = 155
_DEFAULT_OFFSET_FROM_TOP = 34
_PREFS_PATH = Path.home() / ".kicad_smartnote_dock.json"

BG_MODE_MENU_OPTIONS: tuple[tuple[str, str], ...] = (
    ("translucent", "半透明浅底（默认）"),
    ("transparent", "全透明底"),
    ("solid", "纯白 / 纯色底"),
)


def build_bg_mode_submenu(
    parent_menu: QMenu,
    on_selected: Callable[[str], None],
    *,
    initial_mode: str = DEFAULT_BG_MODE,
) -> dict[str, QAction]:
    """Build a mutually exclusive '🎨 卡片底纹' submenu and return `{mode: QAction}`."""
    submenu = parent_menu.addMenu("🎨 卡片底纹")
    group = QActionGroup(submenu)
    group.setExclusive(True)
    resolved = normalize_bg_mode(initial_mode)
    actions: dict[str, QAction] = {}
    for mode, label in BG_MODE_MENU_OPTIONS:
        act = QAction(label, submenu)
        act.setCheckable(True)
        act.setChecked(mode == resolved)
        act.triggered.connect(lambda checked=False, m=mode: on_selected(m))
        group.addAction(act)
        submenu.addAction(act)
        actions[mode] = act
    return actions


class DockedKiCadMenuBar(QWidget):
    """Draggable compact toolbar strip docked to KiCad 9/10 Schematic Editor."""

    addRequested = Signal()
    editSelectedRequested = Signal()
    updateSelectedRequested = Signal()
    updateAllRequested = Signal()
    pasteLatestRequested = Signal()
    openNotesDirRequested = Signal()
    selectSchematicRequested = Signal()
    watchToggled = Signal(bool)
    bgModeChanged = Signal(str)
    kicadTitleChanged = Signal(str)
    quitRequested = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        prefs_path: Path | None = None,
    ) -> None:
        super().__init__(parent)
        self._enabled = True
        self._suspended = False
        self._last_kicad_window: WindowRect | None = None
        self._last_title: str = ""
        self._prefs_path = prefs_path or _PREFS_PATH

        # Offset relative to KiCad window's top-right corner in logical Qt pixels
        self._offset_from_right: int = _DEFAULT_OFFSET_FROM_RIGHT
        self._offset_from_top: int = _DEFAULT_OFFSET_FROM_TOP
        self._load_offset_prefs()

        # Drag state
        self._dragging: bool = False
        self._drag_start_global: QPoint = QPoint()
        self._drag_start_pos: QPoint = QPoint()

        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self.setStyleSheet(
            """
            QWidget#SmartNoteDockBar {
                background: #f1f5f9;
                border: 1px solid #94a3b8;
                border-radius: 5px;
            }
            QLabel#SnDragGrip {
                color: #64748b;
                font-size: 12px;
                padding: 0 3px 0 2px;
            }
            QToolButton, QPushButton {
                background: transparent;
                color: #0f172a;
                border: 1px solid transparent;
                border-radius: 3px;
                padding: 2px 7px;
                font-family: "Segoe UI", "Microsoft YaHei UI", sans-serif;
                font-size: 11.5px;
                font-weight: 600;
            }
            QToolButton:hover, QPushButton:hover {
                background: #e2e8f0;
                border-color: #94a3b8;
            }
            QToolButton#SnMenuBtn {
                background: #1e3a8a;
                color: #ffffff;
                padding: 2px 8px;
            }
            QToolButton#SnMenuBtn:hover {
                background: #1d4ed8;
            }
            QPushButton#SnQuitBtn {
                color: #64748b;
                padding: 2px 6px;
            }
            QPushButton#SnQuitBtn:hover {
                background: #fee2e2;
                color: #dc2626;
                border-color: #fca5a5;
            }
            """
        )
        self.setObjectName("SmartNoteDockBar")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(3)

        # Left drag grip for easy repositioning
        self._grip = QLabel("⋮⋮", self)
        self._grip.setObjectName("SnDragGrip")
        self._grip.setCursor(Qt.CursorShape.SizeAllCursor)
        self._grip.setToolTip("按住拖动可调整 SmartNote 菜单条位置")
        layout.addWidget(self._grip)

        # Primary dropdown menu button
        self._menu_btn = QToolButton(self)
        self._menu_btn.setObjectName("SnMenuBtn")
        self._menu_btn.setText("SmartNote")
        self._menu_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)

        menu = QMenu(self._menu_btn)
        self._act_sch = QAction("自动跟随当前图纸", menu)
        self._act_sch.setEnabled(False)
        menu.addAction(self._act_sch)
        menu.addSeparator()

        act_add = QAction("➕ 添加 SmartNote 到图纸 (Alt+N)", menu)
        act_add.triggered.connect(self.addRequested.emit)
        menu.addAction(act_add)

        act_edit = QAction("✎ 编辑选中 SmartNote (Alt+E)", menu)
        act_edit.triggered.connect(self.editSelectedRequested.emit)
        menu.addAction(act_edit)

        act_upd_sel = QAction("↻ 更新选中 SmartNote (Alt+U)", menu)
        act_upd_sel.triggered.connect(self.updateSelectedRequested.emit)
        menu.addAction(act_upd_sel)

        act_upd_all = QAction("⟳ 更新图纸全部 SmartNote (Alt+R)", menu)
        act_upd_all.triggered.connect(self.updateAllRequested.emit)
        menu.addAction(act_upd_all)

        act_paste = QAction("📋 粘贴最新卡片到画布 (Ctrl+V)", menu)
        act_paste.triggered.connect(self.pasteLatestRequested.emit)
        menu.addAction(act_paste)

        act_notes_dir = QAction("📝 打开 Markdown 源码目录 (smartnotes)", menu)
        act_notes_dir.triggered.connect(self.openNotesDirRequested.emit)
        menu.addAction(act_notes_dir)

        menu.addSeparator()
        act_bind = QAction("📂 手动指定原理图 (.kicad_sch)...", menu)
        act_bind.triggered.connect(self.selectSchematicRequested.emit)
        menu.addAction(act_bind)

        self._act_watch = QAction("自动监听保存 (watchdog)", menu)
        self._act_watch.setCheckable(True)
        self._act_watch.setChecked(True)
        self._act_watch.toggled.connect(self.watchToggled.emit)
        menu.addAction(self._act_watch)

        self._bg_mode_actions = build_bg_mode_submenu(menu, self.bgModeChanged.emit)

        menu.addSeparator()
        act_reset = QAction("重置菜单条到右上角", menu)
        act_reset.triggered.connect(self.reset_position)
        menu.addAction(act_reset)

        act_hide = QAction("隐藏顶部菜单条（保留托盘）", menu)
        act_hide.triggered.connect(lambda: self.set_dock_enabled(False))
        menu.addAction(act_hide)

        act_quit = QAction("⏻ 退出 SmartNote", menu)
        act_quit.triggered.connect(self.quitRequested.emit)
        menu.addAction(act_quit)

        self._menu_btn.setMenu(menu)
        layout.addWidget(self._menu_btn)

        # Quick one-click buttons right beside the menu
        btn_add = QPushButton("+ 添加", self)
        btn_add.setToolTip("自动绑定当前图纸并添加 SmartNote 卡片 (Alt+N)")
        btn_add.clicked.connect(self.addRequested.emit)
        layout.addWidget(btn_add)

        btn_edit = QPushButton("✎ 编辑", self)
        btn_edit.setToolTip("编辑选中的 SmartNote 卡片 (Alt+E)")
        btn_edit.clicked.connect(self.editSelectedRequested.emit)
        layout.addWidget(btn_edit)

        btn_upd = QPushButton("↻ 更新", self)
        btn_upd.setToolTip("更新选中的 SmartNote 卡片 (Alt+U)；菜单可批量更新全部 (Alt+R)")
        btn_upd.clicked.connect(self.updateSelectedRequested.emit)
        layout.addWidget(btn_upd)

        btn_paste = QPushButton("📋 粘贴", self)
        btn_paste.setToolTip("将最近渲染好的 SmartNote 卡片直接粘贴到 KiCad 画布 (Ctrl+V)")
        btn_paste.clicked.connect(self.pasteLatestRequested.emit)
        layout.addWidget(btn_paste)

        btn_quit = QPushButton("✕", self)
        btn_quit.setObjectName("SnQuitBtn")
        btn_quit.setToolTip("退出 SmartNote")
        btn_quit.clicked.connect(self.quitRequested.emit)
        layout.addWidget(btn_quit)

        self.adjustSize()

        # Lightweight geometry tracker (180ms) to dock seamlessly onto KiCad eeschema
        self._track_timer = QTimer(self)
        self._track_timer.setInterval(180)
        self._track_timer.timeout.connect(self._sync_to_kicad_window)

    @property
    def last_kicad_hwnd(self) -> int:
        return self._last_kicad_window.hwnd if self._last_kicad_window else 0

    @property
    def last_kicad_title(self) -> str:
        return self._last_kicad_window.title if self._last_kicad_window else ""

    @property
    def offset_from_top_right(self) -> tuple[int, int]:
        return (self._offset_from_right, self._offset_from_top)

    def _load_offset_prefs(self) -> None:
        try:
            if self._prefs_path.is_file():
                data = json.loads(self._prefs_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._offset_from_right = int(
                        data.get("offset_from_right", _DEFAULT_OFFSET_FROM_RIGHT)
                    )
                    self._offset_from_top = int(
                        data.get("offset_from_top", _DEFAULT_OFFSET_FROM_TOP)
                    )
        except Exception:
            pass

    def _save_offset_prefs(self) -> None:
        try:
            self._prefs_path.write_text(
                json.dumps(
                    {
                        "offset_from_right": self._offset_from_right,
                        "offset_from_top": self._offset_from_top,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        except Exception:
            pass

    def reset_position(self) -> None:
        """Snap the docked menu bar back to KiCad's upper-right default spot."""
        self._offset_from_right = _DEFAULT_OFFSET_FROM_RIGHT
        self._offset_from_top = _DEFAULT_OFFSET_FROM_TOP
        self._save_offset_prefs()
        self._sync_to_kicad_window()

    def set_offset_from_top_right(self, offset_right: int, offset_top: int) -> None:
        self._offset_from_right = int(offset_right)
        self._offset_from_top = int(offset_top)
        self._save_offset_prefs()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._drag_start_global = event.globalPosition().toPoint()
            self._drag_start_pos = self.pos()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging and (event.buttons() & Qt.MouseButton.LeftButton):
            delta = event.globalPosition().toPoint() - self._drag_start_global
            new_pos = self._drag_start_pos + delta
            self.move(new_pos)
            self._update_offset_from_current_pos()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            self._update_offset_from_current_pos()
            self._save_offset_prefs()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _update_offset_from_current_pos(self) -> None:
        if self._last_kicad_window is None:
            return
        dpr = max(1.0, float(self.devicePixelRatioF()))
        win_right_logical = int(round(self._last_kicad_window.right / dpr))
        win_top_logical = int(round(self._last_kicad_window.top / dpr))
        self._offset_from_right = win_right_logical - self.width() - self.x()
        self._offset_from_top = self.y() - win_top_logical

    def start_tracking(self) -> None:
        self._track_timer.start()

    def stop_tracking(self) -> None:
        self._track_timer.stop()
        self.hide()

    def set_dock_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if not self._enabled:
            self.hide()
        elif not self._suspended:
            self._sync_to_kicad_window()

    @property
    def is_suspended(self) -> bool:
        return self._suspended

    def set_suspended(self, suspended: bool) -> None:
        """Temporarily hide the floating bar while its integrated copy is active inside the editor."""
        self._suspended = bool(suspended)
        if self._suspended:
            if self.isVisible():
                self.hide()
        elif self._enabled:
            self._sync_to_kicad_window()

    def set_schematic_label(self, label: str) -> None:
        self._act_sch.setText(f"当前图纸: {label}")

    def set_watch_checked(self, checked: bool) -> None:
        self._act_watch.blockSignals(True)
        self._act_watch.setChecked(checked)
        self._act_watch.blockSignals(False)

    def set_bg_mode_checked(self, bg_mode: str) -> None:
        resolved = normalize_bg_mode(bg_mode)
        for mode, act in self._bg_mode_actions.items():
            act.blockSignals(True)
            act.setChecked(mode == resolved)
            act.blockSignals(False)

    def _sync_to_kicad_window(self) -> None:
        if self._dragging:
            return
        if not self._enabled or self._suspended:
            if self.isVisible():
                self.hide()
            return

        win = get_foreground_kicad_window()
        if win is None:
            if not self._menu_btn.menu().isVisible() and not self.underMouse():
                if self.isVisible():
                    self.hide()
            return

        self._last_kicad_window = win
        if win.title != self._last_title:
            self._last_title = win.title
            self.kicadTitleChanged.emit(win.title)

        self.adjustSize()
        dpr = max(1.0, float(self.devicePixelRatioF()))
        win_left_logical = int(round(win.left / dpr))
        win_right_logical = int(round(win.right / dpr))
        win_top_logical = int(round(win.top / dpr))
        win_bottom_logical = int(round(win.bottom / dpr))

        x = win_right_logical - self.width() - self._offset_from_right
        y = win_top_logical + self._offset_from_top

        # Keep inside KiCad's window bounds so resizing smaller never pushes bar off-window
        x = max(win_left_logical + 8, min(x, win_right_logical - self.width() - 8))
        y = max(win_top_logical + 4, min(y, win_bottom_logical - self.height() - 8))

        if self.x() != x or self.y() != y:
            self.move(x, y)
        if not self.isVisible():
            self.show()


class EditorIntegratedMenuBar(QWidget):
    """Full-width draggable SmartNote menu bar embedded at the top of `FloatingEditorWindow`.

    Replaces the standalone floating `DockedKiCadMenuBar` while the editor window is
    open so both form one cohesive, movable desktop window without overlapping pills.
    """

    addRequested = Signal()
    editSelectedRequested = Signal()
    updateSelectedRequested = Signal()
    updateAllRequested = Signal()
    pasteLatestRequested = Signal()
    openNotesDirRequested = Signal()
    selectSchematicRequested = Signal()
    watchToggled = Signal(bool)
    bgModeChanged = Signal(str)
    quitRequested = Signal()
    closeEditorRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme: str = "light"
        self._dragging: bool = False
        self._drag_start_global: QPoint = QPoint()
        self._drag_start_win_pos: QPoint = QPoint()

        self.setObjectName("SnEditorHeaderBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(34)
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        self.setToolTip("按住顶部栏空白处可拖动移动 SmartNote 编辑窗")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 3, 6, 3)
        layout.setSpacing(4)

        self._grip = QLabel("⋮⋮", self)
        self._grip.setObjectName("SnEditorDragGrip")
        self._grip.setCursor(Qt.CursorShape.SizeAllCursor)
        self._grip.setToolTip("按住拖动可移动 SmartNote 编辑窗")
        layout.addWidget(self._grip)

        self._menu_btn = QToolButton(self)
        self._menu_btn.setObjectName("SnEditorMenuBtn")
        self._menu_btn.setText("SmartNote")
        self._menu_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._menu_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)

        menu = QMenu(self._menu_btn)
        self._act_sch = QAction("自动跟随当前图纸", menu)
        self._act_sch.setEnabled(False)
        menu.addAction(self._act_sch)
        menu.addSeparator()

        act_add = QAction("➕ 添加 SmartNote 到图纸 (Alt+N)", menu)
        act_add.triggered.connect(self.addRequested.emit)
        menu.addAction(act_add)

        act_edit = QAction("✎ 编辑选中 SmartNote (Alt+E)", menu)
        act_edit.triggered.connect(self.editSelectedRequested.emit)
        menu.addAction(act_edit)

        act_upd_sel = QAction("↻ 更新选中 SmartNote (Alt+U)", menu)
        act_upd_sel.triggered.connect(self.updateSelectedRequested.emit)
        menu.addAction(act_upd_sel)

        act_upd_all = QAction("⟳ 更新图纸全部 SmartNote (Alt+R)", menu)
        act_upd_all.triggered.connect(self.updateAllRequested.emit)
        menu.addAction(act_upd_all)

        act_paste = QAction("📋 粘贴最新卡片到画布 (Ctrl+V)", menu)
        act_paste.triggered.connect(self.pasteLatestRequested.emit)
        menu.addAction(act_paste)

        act_notes_dir = QAction("📝 打开 Markdown 源码目录 (smartnotes)", menu)
        act_notes_dir.triggered.connect(self.openNotesDirRequested.emit)
        menu.addAction(act_notes_dir)

        menu.addSeparator()
        act_bind = QAction("📂 手动指定原理图 (.kicad_sch)...", menu)
        act_bind.triggered.connect(self.selectSchematicRequested.emit)
        menu.addAction(act_bind)

        self._act_watch = QAction("自动监听保存 (watchdog)", menu)
        self._act_watch.setCheckable(True)
        self._act_watch.setChecked(True)
        self._act_watch.toggled.connect(self.watchToggled.emit)
        menu.addAction(self._act_watch)

        self._bg_mode_actions = build_bg_mode_submenu(menu, self.bgModeChanged.emit)

        menu.addSeparator()
        act_quit = QAction("⏻ 退出 SmartNote", menu)
        act_quit.triggered.connect(self.quitRequested.emit)
        menu.addAction(act_quit)

        self._menu_btn.setMenu(menu)
        layout.addWidget(self._menu_btn)

        for label, tip, sig in (
            ("+ 添加", "自动绑定当前图纸并添加 SmartNote 卡片 (Alt+N)", self.addRequested),
            ("✎ 编辑", "编辑选中的 SmartNote 卡片 (Alt+E)", self.editSelectedRequested),
            (
                "↻ 更新",
                "更新选中的 SmartNote 卡片 (Alt+U)；菜单可批量更新全部 (Alt+R)",
                self.updateSelectedRequested,
            ),
            (
                "📋 粘贴",
                "将最近渲染好的 SmartNote 卡片直接粘贴到 KiCad 画布 (Ctrl+V)",
                self.pasteLatestRequested,
            ),
        ):
            btn = QPushButton(label, self)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(tip)
            btn.clicked.connect(sig.emit)
            layout.addWidget(btn)

        layout.addStretch(1)

        self._sch_badge = QLabel("拖动可移动窗口", self)
        self._sch_badge.setObjectName("SnEditorSchBadge")
        self._sch_badge.setCursor(Qt.CursorShape.SizeAllCursor)
        layout.addWidget(self._sch_badge)

        self._btn_close = QPushButton("✕", self)
        self._btn_close.setObjectName("SnEditorCloseBtn")
        self._btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_close.setToolTip("关闭编辑窗（不渲染）")
        self._btn_close.clicked.connect(self.closeEditorRequested.emit)
        layout.addWidget(self._btn_close)

        self.set_theme("light")

    def set_schematic_label(self, label: str) -> None:
        self._act_sch.setText(f"当前图纸: {label}")
        self._sch_badge.setText(label)

    def set_watch_checked(self, checked: bool) -> None:
        self._act_watch.blockSignals(True)
        self._act_watch.setChecked(checked)
        self._act_watch.blockSignals(False)

    def set_bg_mode_checked(self, bg_mode: str) -> None:
        resolved = normalize_bg_mode(bg_mode)
        for mode, act in self._bg_mode_actions.items():
            act.blockSignals(True)
            act.setChecked(mode == resolved)
            act.blockSignals(False)

    def set_theme(self, theme: str) -> None:
        normalized = "dark" if theme == "dark" else "light"
        if normalized == self._theme and self.styleSheet():
            return
        self._theme = normalized
        if normalized == "dark":
            self.setStyleSheet(
                """
                QWidget#SnEditorHeaderBar {
                    background: #1e293b;
                    border-bottom: 1px solid #334155;
                }
                QLabel#SnEditorDragGrip {
                    color: #94a3b8;
                    font-size: 12px;
                    padding: 0 3px 0 2px;
                }
                QLabel#SnEditorSchBadge {
                    color: #94a3b8;
                    font-family: "Segoe UI", "Microsoft YaHei UI", sans-serif;
                    font-size: 11px;
                    padding: 0 6px;
                }
                QToolButton, QPushButton {
                    background: transparent;
                    color: #e2e8f0;
                    border: 1px solid transparent;
                    border-radius: 3px;
                    padding: 2px 7px;
                    font-family: "Segoe UI", "Microsoft YaHei UI", sans-serif;
                    font-size: 11.5px;
                    font-weight: 600;
                }
                QToolButton:hover, QPushButton:hover {
                    background: #334155;
                    border-color: #475569;
                }
                QToolButton#SnEditorMenuBtn {
                    background: #2563eb;
                    color: #ffffff;
                    padding: 2px 8px;
                }
                QToolButton#SnEditorMenuBtn:hover {
                    background: #3b82f6;
                }
                QPushButton#SnEditorCloseBtn {
                    color: #94a3b8;
                    padding: 2px 7px;
                }
                QPushButton#SnEditorCloseBtn:hover {
                    background: #451a1a;
                    color: #f87171;
                    border-color: #7f1d1d;
                }
                """
            )
        else:
            self.setStyleSheet(
                """
                QWidget#SnEditorHeaderBar {
                    background: #e2e8f0;
                    border-bottom: 1px solid #cbd5e1;
                }
                QLabel#SnEditorDragGrip {
                    color: #64748b;
                    font-size: 12px;
                    padding: 0 3px 0 2px;
                }
                QLabel#SnEditorSchBadge {
                    color: #64748b;
                    font-family: "Segoe UI", "Microsoft YaHei UI", sans-serif;
                    font-size: 11px;
                    padding: 0 6px;
                }
                QToolButton, QPushButton {
                    background: transparent;
                    color: #0f172a;
                    border: 1px solid transparent;
                    border-radius: 3px;
                    padding: 2px 7px;
                    font-family: "Segoe UI", "Microsoft YaHei UI", sans-serif;
                    font-size: 11.5px;
                    font-weight: 600;
                }
                QToolButton:hover, QPushButton:hover {
                    background: #cbd5e1;
                    border-color: #94a3b8;
                }
                QToolButton#SnEditorMenuBtn {
                    background: #1e3a8a;
                    color: #ffffff;
                    padding: 2px 8px;
                }
                QToolButton#SnEditorMenuBtn:hover {
                    background: #1d4ed8;
                }
                QPushButton#SnEditorCloseBtn {
                    color: #64748b;
                    padding: 2px 7px;
                }
                QPushButton#SnEditorCloseBtn:hover {
                    background: #fee2e2;
                    color: #dc2626;
                    border-color: #fca5a5;
                }
                """
            )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            win = self.window()
            if win is not None:
                self._dragging = True
                self._drag_start_global = event.globalPosition().toPoint()
                self._drag_start_win_pos = win.pos()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging and (event.buttons() & Qt.MouseButton.LeftButton):
            win = self.window()
            if win is not None:
                delta = event.globalPosition().toPoint() - self._drag_start_global
                win.move(self._drag_start_win_pos + delta)
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            event.accept()
            return
        super().mouseReleaseEvent(event)
