"""Tests for SmartNote Help & Formula Template dialog and Project Notes Markdown export."""

from __future__ import annotations

import shutil
import struct
import zlib
from pathlib import Path

from kicad_smartnote.i18n import LANG_EN_US, LANG_ZH_CN, get_language_pref, set_language
from kicad_smartnote.kicad_bridge.markdown_sync import (
    export_project_notes_markdown,
    find_project_root,
    write_note_markdown,
)
from kicad_smartnote.kicad_bridge.sexpr_parser import (
    PNG_SIGNATURE,
    SchematicDocument,
    SmartNoteMeta,
    build_png_chunk,
    embed_smartnote_meta,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
RECTIFIER_DIR = Path(__file__).resolve().parent / "rectifier"

# Minimal 1x1 valid RGBA PNG for fast test fixtures without QtWebEngine
_MINIMAL_PNG = (
    PNG_SIGNATURE
    + build_png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
    + build_png_chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00\xff"))
    + build_png_chunk(b"IEND", b"")
)


class TestProjectNotesExport:
    def test_find_project_root_locates_kicad_pro(self, tmp_path: Path) -> None:
        proj = tmp_path / "MyBoard"
        sub = proj / "sheets"
        sub.mkdir(parents=True)
        (proj / "MyBoard.kicad_pro").write_text("{}", encoding="utf-8")
        sub_sch = sub / "power.kicad_sch"
        sub_sch.write_text("(kicad_sch)", encoding="utf-8")

        root, name = find_project_root(sub_sch)
        assert root == proj.resolve()
        assert name == "MyBoard"

    def test_export_aggregates_multi_sheet_and_evaluates_formulas(self, tmp_path: Path) -> None:
        proj = tmp_path / "DemoProj"
        proj.mkdir()
        (proj / "DemoProj.kicad_pro").write_text("{}", encoding="utf-8")

        # Copy sample schematic + sub_power schematic into project
        main_sch = proj / "DemoProj.kicad_sch"
        sub_sch = proj / "sub_power.kicad_sch"
        shutil.copy2(FIXTURES_DIR / "sample.kicad_sch", main_sch)
        shutil.copy2(FIXTURES_DIR / "sub_power.kicad_sch", sub_sch)

        # Insert one SmartNote in main_sch and one in sub_sch
        doc1 = SchematicDocument.load(main_sch)
        meta1 = SmartNoteMeta(
            note_id="11111111-aaaa-bbbb-cccc-000000000001",
            name="RC滤波计算",
            source="### RC 滤波\n\n$f_c =$ {{ 1 / (2 * pi * R11 * C8) | unit('kHz', 2) }}",
        )
        doc1.upsert_smartnote(
            note_id=meta1.note_id,
            x=100.0,
            y=100.0,
            scale=0.35,
            png_bytes=embed_smartnote_meta(_MINIMAL_PNG, meta1),
            meta=meta1,
        )
        doc1.save()

        doc2 = SchematicDocument.load(sub_sch)
        meta2 = SmartNoteMeta(
            note_id="22222222-aaaa-bbbb-cccc-000000000002",
            name="分压网络",
            source="### 分压比\n\nRatio = {{ R11 / (R11 + R12) | pct(2) }}",
        )
        doc2.upsert_smartnote(
            note_id=meta2.note_id,
            x=120.0,
            y=80.0,
            scale=0.35,
            png_bytes=embed_smartnote_meta(_MINIMAL_PNG, meta2),
            meta=meta2,
        )
        doc2.save()

        # Also add an unplaced standalone markdown note under smartnotes/
        write_note_markdown(
            main_sch,
            note_id="33333333-aaaa-bbbb-cccc-000000000003",
            name="设计备忘",
            source="### 备忘\n\n并联阻值: {{ par(R11, R12) | unit('kΩ', 2) }}",
        )

        # Export from sub_sch — should still resolve root to `proj` and output `DemoProj_DesignNotes.md`
        res = export_project_notes_markdown(sub_sch, lang=LANG_ZH_CN)
        assert res.project_root == proj.resolve()
        assert res.output_path == proj.resolve() / "DemoProj_DesignNotes.md"
        assert res.output_path.is_file()
        assert res.schematic_count == 2
        assert res.note_count == 3

        md_text = res.output_path.read_text(encoding="utf-8")
        assert "# DemoProj — 设计笔记汇总" in md_text
        assert "15.92 kHz" in md_text
        assert "33.33%" in md_text
        assert "6.67 kΩ" in md_text
        assert "DemoProj.kicad_sch" in md_text
        assert "sub_power.kicad_sch" in md_text

        # English export
        out_en = proj / "DemoProj_EN.md"
        res_en = export_project_notes_markdown(main_sch, output_path=out_en, lang=LANG_EN_US)
        en_text = res_en.output_path.read_text(encoding="utf-8")
        assert "# DemoProj — Design Notes Summary" in en_text
        assert "## Table of Contents" in en_text
        assert "**Referenced Components**" in en_text


class TestHelpDialog:
    def test_help_dialog_templates_signals_and_retranslation(self) -> None:
        from PySide6.QtWidgets import QApplication

        from kicad_smartnote.ui.help_dialog import FORMULA_TEMPLATES, SmartNoteHelpDialog

        app = QApplication.instance() or QApplication([])
        assert app is not None

        prev_pref = get_language_pref()
        try:
            set_language(LANG_ZH_CN, persist=False)
            dlg = SmartNoteHelpDialog()
            inserted: list[str] = []
            created: list[tuple[str, str]] = []
            dlg.insertTextRequested.connect(inserted.append)
            dlg.newCardRequested.connect(lambda n, s: created.append((n, s)))

            assert dlg._tpl_list.count() == len(FORMULA_TEMPLATES)
            assert "帮助与公式模板" in dlg.windowTitle()

            dlg._tpl_list.setCurrentRow(1)  # DC-DC template
            dlg._on_insert_template()
            dlg._on_new_card_from_template()
            assert len(inserted) == 1
            assert "V_{OUT}" in inserted[0]
            assert len(created) == 1
            assert created[0][0] == FORMULA_TEMPLATES[1].name_zh

            # Live switch to English
            set_language(LANG_EN_US, persist=False)
            dlg.retranslate_ui()
            assert "Help & Formula Templates" in dlg.windowTitle()
            assert dlg._btn_tpl_insert.text() == "Insert into Editor"
            assert dlg._tabs.count() == 5
            assert "Version & About" in dlg._tabs.tabText(4)
            dlg.close()
        finally:
            set_language(prev_pref, persist=False)

    def test_about_tab_version_check_and_github_links(self) -> None:
        from PySide6.QtWidgets import QApplication

        from kicad_smartnote import GITHUB_REPO_URL, __version__
        from kicad_smartnote.ui.help_dialog import (
            SmartNoteHelpDialog,
            is_newer_version,
            parse_version_tuple,
        )

        assert parse_version_tuple("v0.5.0") == (0, 5, 0)
        assert parse_version_tuple("0.5.1-rc1") == (0, 5, 1)
        assert is_newer_version("v0.5.1", "0.5.0") is True
        assert is_newer_version("v0.5.0", "0.5.0") is False
        assert is_newer_version("v0.4.3", "0.5.0") is False

        app = QApplication.instance() or QApplication([])
        assert app is not None

        prev_pref = get_language_pref()
        try:
            set_language(LANG_ZH_CN, persist=False)
            dlg = SmartNoteHelpDialog()
            assert dlg._tabs.count() == 5
            assert f"v{__version__}" in dlg._about_ver_badge.text()
            assert GITHUB_REPO_URL in dlg._about_v_repo.text()
            assert GITHUB_REPO_URL in dlg._footer_repo_lbl.text()

            # Simulate update check results without hitting network
            dlg._on_update_check_finished(True, f"v{__version__}", GITHUB_REPO_URL)
            assert "已是最新版本" in dlg._update_status_lbl.text()
            assert not dlg._btn_download_release.isVisible()

            dlg._on_update_check_finished(True, "v9.9.9", f"{GITHUB_REPO_URL}/releases/tag/v9.9.9")
            assert "v9.9.9" in dlg._update_status_lbl.text()
            assert not dlg._btn_download_release.isHidden()

            dlg._on_update_check_finished(False, "offline", GITHUB_REPO_URL)
            assert "offline" in dlg._update_status_lbl.text()
            assert dlg._btn_download_release.isHidden()

            # Retranslate preserves update status message in English
            set_language(LANG_EN_US, persist=False)
            dlg.retranslate_ui()
            assert "Update check failed" in dlg._update_status_lbl.text()
            dlg.close()
        finally:
            set_language(prev_pref, persist=False)

    def test_menubars_have_leftmost_logo_and_help_about_github_actions(self, tmp_path: Path) -> None:
        from PySide6.QtWidgets import QApplication

        from kicad_smartnote import __version__
        from kicad_smartnote.ui.docked_menubar import DockedKiCadMenuBar, EditorIntegratedMenuBar

        app = QApplication.instance() or QApplication([])
        assert app is not None

        prev_pref = get_language_pref()
        try:
            set_language(LANG_ZH_CN, persist=False)
            dock = DockedKiCadMenuBar(prefs_path=tmp_path / "dock.json")
            editor_bar = EditorIntegratedMenuBar()

            for bar in (dock, editor_bar):
                # Brand logo must be the very leftmost widget in the menubar layout
                first_widget = bar.layout().itemAt(0).widget()
                assert first_widget is bar._logo_label
                pm = bar._logo_label.pixmap()
                assert pm is not None and not pm.isNull()
                assert f"v{__version__}" in bar._logo_label.toolTip()

                # Help submenu exposes Version/About and GitHub Repository items
                assert f"v{__version__}" in bar._help_handles.act_about.text()
                assert "GitHub" in bar._help_handles.act_github.text()

                about_hits: list[bool] = []
                bar.openAboutRequested.connect(lambda: about_hits.append(True))
                bar._help_handles.act_about.trigger()
                assert about_hits == [True]

                set_language(LANG_EN_US, persist=False)
                bar.retranslate_ui()
                assert "Version & About" in bar._help_handles.act_about.text()
                assert "GitHub Repository" in bar._help_handles.act_github.text()
                set_language(LANG_ZH_CN, persist=False)

            dock.close()
            editor_bar.close()
        finally:
            set_language(prev_pref, persist=False)
