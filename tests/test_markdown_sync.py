"""Tests for bidirectional `<project>/smartnotes/*.md` synchronization."""

from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from kicad_smartnote.engine.evaluator import render_template
from kicad_smartnote.kicad_bridge.file_watcher import SchematicWatcher
from kicad_smartnote.kicad_bridge.markdown_sync import (
    MarkdownSyncResult,
    export_schematic_notes_to_markdown,
    find_note_markdown_path,
    format_note_markdown,
    parse_note_markdown,
    smartnotes_dir_for,
    sync_markdown_to_schematic,
    write_note_markdown,
)
from kicad_smartnote.kicad_bridge.sexpr_parser import (
    SchematicDocument,
    SmartNoteMeta,
    create_minimal_png,
    embed_smartnote_meta,
)


def _ensure_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


class _MockRenderer:
    """Fast deterministic renderer for testing `.md` <-> `.kicad_sch` sync without WebEngine."""

    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def render_smartnote(
        self,
        source: str,
        components: dict[str, object],
        *,
        note_id: str,
        theme: str = "light",
        transparent_bg: bool = False,
        dpr: float = 4.0,
        show_status: bool = True,
    ):
        eval_res = render_template(source, components)  # type: ignore[arg-type]
        last_vals = {
            ref: getattr(components[ref], "value", "")
            for ref in eval_res.referenced_refs
            if ref in components
        }
        meta = SmartNoteMeta(
            note_id=note_id,
            source=source,
            theme=theme,
            dpi=int(round(dpr * 96)),
            referenced_refs=eval_res.referenced_refs,
            last_values=last_vals,
            status="synced" if eval_res.ok else "error",
            errors=list(eval_res.errors),
        )
        png = embed_smartnote_meta(create_minimal_png(12, 10, (30, 60, 90, 255)), meta)
        self.calls.append(
            {
                "note_id": note_id,
                "source": source,
                "theme": theme,
                "rendered_md": eval_res.rendered,
            }
        )
        return SimpleNamespace(png_bytes=png, kicad_scale=0.372, render_time_ms=8.5), meta, eval_res


def _make_project_with_note(tmp_path: Path, *, note_id: str, source: str) -> Path:
    fixture = Path(__file__).resolve().parent / "fixtures" / "sample.kicad_sch"
    proj = tmp_path / "my_proj"
    proj.mkdir(parents=True, exist_ok=True)
    sch = proj / "sample.kicad_sch"
    sch.write_text(fixture.read_text(encoding="utf-8"), encoding="utf-8")

    doc = SchematicDocument.load(sch)
    meta = SmartNoteMeta(
        note_id=note_id,
        source=source,
        theme="light",
        referenced_refs=["R11"],
        last_values={"R11": "10k"},
    )
    png = embed_smartnote_meta(create_minimal_png(8, 8, (15, 25, 35, 255)), meta)
    doc.upsert_smartnote(
        note_id=note_id,
        x=123.45,
        y=67.89,
        scale=0.372,
        png_bytes=png,
        meta=meta,
    )
    doc.save()
    return sch


class TestMarkdownSyncCore:
    def test_format_and_parse_roundtrip_and_frontmatter_fallback(self) -> None:
        src = "### 分压计算\n$$V_{out} = {{ 3.3V * R12 / (R11 + R12) | unit('V', 2) }}$$"
        formatted = format_note_markdown(
            "aaaa1111-2222-3333-4444-555566667777",
            src,
            name="分压网络计算",
            schematic_name="rectifier.kicad_sch",
            theme="dark",
            transparent_bg=True,
        )
        parsed = parse_note_markdown(formatted)
        assert parsed.note_id == "aaaa1111-2222-3333-4444-555566667777"
        assert parsed.name == "分压网络计算"
        assert parsed.schematic == "rectifier.kicad_sch"
        assert parsed.theme == "dark"
        assert parsed.bg_mode == "transparent"
        assert parsed.transparent_bg is True
        assert parsed.source == src

        # Default formatted markdown uses translucent bg_mode and round-trips cleanly
        translucent_md = format_note_markdown(
            "bbbb1111-2222-3333-4444-555566667777",
            "### 默认半透明",
            name="默认底纹",
        )
        parsed_tl = parse_note_markdown(translucent_md)
        assert parsed_tl.bg_mode == "translucent"
        assert parsed_tl.transparent_bg is False

        # Plain markdown without frontmatter falls back to filename stem
        plain = parse_note_markdown("# Pure Note\nR11 = {{ R11 }}", path=Path("rc_filter.md"))
        assert plain.note_id == "rc_filter"
        assert plain.name == "rc_filter"
        assert plain.theme == "light"
        assert plain.source == "# Pure Note\nR11 = {{ R11 }}"

    def test_write_named_files_rename_dedup_and_idempotency(self, tmp_path: Path) -> None:
        sch = tmp_path / "board.kicad_sch"
        sch.write_text("(kicad_sch)", encoding="utf-8")
        nid1 = "11111111-aaaa-4bbb-8ccc-000000000001"
        nid2 = "22222222-aaaa-4bbb-8ccc-000000000002"

        # 1. Unnamed card auto-derives readable filename from first Markdown heading (`V1.md`)
        md_path, wrote1 = write_note_markdown(sch, note_id=nid1, source="### V1\nR11={{ R11 }}")
        assert wrote1 is True
        assert md_path == smartnotes_dir_for(sch) / "V1.md"

        # 2. Writing identical content is a no-op
        md_path2, wrote2 = write_note_markdown(sch, note_id=nid1, source="### V1\nR11={{ R11 }}")
        assert wrote2 is False
        assert md_path2 == md_path

        # 3. User assigns explicit card name -> cleanly renames existing `.md` (no orphan file!)
        named_path, wrote3 = write_note_markdown(
            sch, note_id=nid1, name="整流桥RC滤波", source="### V1\nR11={{ R11 }}"
        )
        assert wrote3 is True
        assert named_path == smartnotes_dir_for(sch) / "整流桥RC滤波.md"
        assert not md_path.exists()
        assert find_note_markdown_path(sch, nid1) == named_path

        # 4. Second distinct card using the same name auto-deduplicates to `整流桥RC滤波_2.md`
        dup_path, wrote4 = write_note_markdown(
            sch, note_id=nid2, name="整流桥RC滤波", source="### Second\nC1={{ C1 }}"
        )
        assert wrote4 is True
        assert dup_path == smartnotes_dir_for(sch) / "整流桥RC滤波_2.md"
        assert named_path.is_file()

        # 5. User manually renames file in Explorer -> lookup still finds it via frontmatter `note_id`
        manual_renamed = named_path.with_name("power_notes.md")
        named_path.rename(manual_renamed)
        assert find_note_markdown_path(sch, nid1) == manual_renamed

        updated_path, wrote5 = write_note_markdown(
            sch, note_id=nid1, source="### V2\nUpdated", theme="dark"
        )
        assert updated_path == manual_renamed
        assert wrote5 is True
        assert not named_path.exists()

    def test_export_preserves_existing_external_edits(self, tmp_path: Path) -> None:
        nid = "22222222-aaaa-4bbb-8ccc-000000000002"
        sch = _make_project_with_note(tmp_path, note_id=nid, source="Original in sch")

        # Initial export creates `<project>/smartnotes/<nid>.md`
        exported = export_schematic_notes_to_markdown(sch, overwrite_existing=False)
        assert len(exported) == 1
        md_path = exported[0]
        assert md_path.parent == smartnotes_dir_for(sch)

        # User edits `.md` externally; subsequent non-overwriting export must NOT clobber it
        md_path.write_text(
            format_note_markdown(nid, "Externally edited in VS Code", schematic_name=sch.name),
            encoding="utf-8",
        )
        exported_again = export_schematic_notes_to_markdown(sch, overwrite_existing=False)
        assert exported_again == []
        assert "Externally edited in VS Code" in md_path.read_text(encoding="utf-8")

    def test_reverse_sync_updates_schematic_card_losslessly_and_handles_new_md(
        self, tmp_path: Path
    ) -> None:
        nid = "33333333-aaaa-4bbb-8ccc-000000000003"
        sch = _make_project_with_note(tmp_path, note_id=nid, source="R11 = {{ R11 }}")
        md_path, _ = write_note_markdown(sch, note_id=nid, source="R11 = {{ R11 }}")
        renderer = _MockRenderer()

        # 1. No-op when markdown matches schematic
        res_same = sync_markdown_to_schematic(md_path, sch, renderer)
        assert res_same.updated is False
        assert res_same.wrote_schematic is False
        assert renderer.calls == []

        # 2. External editor changes markdown body & theme -> reverse sync writes `.kicad_sch`
        md_path.write_text(
            format_note_markdown(
                nid,
                "### 外部修改\n- R11 = {{ R11 }}\n- 2×R11 = {{ R11 * 2 | unit('kΩ', 1) }}",
                schematic_name=sch.name,
                theme="dark",
            ),
            encoding="utf-8",
        )
        res = sync_markdown_to_schematic(md_path, sch, renderer)
        assert res.updated is True
        assert res.in_schematic is True
        assert res.wrote_schematic is True
        assert res.x == pytest.approx(123.45)
        assert res.y == pytest.approx(67.89)
        assert "20.0 kΩ" in str(renderer.calls[-1]["rendered_md"])

        # Verify persisted `.kicad_sch` preserved exact position and updated embedded metadata
        doc = SchematicDocument.load(sch)
        saved_note = doc.get_smartnote(nid)
        assert saved_note is not None
        assert saved_note.x == pytest.approx(123.45)
        assert saved_note.y == pytest.approx(67.89)
        assert saved_note.meta.theme == "dark"
        assert "外部修改" in saved_note.meta.source

        # 3. Brand-new `.md` not yet in `.kicad_sch` still renders PNG for live paste
        new_md = smartnotes_dir_for(sch) / "44444444-aaaa-4bbb-8ccc-000000000004.md"
        new_md.write_text("### 新建外部笔记\nR11 = {{ R11 }}\n", encoding="utf-8")
        res_new = sync_markdown_to_schematic(new_md, sch, renderer)
        assert res_new.updated is True
        assert res_new.in_schematic is False
        assert res_new.wrote_schematic is False
        assert len(res_new.png_bytes) > 0


class TestBidirectionalWatcherIntegration:
    def test_watcher_auto_reverse_syncs_external_md_edit_without_loop(
        self, tmp_path: Path
    ) -> None:
        app = _ensure_app()
        nid = "55555555-aaaa-4bbb-8ccc-000000000005"
        sch = _make_project_with_note(tmp_path, note_id=nid, source="Initial = {{ R11 }}")
        md_path, _ = write_note_markdown(sch, note_id=nid, source="Initial = {{ R11 }}")

        renderer = _MockRenderer()
        watcher = SchematicWatcher(sch, renderer, debounce_ms=120)
        watcher.mark_md_self_write(md_path)

        md_events: list[MarkdownSyncResult] = []
        sch_events: list[object] = []
        watcher.markdownSynced.connect(md_events.append)
        watcher.recalculated.connect(sch_events.append)

        watcher.start()
        try:
            # Give watchdog observer a brief moment to arm on Windows
            time.sleep(0.15)
            app.processEvents()

            # Simulate external editor (e.g. VS Code) editing & saving `<project>/smartnotes/<nid>.md`
            md_path.write_text(
                format_note_markdown(
                    nid,
                    "### VS Code 实时同步\nR11 = {{ R11 }}",
                    schematic_name=sch.name,
                ),
                encoding="utf-8",
            )

            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and not md_events:
                app.processEvents()
                time.sleep(0.03)

            assert len(md_events) == 1
            assert md_events[0].wrote_schematic is True
            assert "VS Code 实时同步" in md_events[0].source

            # Confirm `.kicad_sch` on disk was updated AND no self-write recalc loop triggered
            time.sleep(0.4)
            app.processEvents()
            assert len(sch_events) == 0

            reloaded = SchematicDocument.load(sch).get_smartnote(nid)
            assert reloaded is not None
            assert "VS Code 实时同步" in reloaded.meta.source
        finally:
            watcher.stop()

    def test_companion_update_applies_pending_external_md_override(self, tmp_path: Path) -> None:
        from kicad_smartnote.kicad_bridge.sexpr_parser import extract_smartnote_meta
        from kicad_smartnote.main import SmartNoteCompanion

        nid = "66666666-aaaa-4bbb-8ccc-000000000006"
        sch = _make_project_with_note(tmp_path, note_id=nid, source="Old KiCad RAM Text")
        old_note = SchematicDocument.load(sch).get_smartnote(nid)
        assert old_note is not None

        md_path, _ = write_note_markdown(
            sch, note_id=nid, source="New External MD Text {{ R11 }}", theme="dark"
        )
        renderer = _MockRenderer()
        sync_res = sync_markdown_to_schematic(md_path, sch, renderer)
        assert sync_res.updated is True

        pasted: list[dict[str, object]] = []

        class _FakeBridge:
            def inspect_selected_smartnote(self, _hwnd: int):
                # KiCad RAM still holds the older card image!
                return old_note

            def trigger_kicad_save(
                self, _hwnd: int, wait_sec: float = 0.25, schematic_path: Path | None = None
            ) -> None:
                pass

            def paste_smartnote_into_kicad(self, _hwnd: int, **kwargs: object) -> bool:
                pasted.append(kwargs)
                return True

        companion = SmartNoteCompanion.__new__(SmartNoteCompanion)
        companion._schematic_path = sch
        companion._clipboard_bridge = _FakeBridge()  # type: ignore[assignment]
        companion._renderer = renderer  # type: ignore[assignment]
        companion._watcher = None
        companion._last_rendered_paste = None
        companion._pending_md_overrides = {}
        companion._ensure_schematic_bound = lambda: True  # type: ignore[method-assign]
        companion._active_kicad_hwnd = lambda: 12345  # type: ignore[method-assign]
        companion._notify = lambda _t, _m: None  # type: ignore[method-assign]

        # Watcher delivers external `.md` sync result -> refreshes paste cache + queues override
        companion._on_markdown_synced(sync_res)
        assert companion._last_rendered_paste is not None
        assert "New External MD Text" in str(companion._last_rendered_paste["source"])

        # User clicks `↻ 更新` on the old card in KiCad -> applies external `.md` edit in-place!
        companion.update_selected_note()
        assert len(pasted) == 1
        assert pasted[0]["replace_selected"] is True
        meta_out = extract_smartnote_meta(pasted[0]["png_bytes"])  # type: ignore[arg-type]
        assert meta_out is not None
        assert meta_out.source == "New External MD Text {{ R11 }}"
        assert meta_out.theme == "dark"

    def test_kicad9_ctrl_v_regenerated_uuid_still_matches_md_without_duplicates(
        self, tmp_path: Path
    ) -> None:
        from kicad_smartnote.kicad_bridge.sexpr_parser import SmartNoteImage, extract_smartnote_meta
        from kicad_smartnote.main import SmartNoteCompanion

        canonical_id = "c55981fb-47e5-4546-a093-1224f98c902d"
        kicad_pasted_uuid = "99999999-8888-4777-8666-555555555555"

        sch = _make_project_with_note(
            tmp_path, note_id=canonical_id, source="### 滤波参数计算\nOld text {{ R11 }}"
        )
        # Simulate KiCad 9 Ctrl+V regenerating the S-expr `(uuid ...)` while PNG `tEXt` keeps `canonical_id`
        sch.write_text(
            sch.read_text(encoding="utf-8").replace(canonical_id, kicad_pasted_uuid, 1),
            encoding="utf-8",
        )
        doc_before = SchematicDocument.load(sch)
        notes_before = doc_before.list_smartnotes()
        assert len(notes_before) == 1
        assert notes_before[0].uuid == kicad_pasted_uuid
        assert notes_before[0].meta.note_id == canonical_id
        assert notes_before[0].canonical_id == canonical_id

        # Create `<project>/smartnotes/滤波参数计算.md` and externally edit it
        md_path, _ = write_note_markdown(
            sch,
            note_id=canonical_id,
            name="滤波参数计算",
            source="### 滤波参数计算\nExternal Edit v2: {{ R11 }}",
        )
        assert md_path.name == "滤波参数计算.md"

        # 1. Reverse sync must update the existing image IN PLACE (no duplicate image node!)
        renderer = _MockRenderer()
        res = sync_markdown_to_schematic(md_path, sch, renderer)
        assert res.updated is True
        assert res.wrote_schematic is True
        notes_after = SchematicDocument.load(sch).list_smartnotes()
        assert len(notes_after) == 1
        assert notes_after[0].uuid == kicad_pasted_uuid
        assert notes_after[0].meta.note_id == canonical_id
        assert "External Edit v2" in notes_after[0].meta.source

        # 2. Clicking `↻ 更新` on the KiCad-RAM old card (with regenerated S-expr UUID)
        #    reads the fresh external `.md` even when `_pending_md_overrides` is empty,
        #    and NEVER creates `滤波参数计算_2.md`!
        stale_kicad_ram_card = SmartNoteImage(
            uuid=kicad_pasted_uuid,
            x=notes_before[0].x,
            y=notes_before[0].y,
            scale=notes_before[0].scale,
            png_bytes=notes_before[0].png_bytes,
            meta=SmartNoteMeta(
                note_id=canonical_id,
                name="滤波参数计算",
                source="### 滤波参数计算\nOld text {{ R11 }}",
            ),
            span=notes_before[0].span,
        )
        pasted: list[dict[str, object]] = []

        class _FakeBridge:
            def inspect_selected_smartnote(self, _hwnd: int):
                return stale_kicad_ram_card

            def trigger_kicad_save(
                self, _hwnd: int, wait_sec: float = 0.25, schematic_path: Path | None = None
            ) -> None:
                pass

            def paste_smartnote_into_kicad(self, _hwnd: int, **kwargs: object) -> bool:
                pasted.append(kwargs)
                return True

        companion = SmartNoteCompanion.__new__(SmartNoteCompanion)
        companion._schematic_path = sch
        companion._clipboard_bridge = _FakeBridge()  # type: ignore[assignment]
        companion._renderer = renderer  # type: ignore[assignment]
        companion._watcher = None
        companion._last_rendered_paste = None
        companion._pending_md_overrides = {}  # Intentionally empty to test live disk `.md` read!
        companion._ensure_schematic_bound = lambda: True  # type: ignore[method-assign]
        companion._active_kicad_hwnd = lambda: 12345  # type: ignore[method-assign]
        companion._notify = lambda _t, _m: None  # type: ignore[method-assign]

        companion.update_selected_note()
        assert len(pasted) == 1
        out_meta = extract_smartnote_meta(pasted[0]["png_bytes"])  # type: ignore[arg-type]
        assert out_meta is not None
        assert out_meta.note_id == canonical_id
        assert "External Edit v2" in out_meta.source

        # Confirm zero duplicate `滤波参数计算_2.md` files were created!
        md_files = sorted(p.name for p in smartnotes_dir_for(sch).glob("*.md"))
        assert md_files == ["滤波参数计算.md"]


