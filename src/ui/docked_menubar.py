"""Docked CAD Menu Bar overlay that attaches cleanly to KiCad 9/10 Schematic Editor.

Provides native-feeling menu commands directly inside KiCad's schematic window
(where KiCad 9 does not yet expose an External Plugins menu):
- Dropdown menu `[ SmartNote ▾ ]` with Add, Edit Selected, Update Selected,
  Update All, Select Schematic, Auto-Watch toggle, and Hide.
- One-click quick action buttons `[ + 添加 ]`, `[ ✎ 编辑 ]`, `[ ↻ 更新 ]`.
- Tracks the foreground KiCad Schematic Editor window geometry automatically and
  hides whenever KiCad is minimized or unfocused.
"""

from __future__ import annotations

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QHBoxLayout, QMenu, QPushButton, QToolButton, QWidget

from kicad_bridge.coord_mapper import WindowRect, get_foreground_kicad_window


class DockedKiCadMenuBar(QWidget):
    """Compact always-on-top toolbar strip docked to KiCad 9/10 Schematic Editor."""

    addRequested = Signal()
    editSelectedRequested = Signal()
    updateSelectedRequested = Signal()
    updateAllRequested = Signal()
    selectSchematicRequested = Signal()
    watchToggled = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._enabled = True
        self._last_kicad_window: WindowRect | None = None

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
            """
        )
        self.setObjectName("SmartNoteDockBar")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(3)

        # Primary dropdown menu button
        self._menu_btn = QToolButton(self)
        self._menu_btn.setObjectName("SnMenuBtn")
        self._menu_btn.setText("SmartNote")
        self._menu_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)

        menu = QMenu(self._menu_btn)
        self._act_sch = QAction("未绑定图纸", menu)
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

        menu.addSeparator()
        act_bind = QAction("📂 选择/切换原理图 (.kicad_sch)...", menu)
        act_bind.triggered.connect(self.selectSchematicRequested.emit)
        menu.addAction(act_bind)

        self._act_watch = QAction("自动监听保存 (watchdog)", menu)
        self._act_watch.setCheckable(True)
        self._act_watch.setChecked(True)
        self._act_watch.toggled.connect(self.watchToggled.emit)
        menu.addAction(self._act_watch)

        menu.addSeparator()
        act_hide = QAction("隐藏顶部菜单条（保留托盘）", menu)
        act_hide.triggered.connect(lambda: self.set_dock_enabled(False))
        menu.addAction(act_hide)

        self._menu_btn.setMenu(menu)
        layout.addWidget(self._menu_btn)

        # Quick one-click buttons right beside the menu
        btn_add = QPushButton("+ 添加", self)
        btn_add.setToolTip("添加新的 SmartNote 卡片到图纸 (Alt+N)")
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

        self.adjustSize()

        # Lightweight geometry tracker (180ms) to dock seamlessly onto KiCad eeschema
        self._track_timer = QTimer(self)
        self._track_timer.setInterval(180)
        self._track_timer.timeout.connect(self._sync_to_kicad_window)

    @property
    def last_kicad_hwnd(self) -> int:
        return self._last_kicad_window.hwnd if self._last_kicad_window else 0

    def start_tracking(self) -> None:
        self._track_timer.start()

    def stop_tracking(self) -> None:
        self._track_timer.stop()
        self.hide()

    def set_dock_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if not self._enabled:
            self.hide()
        else:
            self._sync_to_kicad_window()

    def set_schematic_label(self, label: str) -> None:
        self._act_sch.setText(f"图纸: {label}")

    def set_watch_checked(self, checked: bool) -> None:
        self._act_watch.blockSignals(True)
        self._act_watch.setChecked(checked)
        self._act_watch.blockSignals(False)

    def _sync_to_kicad_window(self) -> None:
        if not self._enabled:
            if self.isVisible():
                self.hide()
            return

        win = get_foreground_kicad_window()
        if win is None:
            # Keep visible while user interacts with our own dropdown menu
            if not self._menu_btn.menu().isVisible() and not self.underMouse():
                if self.isVisible():
                    self.hide()
            return

        self._last_kicad_window = win
        # Position neatly along the upper-right of KiCad's toolbar strip (avoiding window min/max/close buttons)
        self.adjustSize()
        dpr = max(1.0, float(self.devicePixelRatioF()))
        win_right_logical = int(round(win.right / dpr))
        win_top_logical = int(round(win.top / dpr))
        x = max(0, win_right_logical - self.width() - 155)
        y = max(0, win_top_logical + 34)
        if self.x() != x or self.y() != y:
            self.move(x, y)
        if not self.isVisible():
            self.show()
