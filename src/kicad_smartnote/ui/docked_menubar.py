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
import sys
from pathlib import Path

from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QPoint, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QDesktopServices, QGuiApplication, QMouseEvent, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QPushButton, QToolButton, QWidget

from kicad_smartnote import GITHUB_REPO_URL, __version__
from kicad_smartnote.hotkeys import format_hotkey_suffix
from kicad_smartnote.i18n import (
    LANG_AUTO,
    LANG_EN_US,
    LANG_ZH_CN,
    get_language_pref,
    normalize_lang_pref,
    tr,
)
from kicad_smartnote.kicad_bridge.coord_mapper import WindowRect, get_foreground_kicad_window
from kicad_smartnote.kicad_bridge.plugin_installer import render_plugin_icon_png
from kicad_smartnote.kicad_bridge.sexpr_parser import DEFAULT_BG_MODE, normalize_bg_mode

_DEFAULT_OFFSET_FROM_RIGHT = 155
_DEFAULT_OFFSET_FROM_TOP = 34
_PREFS_PATH = Path.home() / ".kicad_smartnote_dock.json"

BG_MODE_MENU_OPTIONS: tuple[tuple[str, str], ...] = (
    ("translucent", "bg.translucent"),
    ("transparent", "bg.transparent"),
    ("solid", "bg.solid"),
)

LANG_MENU_OPTIONS: tuple[tuple[str, str], ...] = (
    (LANG_AUTO, "lang.auto"),
    (LANG_ZH_CN, "lang.zh_CN"),
    (LANG_EN_US, "lang.en_US"),
)


def build_bg_mode_submenu(
    parent_menu: QMenu,
    on_selected: Callable[[str], None],
    *,
    initial_mode: str = DEFAULT_BG_MODE,
) -> dict[str, QAction]:
    """Build a mutually exclusive card-background submenu and return `{mode: QAction}`."""
    submenu = parent_menu.addMenu(tr("bg.submenu"))
    submenu.setObjectName("SnBgModeSubmenu")
    group = QActionGroup(submenu)
    group.setExclusive(True)
    resolved = normalize_bg_mode(initial_mode)
    actions: dict[str, QAction] = {}
    for mode, label_key in BG_MODE_MENU_OPTIONS:
        act = QAction(tr(label_key), submenu)
        act.setCheckable(True)
        act.setChecked(mode == resolved)
        act.triggered.connect(lambda checked=False, m=mode: on_selected(m))
        group.addAction(act)
        submenu.addAction(act)
        actions[mode] = act
    return actions


def retranslate_bg_mode_submenu(actions: dict[str, QAction]) -> None:
    """Update localized labels for an existing background-mode submenu."""
    submenu = None
    for mode, label_key in BG_MODE_MENU_OPTIONS:
        act = actions.get(mode)
        if act is not None:
            act.setText(tr(label_key))
            if submenu is None and isinstance(act.parent(), QMenu):
                submenu = act.parent()
    if submenu is not None:
        submenu.setTitle(tr("bg.submenu"))


def build_language_submenu(
    parent_menu: QMenu,
    on_selected: Callable[[str], None],
    *,
    initial_pref: str | None = None,
) -> dict[str, QAction]:
    """Build a mutually exclusive Language submenu and return `{pref: QAction}`."""
    submenu = parent_menu.addMenu(tr("lang.submenu"))
    submenu.setObjectName("SnLanguageSubmenu")
    group = QActionGroup(submenu)
    group.setExclusive(True)
    resolved = normalize_lang_pref(initial_pref if initial_pref is not None else get_language_pref())
    actions: dict[str, QAction] = {}
    for pref, label_key in LANG_MENU_OPTIONS:
        act = QAction(tr(label_key), submenu)
        act.setCheckable(True)
        act.setChecked(pref == resolved)
        act.triggered.connect(lambda checked=False, p=pref: on_selected(p))
        group.addAction(act)
        submenu.addAction(act)
        actions[pref] = act
    return actions


def retranslate_language_submenu(actions: dict[str, QAction]) -> None:
    """Update localized labels for an existing language submenu."""
    submenu = None
    for pref, label_key in LANG_MENU_OPTIONS:
        act = actions.get(pref)
        if act is not None:
            act.setText(tr(label_key))
            if submenu is None and isinstance(act.parent(), QMenu):
                submenu = act.parent()
    if submenu is not None:
        submenu.setTitle(tr("lang.submenu"))


def load_brand_logo_pixmap(logical_size: int = 18) -> QPixmap | None:
    """Load a crisp HiDPI brand logo `QPixmap` scaled to `logical_size` logical pixels."""
    try:
        raw = render_plugin_icon_png(128)
        if not raw:
            return None
        pm = QPixmap()
        if not pm.loadFromData(raw, "PNG") or pm.isNull():
            return None
        pixel_size = max(16, int(logical_size) * 2)
        scaled = pm.scaled(
            pixel_size,
            pixel_size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        scaled.setDevicePixelRatio(2.0)
        return scaled
    except Exception:
        return None


def open_github_repo() -> bool:
    """Open the official KiCad SmartNote GitHub repository in the default web browser."""
    return bool(QDesktopServices.openUrl(QUrl(GITHUB_REPO_URL)))


@dataclass(frozen=True)
class HelpSubmenuHandles:
    submenu: QMenu
    act_templates: QAction
    act_syntax: QAction
    act_about: QAction
    act_github: QAction


def build_help_submenu(
    parent_menu: QMenu,
    on_templates: Callable[[], None],
    on_syntax: Callable[[], None],
    on_about: Callable[[], None] | None = None,
    on_github: Callable[[], None] | None = None,
) -> HelpSubmenuHandles:
    """Build the Help & Templates submenu including Version/About and GitHub Repository."""
    submenu = parent_menu.addMenu(tr("menu.help_submenu"))
    submenu.setObjectName("SnHelpSubmenu")
    act_tpl = QAction(tr("menu.help_templates"), submenu)
    act_tpl.triggered.connect(lambda checked=False: on_templates())
    submenu.addAction(act_tpl)

    act_syn = QAction(tr("menu.help_syntax"), submenu)
    act_syn.triggered.connect(lambda checked=False: on_syntax())
    submenu.addAction(act_syn)

    submenu.addSeparator()

    act_about = QAction(tr("menu.help_about", version=__version__), submenu)
    if on_about is not None:
        act_about.triggered.connect(lambda checked=False: on_about())
    submenu.addAction(act_about)

    act_github = QAction(tr("menu.help_github"), submenu)
    github_handler = on_github if on_github is not None else open_github_repo
    act_github.triggered.connect(lambda checked=False: github_handler())
    submenu.addAction(act_github)

    return HelpSubmenuHandles(
        submenu=submenu,
        act_templates=act_tpl,
        act_syntax=act_syn,
        act_about=act_about,
        act_github=act_github,
    )


def retranslate_help_submenu(handles: HelpSubmenuHandles) -> None:
    handles.submenu.setTitle(tr("menu.help_submenu"))
    handles.act_templates.setText(tr("menu.help_templates"))
    handles.act_syntax.setText(tr("menu.help_syntax"))
    handles.act_about.setText(tr("menu.help_about", version=__version__))
    handles.act_github.setText(tr("menu.help_github"))


class DockedKiCadMenuBar(QWidget):
    """Draggable compact toolbar strip docked to KiCad 9/10 Schematic Editor."""

    addRequested = Signal()
    editSelectedRequested = Signal()
    updateSelectedRequested = Signal()
    updateAllRequested = Signal()
    pasteLatestRequested = Signal()
    openNotesDirRequested = Signal()
    exportNotesRequested = Signal()
    openTemplatesRequested = Signal()
    openSyntaxHelpRequested = Signal()
    openAboutRequested = Signal()
    hotkeySettingsRequested = Signal()
    selectSchematicRequested = Signal()
    watchToggled = Signal(bool)
    bgModeChanged = Signal(str)
    languageChanged = Signal(str)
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
        self._schematic_label: str = ""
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
            QLabel#SnBrandLogo {
                background: transparent;
                padding: 0 1px 0 2px;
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

        # Leftmost brand logo
        self._logo_label = QLabel(self)
        self._logo_label.setObjectName("SnBrandLogo")
        self._logo_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._logo_label.setFixedSize(20, 20)
        self._logo_label.setCursor(Qt.CursorShape.SizeAllCursor)
        logo_pm = load_brand_logo_pixmap(18)
        if logo_pm is not None:
            self._logo_label.setPixmap(logo_pm)
        else:
            self._logo_label.setVisible(False)
        layout.addWidget(self._logo_label)

        # Left drag grip for easy repositioning
        self._grip = QLabel("⋮⋮", self)
        self._grip.setObjectName("SnDragGrip")
        self._grip.setCursor(Qt.CursorShape.SizeAllCursor)
        layout.addWidget(self._grip)

        # Primary dropdown menu button
        self._menu_btn = QToolButton(self)
        self._menu_btn.setObjectName("SnMenuBtn")
        self._menu_btn.setText("SmartNote")
        self._menu_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)

        menu = QMenu(self._menu_btn)
        self._act_sch = QAction("", menu)
        self._act_sch.setEnabled(False)
        menu.addAction(self._act_sch)
        menu.addSeparator()

        self._act_add = QAction("", menu)
        self._act_add.triggered.connect(self.addRequested.emit)
        menu.addAction(self._act_add)

        self._act_edit = QAction("", menu)
        self._act_edit.triggered.connect(self.editSelectedRequested.emit)
        menu.addAction(self._act_edit)

        self._act_upd_sel = QAction("", menu)
        self._act_upd_sel.triggered.connect(self.updateSelectedRequested.emit)
        menu.addAction(self._act_upd_sel)

        self._act_upd_all = QAction("", menu)
        self._act_upd_all.triggered.connect(self.updateAllRequested.emit)
        menu.addAction(self._act_upd_all)

        self._act_paste = QAction("", menu)
        self._act_paste.triggered.connect(self.pasteLatestRequested.emit)
        menu.addAction(self._act_paste)

        self._act_notes_dir = QAction("", menu)
        self._act_notes_dir.triggered.connect(self.openNotesDirRequested.emit)
        menu.addAction(self._act_notes_dir)

        self._act_export_notes = QAction("", menu)
        self._act_export_notes.triggered.connect(self.exportNotesRequested.emit)
        menu.addAction(self._act_export_notes)

        menu.addSeparator()
        self._act_bind = QAction("", menu)
        self._act_bind.triggered.connect(self.selectSchematicRequested.emit)
        menu.addAction(self._act_bind)

        self._act_watch = QAction("", menu)
        self._act_watch.setCheckable(True)
        self._act_watch.setChecked(True)
        self._act_watch.toggled.connect(self.watchToggled.emit)
        menu.addAction(self._act_watch)

        self._bg_mode_actions = build_bg_mode_submenu(menu, self.bgModeChanged.emit)
        self._lang_actions = build_language_submenu(menu, self.languageChanged.emit)

        self._act_hotkeys = QAction("", menu)
        self._act_hotkeys.triggered.connect(self.hotkeySettingsRequested.emit)
        menu.addAction(self._act_hotkeys)

        self._help_handles = build_help_submenu(
            menu,
            self.openTemplatesRequested.emit,
            self.openSyntaxHelpRequested.emit,
            self.openAboutRequested.emit,
        )

        menu.addSeparator()
        self._act_reset = QAction("", menu)
        self._act_reset.triggered.connect(self.reset_position)
        menu.addAction(self._act_reset)

        self._act_hide = QAction("", menu)
        self._act_hide.triggered.connect(lambda: self.set_dock_enabled(False))
        menu.addAction(self._act_hide)

        self._act_quit = QAction("", menu)
        self._act_quit.triggered.connect(self.quitRequested.emit)
        menu.addAction(self._act_quit)

        self._menu_btn.setMenu(menu)
        layout.addWidget(self._menu_btn)

        # Quick one-click buttons right beside the menu
        self._btn_add = QPushButton("", self)
        self._btn_add.clicked.connect(self.addRequested.emit)
        layout.addWidget(self._btn_add)

        self._btn_edit = QPushButton("", self)
        self._btn_edit.clicked.connect(self.editSelectedRequested.emit)
        layout.addWidget(self._btn_edit)

        self._btn_upd = QPushButton("", self)
        self._btn_upd.clicked.connect(self.updateSelectedRequested.emit)
        layout.addWidget(self._btn_upd)

        self._btn_paste = QPushButton("", self)
        self._btn_paste.clicked.connect(self.pasteLatestRequested.emit)
        layout.addWidget(self._btn_paste)

        self._btn_quit = QPushButton("✕", self)
        self._btn_quit.setObjectName("SnQuitBtn")
        self._btn_quit.clicked.connect(self.quitRequested.emit)
        layout.addWidget(self._btn_quit)

        self.retranslate_ui()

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
        self._schematic_label = label
        self._act_sch.setText(
            tr("menu.current_sch", label=label) if label else tr("menu.auto_follow_sch")
        )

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

    def set_language_checked(self, pref: str) -> None:
        resolved = normalize_lang_pref(pref)
        for lang_pref, act in self._lang_actions.items():
            act.blockSignals(True)
            act.setChecked(lang_pref == resolved)
            act.blockSignals(False)

    def retranslate_ui(self) -> None:
        hk_new = format_hotkey_suffix("new_note")
        hk_edit = format_hotkey_suffix("edit_note")
        hk_upd = format_hotkey_suffix("update_selected")
        hk_all = format_hotkey_suffix("recalc_all")

        self._logo_label.setToolTip(f"KiCad SmartNote v{__version__}")
        self._grip.setToolTip(tr("dock.grip_tip"))
        self.set_schematic_label(self._schematic_label)
        self._act_add.setText(tr("menu.add_note", hk=hk_new))
        self._act_edit.setText(tr("menu.edit_selected", hk=hk_edit))
        self._act_upd_sel.setText(tr("menu.update_selected", hk=hk_upd))
        self._act_upd_all.setText(tr("menu.update_all", hk=hk_all))
        self._act_paste.setText(tr("menu.paste_latest"))
        self._act_notes_dir.setText(tr("menu.open_notes_dir"))
        self._act_export_notes.setText(tr("menu.export_notes"))
        self._act_bind.setText(tr("menu.select_sch"))
        self._act_watch.setText(tr("menu.auto_watch"))
        self._act_hotkeys.setText(tr("menu.hotkey_settings"))
        self._act_reset.setText(tr("menu.reset_bar_pos"))
        self._act_hide.setText(tr("menu.hide_dock_bar"))
        self._act_quit.setText(tr("menu.quit"))
        retranslate_bg_mode_submenu(self._bg_mode_actions)
        retranslate_language_submenu(self._lang_actions)
        retranslate_help_submenu(self._help_handles)
        self.set_language_checked(get_language_pref())

        self._btn_add.setText(tr("btn.add"))
        self._btn_add.setToolTip(tr("btn.add_tip", hk=hk_new))
        self._btn_edit.setText(tr("btn.edit"))
        self._btn_edit.setToolTip(tr("btn.edit_tip", hk=hk_edit))
        self._btn_upd.setText(tr("btn.update"))
        self._btn_upd.setToolTip(tr("btn.update_tip", hk=hk_upd, hk_all=hk_all))
        self._btn_paste.setText(tr("btn.paste"))
        self._btn_paste.setToolTip(tr("btn.paste_tip"))
        self._btn_quit.setToolTip(tr("btn.quit_tip"))
        self.adjustSize()
        if self.isVisible():
            self._sync_to_kicad_window()

    def _sync_to_kicad_window(self) -> None:
        if self._dragging:
            return
        if not self._enabled or self._suspended:
            if self.isVisible():
                self.hide()
            return

        # On Linux / macOS (where cross-process window tracking is restricted by Wayland/OS),
        # keep the bar visible as a draggable always-on-top floating pill on the primary screen.
        if sys.platform != "win32":
            self.adjustSize()
            if not self.isVisible():
                screen = QGuiApplication.primaryScreen()
                if screen is not None:
                    avail = screen.availableGeometry()
                    x = max(avail.left() + 8, avail.right() - self.width() - 24)
                    y = max(avail.top() + 8, avail.top() + 48)
                    if self.pos().isNull():
                        self.move(x, y)
                self.show()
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
    exportNotesRequested = Signal()
    openTemplatesRequested = Signal()
    openSyntaxHelpRequested = Signal()
    openAboutRequested = Signal()
    hotkeySettingsRequested = Signal()
    selectSchematicRequested = Signal()
    watchToggled = Signal(bool)
    bgModeChanged = Signal(str)
    languageChanged = Signal(str)
    quitRequested = Signal()
    closeEditorRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme: str = "light"
        self._schematic_label: str = ""
        self._dragging: bool = False
        self._drag_start_global: QPoint = QPoint()
        self._drag_start_win_pos: QPoint = QPoint()

        self.setObjectName("SnEditorHeaderBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(34)
        self.setCursor(Qt.CursorShape.SizeAllCursor)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 3, 6, 3)
        layout.setSpacing(4)

        # Leftmost brand logo
        self._logo_label = QLabel(self)
        self._logo_label.setObjectName("SnEditorBrandLogo")
        self._logo_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._logo_label.setFixedSize(22, 22)
        self._logo_label.setCursor(Qt.CursorShape.SizeAllCursor)
        logo_pm = load_brand_logo_pixmap(20)
        if logo_pm is not None:
            self._logo_label.setPixmap(logo_pm)
        else:
            self._logo_label.setVisible(False)
        layout.addWidget(self._logo_label)

        self._grip = QLabel("⋮⋮", self)
        self._grip.setObjectName("SnEditorDragGrip")
        self._grip.setCursor(Qt.CursorShape.SizeAllCursor)
        layout.addWidget(self._grip)

        self._menu_btn = QToolButton(self)
        self._menu_btn.setObjectName("SnEditorMenuBtn")
        self._menu_btn.setText("SmartNote")
        self._menu_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._menu_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)

        menu = QMenu(self._menu_btn)
        self._act_sch = QAction("", menu)
        self._act_sch.setEnabled(False)
        menu.addAction(self._act_sch)
        menu.addSeparator()

        self._act_add = QAction("", menu)
        self._act_add.triggered.connect(self.addRequested.emit)
        menu.addAction(self._act_add)

        self._act_edit = QAction("", menu)
        self._act_edit.triggered.connect(self.editSelectedRequested.emit)
        menu.addAction(self._act_edit)

        self._act_upd_sel = QAction("", menu)
        self._act_upd_sel.triggered.connect(self.updateSelectedRequested.emit)
        menu.addAction(self._act_upd_sel)

        self._act_upd_all = QAction("", menu)
        self._act_upd_all.triggered.connect(self.updateAllRequested.emit)
        menu.addAction(self._act_upd_all)

        self._act_paste = QAction("", menu)
        self._act_paste.triggered.connect(self.pasteLatestRequested.emit)
        menu.addAction(self._act_paste)

        self._act_notes_dir = QAction("", menu)
        self._act_notes_dir.triggered.connect(self.openNotesDirRequested.emit)
        menu.addAction(self._act_notes_dir)

        self._act_export_notes = QAction("", menu)
        self._act_export_notes.triggered.connect(self.exportNotesRequested.emit)
        menu.addAction(self._act_export_notes)

        menu.addSeparator()
        self._act_bind = QAction("", menu)
        self._act_bind.triggered.connect(self.selectSchematicRequested.emit)
        menu.addAction(self._act_bind)

        self._act_watch = QAction("", menu)
        self._act_watch.setCheckable(True)
        self._act_watch.setChecked(True)
        self._act_watch.toggled.connect(self.watchToggled.emit)
        menu.addAction(self._act_watch)

        self._bg_mode_actions = build_bg_mode_submenu(menu, self.bgModeChanged.emit)
        self._lang_actions = build_language_submenu(menu, self.languageChanged.emit)

        self._act_hotkeys = QAction("", menu)
        self._act_hotkeys.triggered.connect(self.hotkeySettingsRequested.emit)
        menu.addAction(self._act_hotkeys)

        self._help_handles = build_help_submenu(
            menu,
            self.openTemplatesRequested.emit,
            self.openSyntaxHelpRequested.emit,
            self.openAboutRequested.emit,
        )

        menu.addSeparator()
        self._act_quit = QAction("", menu)
        self._act_quit.triggered.connect(self.quitRequested.emit)
        menu.addAction(self._act_quit)

        self._menu_btn.setMenu(menu)
        layout.addWidget(self._menu_btn)

        self._quick_buttons: list[tuple[QPushButton, str, str]] = []
        for label_key, tip_key, sig in (
            ("btn.add", "btn.add_tip", self.addRequested),
            ("btn.edit", "btn.edit_tip", self.editSelectedRequested),
            ("btn.update", "btn.update_tip", self.updateSelectedRequested),
            ("btn.paste", "btn.paste_tip", self.pasteLatestRequested),
            ("btn.help", "btn.help_tip", self.openTemplatesRequested),
        ):
            btn = QPushButton("", self)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(sig.emit)
            layout.addWidget(btn)
            self._quick_buttons.append((btn, label_key, tip_key))

        layout.addStretch(1)

        self._sch_badge = QLabel("", self)
        self._sch_badge.setObjectName("SnEditorSchBadge")
        self._sch_badge.setCursor(Qt.CursorShape.SizeAllCursor)
        layout.addWidget(self._sch_badge)

        self._btn_close = QPushButton("✕", self)
        self._btn_close.setObjectName("SnEditorCloseBtn")
        self._btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_close.clicked.connect(self.closeEditorRequested.emit)
        layout.addWidget(self._btn_close)

        self.retranslate_ui()
        self.set_theme("light")

    def set_schematic_label(self, label: str) -> None:
        self._schematic_label = label
        if label:
            self._act_sch.setText(tr("menu.current_sch", label=label))
            self._sch_badge.setText(label)
        else:
            self._act_sch.setText(tr("menu.auto_follow_sch"))
            self._sch_badge.setText(tr("editor_bar.drag_hint"))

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

    def set_language_checked(self, pref: str) -> None:
        resolved = normalize_lang_pref(pref)
        for lang_pref, act in self._lang_actions.items():
            act.blockSignals(True)
            act.setChecked(lang_pref == resolved)
            act.blockSignals(False)

    def retranslate_ui(self) -> None:
        hk_new = format_hotkey_suffix("new_note")
        hk_edit = format_hotkey_suffix("edit_note")
        hk_upd = format_hotkey_suffix("update_selected")
        hk_all = format_hotkey_suffix("recalc_all")

        self.setToolTip(tr("editor_bar.header_tip"))
        self._logo_label.setToolTip(f"KiCad SmartNote v{__version__}")
        self._grip.setToolTip(tr("editor_bar.grip_tip"))
        self.set_schematic_label(self._schematic_label)
        self._act_add.setText(tr("menu.add_note", hk=hk_new))
        self._act_edit.setText(tr("menu.edit_selected", hk=hk_edit))
        self._act_upd_sel.setText(tr("menu.update_selected", hk=hk_upd))
        self._act_upd_all.setText(tr("menu.update_all", hk=hk_all))
        self._act_paste.setText(tr("menu.paste_latest"))
        self._act_notes_dir.setText(tr("menu.open_notes_dir"))
        self._act_export_notes.setText(tr("menu.export_notes"))
        self._act_bind.setText(tr("menu.select_sch"))
        self._act_watch.setText(tr("menu.auto_watch"))
        self._act_hotkeys.setText(tr("menu.hotkey_settings"))
        self._act_quit.setText(tr("menu.quit"))
        retranslate_bg_mode_submenu(self._bg_mode_actions)
        retranslate_language_submenu(self._lang_actions)
        retranslate_help_submenu(self._help_handles)
        self.set_language_checked(get_language_pref())
        tip_kwargs = {
            "btn.add_tip": {"hk": hk_new},
            "btn.edit_tip": {"hk": hk_edit},
            "btn.update_tip": {"hk": hk_upd, "hk_all": hk_all},
        }
        for btn, label_key, tip_key in self._quick_buttons:
            btn.setText(tr(label_key))
            btn.setToolTip(tr(tip_key, **tip_kwargs.get(tip_key, {})))
        self._btn_close.setToolTip(tr("editor_bar.close_tip"))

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
                QLabel#SnEditorBrandLogo {
                    background: transparent;
                    padding: 0 1px 0 2px;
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
                QLabel#SnEditorBrandLogo {
                    background: transparent;
                    padding: 0 1px 0 2px;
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
