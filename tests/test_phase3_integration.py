"""Phase 3 tests: watchdog auto-recalc (<1s), self-write suppression, coord mapper, and floating editor."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QEventLoop, QTimer

from engine.evaluator import ComponentInfo
from kicad_bridge.coord_mapper import (
    ViewportTransform,
    WindowRect,
    find_nearest_note_mm,
    find_note_at_mm,
    is_kicad_schematic_title,
    note_bounding_box_mm,
)
from kicad_bridge.file_watcher import RecalcSummary, SchematicWatcher, recalculate_schematic
from kicad_bridge.sexpr_parser import (
    SchematicDocument,
    SmartNoteImage,
    SmartNoteMeta,
    create_minimal_png,
    embed_smartnote_meta,
)
from main import build_arg_parser
from ui.card_renderer import CardRenderer
from ui.floating_editor import EditorCommitPayload, FloatingEditorWindow

FIXTURES_DIR = Path(__file__).parent / "fixtures"
SAMPLE_SCH = FIXTURES_DIR / "sample.kicad_sch"


@pytest.fixture(scope="module")
def renderer() -> CardRenderer:
    r = CardRenderer(dpr=4.0)
    r.render("### Warmup\n$x=\\frac{1}{2}$", status_text="✓ Synced")
    yield r
    r.close()


# ---------------------------------------------------------------------------
# Coordinate Mapper & Hit-Testing Tests
# ---------------------------------------------------------------------------


class TestCoordMapper:
    def test_kicad_window_title_detection(self) -> None:
        assert is_kicad_schematic_title("rectifier.kicad_sch — Schematic Editor")
        assert is_kicad_schematic_title("rectifier — 原理图编辑器")
        assert is_kicad_schematic_title("eeschema - sample")
        assert not is_kicad_schematic_title("Visual Studio Code")
        assert not is_kicad_schematic_title("PCB Editor")

    def test_viewport_transform_roundtrip(self) -> None:
        win = WindowRect(hwnd=1, title="Schematic Editor", left=100, top=50, right=1500, bottom=950)
        vt = ViewportTransform.fit_sheet(win, sheet_width_mm=297.0, sheet_height_mm=210.0)
        sx, sy = vt.mm_to_screen(150.0, 120.0)
        rx, ry = vt.screen_to_mm(sx, sy)
        assert rx == pytest.approx(150.0, abs=0.5)
        assert ry == pytest.approx(120.0, abs=0.5)

    def test_note_hit_testing_and_nearest(self) -> None:
        png = create_minimal_png(600, 300, (255, 255, 255, 255))
        meta = SmartNoteMeta(note_id="n1", source="test")
        # At scale=1.0 (300 DPI): 600px = 50.8mm wide, 300px = 25.4mm tall -> centered at (100, 100)
        n1 = SmartNoteImage(uuid="n1", x=100.0, y=100.0, scale=1.0, png_bytes=png, meta=meta)
        n2 = SmartNoteImage(uuid="n2", x=220.0, y=150.0, scale=1.0, png_bytes=png, meta=meta)

        l, t, r, b = note_bounding_box_mm(n1)
        assert (r - l) == pytest.approx(50.8, rel=1e-3)
        assert (b - t) == pytest.approx(25.4, rel=1e-3)

        assert find_note_at_mm([n1, n2], 105.0, 102.0) is n1
        assert find_note_at_mm([n1, n2], 215.0, 148.0) is n2
        assert find_note_at_mm([n1, n2], 10.0, 10.0) is None
        assert find_nearest_note_mm([n1, n2], 200.0, 145.0) is n2


# ---------------------------------------------------------------------------
# Auto-Recalculation & Watchdog Live Save Detection Tests
# ---------------------------------------------------------------------------


class TestWatchdogAutoRecalc:
    def test_recalculate_schematic_updates_png_on_change_and_skips_when_synced(
        self,
        renderer: CardRenderer,
        tmp_path: Path,
    ) -> None:
        sch = tmp_path / "sample.kicad_sch"
        shutil.copy2(SAMPLE_SCH, sch)
        shutil.copy2(FIXTURES_DIR / "sub_power.kicad_sch", tmp_path / "sub_power.kicad_sch")

        # Insert an initial SmartNote
        doc = SchematicDocument.load(sch)
        comps = doc.get_components(recursive=True)
        src = "### 分压\n- 比例：{{ R11 / (R11 + R12) | pct(2) }}\n- 输出：{{ 3.3V * R11 / (R11 + R12) | tol(0.01, 'V', 3) }}"
        card1, meta1, _ = renderer.render_smartnote(
            src, comps, note_id="11111111-2222-4333-8444-555555555555", theme="light"
        )
        doc.upsert_smartnote(
            note_id=meta1.note_id,
            x=166.5,
            y=133.25,
            scale=card1.kicad_scale,
            png_bytes=card1.png_bytes,
            meta=meta1,
        )
        doc.save()

        # 1. Nothing changed -> recalculation should be a fast no-op
        s0 = recalculate_schematic(sch, renderer, force=False)
        assert s0.total_notes == 1
        assert s0.wrote_file is False
        assert s0.updated_note_ids == []

        # 2. Simulate KiCad modifying R11 from 10k -> 20k and saving
        sch.write_text(
            sch.read_text(encoding="utf-8").replace('(property "Value" "10k"', '(property "Value" "20k"', 1),
            encoding="utf-8",
        )

        s1 = recalculate_schematic(sch, renderer, force=False)
        assert s1.wrote_file is True
        assert s1.updated_note_ids == [meta1.note_id]
        assert s1.changed_refs == {"R11": ("10k", "20k")}

        # Reload: PNG bytes actually updated, coordinates preserved, snapshot synced
        updated_note = SchematicDocument.load(sch).get_smartnote(meta1.note_id)
        assert updated_note is not None
        assert updated_note.x == pytest.approx(166.5)
        assert updated_note.y == pytest.approx(133.25)
        assert updated_note.meta.last_values["R11"] == "20k"
        assert updated_note.png_bytes != card1.png_bytes

    def test_watchdog_detects_save_within_1s_and_suppresses_self_write_loop(
        self,
        renderer: CardRenderer,
        tmp_path: Path,
    ) -> None:
        sch = tmp_path / "watch_demo.kicad_sch"
        shutil.copy2(SAMPLE_SCH, sch)
        shutil.copy2(FIXTURES_DIR / "sub_power.kicad_sch", tmp_path / "sub_power.kicad_sch")

        doc = SchematicDocument.load(sch)
        comps = doc.get_components(recursive=True)
        src = "### 自动重算测试\n- R11 = {{ R11 }}\n- Ratio = {{ R11 / (R11 + R12) | pct(2) }}"
        card1, meta1, _ = renderer.render_smartnote(
            src, comps, note_id="aaaa0000-bbbb-4ccc-8ddd-eeee00001111", theme="light"
        )
        doc.upsert_smartnote(
            note_id=meta1.note_id,
            x=140.0,
            y=120.0,
            scale=card1.kicad_scale,
            png_bytes=card1.png_bytes,
            meta=meta1,
        )
        doc.save()

        events: list[RecalcSummary] = []
        watcher = SchematicWatcher(sch, renderer, debounce_ms=150)
        watcher.recalculated.connect(lambda s: events.append(s))
        watcher.start()

        try:
            # Give watchdog observer a moment to bind directory handle
            loop = QEventLoop()
            QTimer.singleShot(80, loop.quit)
            loop.exec()

            # Simulate KiCad Ctrl+S modifying R11: 10k -> 30k
            t_save = time.perf_counter()
            sch.write_text(
                sch.read_text(encoding="utf-8").replace(
                    '(property "Value" "10k"', '(property "Value" "30k"', 1
                ),
                encoding="utf-8",
            )

            # Wait up to 2.0s for debounced watchdog auto-recalc to fire
            deadline = time.perf_counter() + 2.0
            while not events and time.perf_counter() < deadline:
                QTimer.singleShot(20, loop.quit)
                loop.exec()

            elapsed = time.perf_counter() - t_save
            assert len(events) == 1, "Watchdog did not trigger recalculation after file save"
            assert elapsed < 1.0, f"Auto-recalc took {elapsed:.2f}s (PRD budget: < 1.0s)"
            assert events[0].wrote_file is True
            assert events[0].changed_refs == {"R11": ("10k", "30k")}

            # Wait another 400ms to confirm self-write did NOT trigger an infinite loop
            QTimer.singleShot(400, loop.quit)
            loop.exec()
            assert len(events) == 1, "Self-write suppression failed: triggered duplicate recalc"

            # Verify saved schematic now holds updated PNG & last_values
            reloaded = SchematicDocument.load(sch).get_smartnote(meta1.note_id)
            assert reloaded is not None
            assert reloaded.meta.last_values["R11"] == "30k"
            assert reloaded.png_bytes != card1.png_bytes
        finally:
            watcher.stop()


# ---------------------------------------------------------------------------
# Floating Editor & CLI Argument Tests
# ---------------------------------------------------------------------------


class TestFloatingEditorAndCli:
    def test_floating_editor_autocomplete_and_commit_on_blur(
        self,
        renderer: CardRenderer,  # ensures QApplication is initialized
    ) -> None:
        editor = FloatingEditorWindow()
        try:
            commits: list[EditorCommitPayload] = []
            editor.commitRequested.connect(lambda payload: commits.append(payload))

            comps = {
                "R11": ComponentInfo(ref="R11", value="10k", pkg="0603", fields={"MPN": "RC0603"}),
                "R12": ComponentInfo(ref="R12", value="20k", pkg="0603"),
            }
            editor.open_note(
                note_id="edit-test-uuid",
                name="电源分压计算",
                source="### 测试\n{{ R11 / (R11 + R12) | pct(2) }}",
                components=comps,
                x_mm=120.0,
                y_mm=90.0,
                theme="dark",
                transparent_bg=True,
                screen_pos=(200, 200),
            )
            assert editor.is_editing is True

            # Verify CodeMirror 6 state matches opened content
            state = editor._run_js_json("window.SmartNoteApp.getEditorState()")
            assert state is not None
            assert state["name"] == "电源分压计算"
            assert "R11 / (R11 + R12)" in state["source"]
            assert state["theme"] == "dark"
            assert state["transparentBg"] is True

            # Trigger commit_and_close (same path as blur WindowDeactivate)
            editor.commit_and_close()
            # Process deferred QTimer.singleShot(0, ...) commit signal
            loop = QEventLoop()
            QTimer.singleShot(20, loop.quit)
            loop.exec()
            assert editor.is_editing is False
            assert len(commits) == 1
            assert commits[0].note_id == "edit-test-uuid"
            assert commits[0].name == "电源分压计算"
            assert commits[0].theme == "dark"
            assert commits[0].transparent_bg is True
            assert commits[0].x_mm == pytest.approx(120.0)
            assert commits[0].y_mm == pytest.approx(90.0)

            # Verify CardRenderer can render cleanly right inside a commit handler (no QWebChannel deadlock)
            card, _, eval_res = renderer.render_smartnote(
                commits[0].source, comps, note_id=commits[0].note_id, theme=commits[0].theme
            )
            assert eval_res.ok
            assert card.width_px > 200 and card.height_px > 100

            # Second call while closed must be a no-op (no double commit)
            editor.commit_and_close()
            QTimer.singleShot(20, loop.quit)
            loop.exec()
            assert len(commits) == 1
        finally:
            editor.close()

    def test_cli_arg_parser(self) -> None:
        parser = build_arg_parser()
        args = parser.parse_args(["--recalc", "tests/rectifier/rectifier.kicad_sch", "--force"])
        assert args.recalc == Path("tests/rectifier/rectifier.kicad_sch")
        assert args.force is True
        assert args.watch_only is None
