"""Tests for bilingual (zh_CN / en_US) localization and live UI retranslation."""

from __future__ import annotations

from pathlib import Path

import pytest

from kicad_smartnote.i18n import (
    LANG_AUTO,
    LANG_EN_US,
    LANG_ZH_CN,
    STRINGS,
    get_default_new_card_template,
    get_editor_locale_dict,
    get_language,
    get_language_pref,
    load_language_pref,
    normalize_lang_pref,
    save_language_pref,
    set_language,
    tr,
)


@pytest.fixture(autouse=True)
def _restore_language_after_test():
    prev_pref = get_language_pref()
    yield
    set_language(prev_pref, persist=False)


class TestI18nCore:
    def test_zh_and_en_have_identical_keys(self) -> None:
        zh_keys = set(STRINGS[LANG_ZH_CN].keys())
        en_keys = set(STRINGS[LANG_EN_US].keys())
        assert zh_keys == en_keys
        assert len(zh_keys) >= 50

    def test_normalize_lang_pref(self) -> None:
        assert normalize_lang_pref("auto") == LANG_AUTO
        assert normalize_lang_pref("system") == LANG_AUTO
        assert normalize_lang_pref(None) == LANG_AUTO
        assert normalize_lang_pref("zh") == LANG_ZH_CN
        assert normalize_lang_pref("zh-CN") == LANG_ZH_CN
        assert normalize_lang_pref("zh_TW") == LANG_ZH_CN
        assert normalize_lang_pref("en") == LANG_EN_US
        assert normalize_lang_pref("en-US") == LANG_EN_US
        assert normalize_lang_pref("fr_FR") == LANG_AUTO

    def test_persistence_roundtrip(self, tmp_path: Path) -> None:
        prefs = tmp_path / "prefs.json"
        assert load_language_pref(prefs) == LANG_AUTO

        save_language_pref(LANG_EN_US, prefs)
        assert load_language_pref(prefs) == LANG_EN_US

        save_language_pref(LANG_ZH_CN, prefs)
        assert load_language_pref(prefs) == LANG_ZH_CN

        save_language_pref(LANG_AUTO, prefs)
        assert load_language_pref(prefs) == LANG_AUTO

    def test_tr_and_editor_locale_bundle(self) -> None:
        set_language(LANG_ZH_CN, persist=False)
        assert get_language() == LANG_ZH_CN
        assert tr("btn.add") == "+ 添加"
        assert "当前图纸: demo.kicad_sch" == tr("menu.current_sch", label="demo.kicad_sch")
        assert "设计参数校验" in get_default_new_card_template()
        zh_web = get_editor_locale_dict()
        assert zh_web["lang"] == "zh-CN"
        assert zh_web["commitBtn"] == "完成渲染"

        set_language(LANG_EN_US, persist=False)
        assert get_language() == LANG_EN_US
        assert tr("btn.add") == "+ Add"
        assert "Schematic: demo.kicad_sch" == tr("menu.current_sch", label="demo.kicad_sch")
        assert "Design Calculation" in get_default_new_card_template()
        en_web = get_editor_locale_dict()
        assert en_web["lang"] == "en-US"
        assert en_web["commitBtn"] == "Finish Render"


class TestI18nLiveUiRetranslation:
    def test_docked_and_editor_menubars_retranslate_live(self, tmp_path: Path) -> None:
        from PySide6.QtWidgets import QApplication

        from kicad_smartnote.ui.docked_menubar import DockedKiCadMenuBar, EditorIntegratedMenuBar

        app = QApplication.instance() or QApplication([])
        assert app is not None

        set_language(LANG_ZH_CN, persist=False)
        dock = DockedKiCadMenuBar(prefs_path=tmp_path / "dock.json")
        editor_bar = EditorIntegratedMenuBar()

        try:
            assert dock._btn_add.text() == "+ 添加"
            assert editor_bar._quick_buttons[0][0].text() == "+ 添加"

            emitted: list[str] = []
            dock.languageChanged.connect(emitted.append)
            dock._lang_actions[LANG_EN_US].trigger()
            assert emitted == [LANG_EN_US]

            set_language(LANG_EN_US, persist=False)
            dock.retranslate_ui()
            editor_bar.retranslate_ui()

            assert dock._btn_add.text() == "+ Add"
            assert dock._btn_edit.text() == "✎ Edit"
            assert dock._lang_actions[LANG_EN_US].isChecked()
            assert editor_bar._quick_buttons[0][0].text() == "+ Add"
            assert editor_bar._lang_actions[LANG_EN_US].isChecked()
        finally:
            dock.close()
            editor_bar.close()
