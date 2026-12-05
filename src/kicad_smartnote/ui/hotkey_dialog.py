"""Hotkey customization dialog for KiCad SmartNote.

Allows users to inspect, record, clear, or reset the global Win32 hotkeys
(`new_note`, `edit_note`, `update_selected`, `recalc_all`) with immediate live re-registration.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QKeySequenceEdit,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from kicad_smartnote.hotkeys import (
    DEFAULT_HOTKEYS,
    HOTKEY_ACTION_ORDER,
    get_hotkeys,
    normalize_hotkey_string,
    parse_hotkey_string,
)
from kicad_smartnote.i18n import tr

_ACTION_LABEL_KEYS: dict[str, str] = {
    "new_note": "hotkey.action.new_note",
    "edit_note": "hotkey.action.edit_note",
    "update_selected": "hotkey.action.update_selected",
    "recalc_all": "hotkey.action.recalc_all",
}


class HotkeySettingsDialog(QDialog):
    """Modal/topmost settings dialog for customizing SmartNote global hotkeys."""

    hotkeysSaved = Signal(dict)  # dict[str, str]

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SmartNoteHotkeyDialog")
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.resize(470, 275)
        self.setMinimumWidth(420)

        self.setStyleSheet(
            """
            QDialog#SmartNoteHotkeyDialog {
                background: #f8fafc;
                color: #0f172a;
                font-family: "Segoe UI", "Microsoft YaHei UI", sans-serif;
            }
            QKeySequenceEdit {
                background: #ffffff;
                border: 1px solid #94a3b8;
                border-radius: 4px;
                padding: 4px 8px;
                font-weight: 600;
            }
            QPushButton {
                background: #e2e8f0;
                color: #0f172a;
                border: 1px solid #94a3b8;
                border-radius: 4px;
                padding: 5px 12px;
                font-weight: 600;
            }
            QPushButton:hover {
                background: #cbd5e1;
            }
            QPushButton#SnPrimaryBtn {
                background: #1e3a8a;
                color: #ffffff;
                border-color: #1e3a8a;
            }
            QPushButton#SnPrimaryBtn:hover {
                background: #1d4ed8;
            }
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        self._hint_lbl = QLabel("", self)
        self._hint_lbl.setWordWrap(True)
        self._hint_lbl.setStyleSheet("color: #475569;")
        root.addWidget(self._hint_lbl)

        form = QFormLayout()
        form.setSpacing(8)
        self._labels: dict[str, QLabel] = {}
        self._edits: dict[str, QKeySequenceEdit] = {}
        self._clear_btns: dict[str, QPushButton] = {}

        for action in HOTKEY_ACTION_ORDER:
            lbl = QLabel("", self)
            lbl.setStyleSheet("font-weight: 600;")
            self._labels[action] = lbl

            row_widget = QWidget(self)
            row_layout = QHBoxLayout(row_widget)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(6)

            edit = QKeySequenceEdit(row_widget)
            if hasattr(edit, "setMaximumSequenceLength"):
                edit.setMaximumSequenceLength(1)
            self._edits[action] = edit
            row_layout.addWidget(edit, 1)

            btn_clr = QPushButton("✕", row_widget)
            btn_clr.setFixedWidth(28)
            btn_clr.clicked.connect(lambda checked=False, a=action: self._edits[a].clear())
            self._clear_btns[action] = btn_clr
            row_layout.addWidget(btn_clr)

            form.addRow(lbl, row_widget)

        root.addLayout(form)

        self._err_lbl = QLabel("", self)
        self._err_lbl.setWordWrap(True)
        self._err_lbl.setStyleSheet("color: #dc2626; font-weight: 600;")
        root.addWidget(self._err_lbl)

        btn_row = QHBoxLayout()
        self._btn_reset = QPushButton("", self)
        self._btn_reset.clicked.connect(self._on_reset_defaults)
        btn_row.addWidget(self._btn_reset)
        btn_row.addStretch(1)

        self._btn_cancel = QPushButton("", self)
        self._btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(self._btn_cancel)

        self._btn_save = QPushButton("", self)
        self._btn_save.setObjectName("SnPrimaryBtn")
        self._btn_save.clicked.connect(self._on_save)
        btn_row.addWidget(self._btn_save)
        root.addLayout(btn_row)

        self.retranslate_ui()
        self.load_bindings(get_hotkeys())

    def load_bindings(self, bindings: dict[str, str]) -> None:
        self._err_lbl.setText("")
        for action in HOTKEY_ACTION_ORDER:
            seq_str = str(bindings.get(action, "") or "").strip()
            self._edits[action].setKeySequence(QKeySequence(seq_str) if seq_str else QKeySequence())

    def current_bindings(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for action in HOTKEY_ACTION_ORDER:
            raw = self._edits[action].keySequence().toString(QKeySequence.SequenceFormat.PortableText)
            out[action] = raw.strip()
        return out

    def _on_reset_defaults(self) -> None:
        self.load_bindings(dict(DEFAULT_HOTKEYS))

    def _on_save(self) -> None:
        raw_map = self.current_bindings()
        normalized: dict[str, str] = {}
        seen: dict[str, str] = {}

        for action, raw in raw_map.items():
            if not raw:
                normalized[action] = ""
                continue
            if parse_hotkey_string(raw) is None:
                self._err_lbl.setText(tr("hotkey.err_invalid", combo=raw))
                return
            norm = normalize_hotkey_string(raw)
            if norm in seen:
                self._err_lbl.setText(tr("hotkey.err_duplicate", combo=norm))
                return
            seen[norm] = action
            normalized[action] = norm

        self._err_lbl.setText("")
        self.hotkeysSaved.emit(normalized)
        self.accept()

    def open_dialog(self) -> None:
        self.retranslate_ui()
        self.load_bindings(get_hotkeys())
        self.show()
        self.raise_()
        self.activateWindow()

    def retranslate_ui(self) -> None:
        self.setWindowTitle(tr("hotkey.window_title"))
        self._hint_lbl.setText(tr("hotkey.hint"))
        for action, key in _ACTION_LABEL_KEYS.items():
            self._labels[action].setText(tr(key))
            self._clear_btns[action].setToolTip(tr("hotkey.clear_tip"))
        self._btn_reset.setText(tr("hotkey.reset_btn"))
        self._btn_cancel.setText(tr("hotkey.cancel_btn"))
        self._btn_save.setText(tr("hotkey.save_btn"))
