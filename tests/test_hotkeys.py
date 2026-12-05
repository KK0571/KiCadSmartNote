"""Tests for configurable Win32 hotkeys (`src/hotkeys.py`) and `HotkeySettingsDialog`."""

from __future__ import annotations

from pathlib import Path

import pytest

from kicad_smartnote.hotkeys import (
    DEFAULT_HOTKEYS,
    MOD_ALT,
    MOD_CONTROL,
    MOD_NOREPEAT,
    MOD_SHIFT,
    format_hotkey_suffix,
    get_hotkey,
    get_hotkeys,
    load_hotkeys,
    normalize_hotkey_string,
    parse_hotkey_string,
    save_hotkeys,
    set_hotkeys,
)


@pytest.fixture(autouse=True)
def _restore_hotkeys_after_test():
    prev = get_hotkeys()
    yield
    set_hotkeys(prev, persist=False)


class TestHotkeysCore:
    def test_defaults_are_ctrl_alt(self) -> None:
        assert DEFAULT_HOTKEYS == {
            "new_note": "Ctrl+Alt+N",
            "edit_note": "Ctrl+Alt+E",
            "update_selected": "Ctrl+Alt+U",
            "recalc_all": "Ctrl+Alt+R",
        }

    def test_parse_and_normalize_hotkey_strings(self) -> None:
        parsed = parse_hotkey_string("ctrl+alt+n")
        assert parsed == (MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, ord("N"))
        assert normalize_hotkey_string("alt+ctrl+n") == "Ctrl+Alt+N"

        parsed_fn = parse_hotkey_string("F9")
        assert parsed_fn == (MOD_NOREPEAT, 0x78)
        assert normalize_hotkey_string("f9") == "F9"

        parsed_shift = parse_hotkey_string("Shift+Alt+E")
        assert parsed_shift == (MOD_ALT | MOD_SHIFT | MOD_NOREPEAT, ord("E"))
        assert normalize_hotkey_string("Shift+Alt+E") == "Alt+Shift+E"

        # Single non-function key without modifier is rejected
        assert parse_hotkey_string("N") is None
        assert parse_hotkey_string("") is None
        assert normalize_hotkey_string("") == ""

    def test_persistence_preserves_other_prefs(self, tmp_path: Path) -> None:
        prefs = tmp_path / "prefs.json"
        prefs.write_text('{"language": "en_US"}', encoding="utf-8")

        custom = {
            "new_note": "Ctrl+Shift+N",
            "edit_note": "F8",
            "update_selected": "",
            "recalc_all": "Ctrl+Alt+F5",
        }
        save_hotkeys(custom, prefs_path=prefs)
        loaded = load_hotkeys(prefs_path=prefs)
        assert loaded == {
            "new_note": "Ctrl+Shift+N",
            "edit_note": "F8",
            "update_selected": "",
            "recalc_all": "Ctrl+Alt+F5",
        }
        # Ensure existing language pref was preserved
        assert '"language": "en_US"' in prefs.read_text(encoding="utf-8")

    def test_format_hotkey_suffix(self) -> None:
        set_hotkeys({**DEFAULT_HOTKEYS, "update_selected": ""}, persist=False)
        assert get_hotkey("new_note") == "Ctrl+Alt+N"
        assert format_hotkey_suffix("new_note") == " (Ctrl+Alt+N)"
        assert format_hotkey_suffix("update_selected") == ""


class TestHotkeySettingsDialog:
    def test_dialog_validation_save_and_reset(self) -> None:
        from PySide6.QtGui import QKeySequence
        from PySide6.QtWidgets import QApplication

        from kicad_smartnote.ui.hotkey_dialog import HotkeySettingsDialog

        app = QApplication.instance() or QApplication([])
        assert app is not None

        dlg = HotkeySettingsDialog()
        saved: list[dict[str, str]] = []
        dlg.hotkeysSaved.connect(saved.append)

        try:
            # Duplicate shortcut should be rejected
            dlg._edits["new_note"].setKeySequence(QKeySequence("Ctrl+Alt+K"))
            dlg._edits["edit_note"].setKeySequence(QKeySequence("Ctrl+Alt+K"))
            dlg._on_save()
            assert len(saved) == 0
            assert dlg._err_lbl.text() != ""

            # Unique valid shortcuts + one cleared should succeed
            dlg._edits["edit_note"].setKeySequence(QKeySequence("Ctrl+Shift+E"))
            dlg._edits["update_selected"].clear()
            dlg._on_save()
            assert len(saved) == 1
            assert saved[0]["new_note"] == "Ctrl+Alt+K"
            assert saved[0]["edit_note"] == "Ctrl+Shift+E"
            assert saved[0]["update_selected"] == ""

            # Reset defaults restores Ctrl+Alt+N/E/U/R
            dlg._on_reset_defaults()
            assert dlg.current_bindings() == DEFAULT_HOTKEYS
        finally:
            dlg.close()
