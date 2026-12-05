"""Round-trip, PNG tEXt metadata, hierarchical sheet, and KiCad 10 compatibility tests."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import sexpdata

from kicad_smartnote.engine.evaluator import render_template
from kicad_smartnote.kicad_bridge.sexpr_parser import (
    SMARTNOTE_PNG_KEYWORD,
    SchematicDocument,
    SmartNoteMeta,
    create_minimal_png,
    embed_smartnote_meta,
    extract_pkg_name,
    extract_smartnote_meta,
    iter_png_chunks,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"
SAMPLE_SCH = FIXTURES_DIR / "sample.kicad_sch"


# ---------------------------------------------------------------------------
# PNG tEXt Chunk Metadata Codec Tests
# ---------------------------------------------------------------------------


class TestPngTextMetadata:
    def test_minimal_png_is_valid(self) -> None:
        png = create_minimal_png(width=4, height=2, rgba=(255, 128, 0, 200))
        chunks = iter_png_chunks(png, verify_crc=True)
        types = [t for t, _ in chunks]
        assert types == [b"IHDR", b"IDAT", b"IEND"]

    def test_embed_and_extract_unicode_meta_in_text_chunk(self) -> None:
        base_png = create_minimal_png(width=2, height=2, rgba=(0, 0, 0, 0))
        meta = SmartNoteMeta(
            note_id="aaaa1111-2222-4333-8444-555566667777",
            source="### RC 低通滤波\n$f_c = \\frac{1}{2\\pi R C}$ = {{ 1 / (2 * pi * R11 * C8) | unit('kHz', 2) }} (±1.0%, Ω, µF)",
            theme="light",
            dpi=384,
            referenced_refs=["R11", "C8"],
            last_values={"R11": "10k", "C8": "1n"},
            status="synced",
        )

        enriched = embed_smartnote_meta(base_png, meta)
        chunks = iter_png_chunks(enriched, verify_crc=True)
        chunk_types = [t for t, _ in chunks]
        assert chunk_types == [b"IHDR", b"IDAT", b"tEXt", b"IEND"]

        # Verify the tEXt chunk keyword and strict ASCII/Latin-1 compliance
        text_chunk = [d for t, d in chunks if t == b"tEXt"][0]
        kw, payload = text_chunk.split(b"\x00", 1)
        assert kw == SMARTNOTE_PNG_KEYWORD.encode("latin-1")
        payload.decode("ascii")  # Must be pure ASCII per ensure_ascii=True

        # Round-trip recovery matches every field identically
        recovered = extract_smartnote_meta(enriched)
        assert recovered == meta

    def test_update_replaces_existing_text_chunk_without_duplication(self) -> None:
        base_png = create_minimal_png(width=3, height=3, rgba=(10, 20, 30, 255))
        meta1 = SmartNoteMeta(note_id="id-1", source="v1: {{ R11 }}")
        meta2 = SmartNoteMeta(note_id="id-1", source="v2: {{ R11 + R12 }}", theme="dark")

        png1 = embed_smartnote_meta(base_png, meta1)
        png2 = embed_smartnote_meta(png1, meta2)

        chunks = iter_png_chunks(png2, verify_crc=True)
        text_chunks = [d for t, d in chunks if t == b"tEXt"]
        assert len(text_chunks) == 1

        # Pixel data (IHDR & IDAT) remain byte-for-byte identical to original PNG
        orig_idat = [d for t, d in iter_png_chunks(base_png) if t == b"IDAT"][0]
        new_idat = [d for t, d in chunks if t == b"IDAT"][0]
        assert new_idat == orig_idat

        recovered = extract_smartnote_meta(png2)
        assert recovered is not None
        assert recovered.source == "v2: {{ R11 + R12 }}"
        assert recovered.theme == "dark"

    def test_regular_png_without_smartnote_returns_none(self) -> None:
        plain_png = create_minimal_png()
        assert extract_smartnote_meta(plain_png) is None

    def test_corrupted_png_crc_detected(self) -> None:
        png = bytearray(create_minimal_png())
        png[-1] ^= 0xFF  # Corrupt IEND CRC
        with pytest.raises(ValueError, match="CRC mismatch"):
            iter_png_chunks(bytes(png), verify_crc=True)
        assert extract_smartnote_meta(bytes(png)) is None


# ---------------------------------------------------------------------------
# .kicad_sch Parser & Lossless Round-trip Tests
# ---------------------------------------------------------------------------


class TestSExprParser:
    def test_extract_pkg_name(self) -> None:
        assert extract_pkg_name("Resistor_SMD:R_0603_1608Metric") == "0603"
        assert extract_pkg_name("Capacitor_SMD:C_0402_1005Metric") == "0402"
        assert extract_pkg_name("Inductor_SMD:L_0805_2012Metric") == "0805"
        assert (
            extract_pkg_name("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")
            == "SOIC-8_3.9x4.9mm_P1.27mm"
        )
        assert extract_pkg_name("0603") == "0603"

    def test_extract_components_flat_and_hierarchical(self) -> None:
        doc = SchematicDocument.load(SAMPLE_SCH)

        # Flat mode (no sub-sheets)
        flat = doc.get_components(recursive=False)
        assert set(flat.keys()) == {"R11", "R12", "R13", "C8", "L1", "U1"}
        # lib_symbols template ("R") and power symbol ("#PWR01") must NOT be included
        assert "R" not in flat
        assert "#PWR01" not in flat

        # Verify fields on R11 and multi-unit U1
        assert flat["R11"].value == "10k"
        assert flat["R11"].pkg == "0603"
        assert flat["R11"].get_field("mpn") == "RC0603FR-0710KL"
        assert flat["U1"].value == "LM358"
        assert flat["U1"].get_field("mpn") == "LM358DR"

        # Power symbol optional flag
        with_power = doc.get_components(recursive=False, include_power=True)
        assert "#PWR01" in with_power

        # Hierarchical mode traverses sub_power.kicad_sch and applies (instances ...) override
        hier = doc.get_components(recursive=True)
        assert "R201" in hier  # Overridden from "R1" via (instances ...)
        assert "R1" not in hier
        assert hier["R201"].value == "4k7"
        assert hier["R201"].pkg == "0603"
        assert "C201" in hier
        assert hier["C201"].value == "100nF 50V X7R"

    def test_regular_image_ignored_by_list_smartnotes(self) -> None:
        doc = SchematicDocument.load(SAMPLE_SCH)
        assert doc.list_smartnotes() == []

    def test_insert_update_delete_is_100pct_lossless_and_kicad10_compliant(
        self, tmp_path: Path
    ) -> None:
        # Copy fixtures to temp dir so original fixtures remain pristine
        sch_copy = tmp_path / "sample.kicad_sch"
        shutil.copy2(SAMPLE_SCH, sch_copy)
        shutil.copy2(FIXTURES_DIR / "sub_power.kicad_sch", tmp_path / "sub_power.kicad_sch")

        original_text = sch_copy.read_text(encoding="utf-8")
        doc = SchematicDocument.load(sch_copy)

        # 1. Insert a new SmartNote
        note_uuid = "99999999-9999-4999-8999-999999999901"
        meta_v1 = SmartNoteMeta(
            note_id=note_uuid,
            source="### 分压计算\nVout = {{ 3.3V * R11 / (R11 + R12) | tol(0.01, 'V', 3) }}",
            referenced_refs=["R11", "R12"],
            last_values={"R11": "10k", "R12": "20k"},
        )
        doc.upsert_smartnote(
            note_id=note_uuid,
            x=150.5,
            y=110.25,
            scale=0.25,
            png_bytes=create_minimal_png(16, 8, (255, 255, 255, 255)),
            meta=meta_v1,
        )
        doc.save()

        # Verify entire saved file is valid S-expression grammar
        saved_text = sch_copy.read_text(encoding="utf-8")
        parsed_root = sexpdata.loads(saved_text)
        assert isinstance(parsed_root, list)
        assert parsed_root[0] == sexpdata.Symbol("kicad_sch")

        # Verify ZERO non-standard S-expr tokens exist inside any (image ...) node
        allowed_image_children = {"at", "scale", "uuid", "data", "layer"}
        image_nodes = [
            child
            for child in parsed_root[1:]
            if isinstance(child, list) and child and child[0] == sexpdata.Symbol("image")
        ]
        assert len(image_nodes) == 2  # 1 existing plain image + 1 new SmartNote
        for img_node in image_nodes:
            child_tags = {
                item[0].value()
                for item in img_node[1:]
                if isinstance(item, list) and item and isinstance(item[0], sexpdata.Symbol)
            }
            assert child_tags.issubset(allowed_image_children), (
                f"Non-standard KiCad image token found: {child_tags - allowed_image_children}"
            )

        # Reload from disk and verify exact metadata & coordinates
        reloaded = SchematicDocument.load(sch_copy)
        notes = reloaded.list_smartnotes()
        assert len(notes) == 1
        assert notes[0].uuid == note_uuid
        assert notes[0].x == pytest.approx(150.5)
        assert notes[0].y == pytest.approx(110.25)
        assert notes[0].scale == pytest.approx(0.25)
        assert notes[0].meta == meta_v1

        # 2. Update the SmartNote in place
        meta_v2 = SmartNoteMeta(
            note_id=note_uuid,
            source="### 更新后的公式\nRatio = {{ R11 / (R11 + R12) | pct(2) }}",
            theme="dark",
            referenced_refs=["R11", "R12"],
            last_values={"R11": "10k", "R12": "20k"},
        )
        reloaded.upsert_smartnote(
            note_id=note_uuid,
            x=155.0,
            y=112.0,
            scale=0.3,
            png_bytes=create_minimal_png(16, 8, (30, 30, 30, 255)),
            meta=meta_v2,
        )
        reloaded.save()

        reloaded2 = SchematicDocument.load(sch_copy)
        note = reloaded2.get_smartnote(note_uuid)
        assert note is not None
        assert note.x == pytest.approx(155.0)
        assert note.y == pytest.approx(112.0)
        assert note.meta == meta_v2

        # Existing non-SmartNote image is still completely intact
        assert "55555555-5555-4555-8555-555555555501" in reloaded2.text

        # 3. Delete the SmartNote -> file returns 100% BYTE-FOR-BYTE IDENTICAL to original!
        assert reloaded2.delete_smartnote(note_uuid) is True
        assert reloaded2.delete_smartnote(note_uuid) is False  # Already gone
        reloaded2.save()
        assert sch_copy.read_text(encoding="utf-8") == original_text

    def test_end_to_end_cli_recalculation_closed_loop(self, tmp_path: Path) -> None:
        """Milestone 1 DoD: Read schematic -> evaluate -> write PNG tEXt -> mutate R11 -> recalc."""
        sch_copy = tmp_path / "sample.kicad_sch"
        shutil.copy2(SAMPLE_SCH, sch_copy)
        shutil.copy2(FIXTURES_DIR / "sub_power.kicad_sch", tmp_path / "sub_power.kicad_sch")

        doc = SchematicDocument.load(sch_copy)
        components = doc.get_components(recursive=True)

        source = (
            "Divider: {{ R11 / (R11 + R12) | pct(2) }}, "
            "Vout: {{ 3.3V * R11 / (R11 + R12) | tol(0.01, 'V', 3) }}, "
            "SubSheet: {{ R201 | unit('kΩ', 1) }}"
        )
        res1 = render_template(source, components)
        assert res1.ok
        assert res1.rendered == "Divider: 33.33%, Vout: 1.100 V (±1.0%), SubSheet: 4.7 kΩ"

        note_id = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
        meta1 = SmartNoteMeta(
            note_id=note_id,
            source=source,
            referenced_refs=res1.referenced_refs,
            last_values={ref: components[ref].value for ref in res1.referenced_refs},
            status="synced",
        )
        doc.upsert_smartnote(
            note_id=note_id,
            x=120.0,
            y=120.0,
            png_bytes=create_minimal_png(8, 8),
            meta=meta1,
        )
        doc.save()

        # Simulate engineer modifying R11 from "10k" to "20k" in KiCad 10 and pressing Ctrl+S
        mutated_text = sch_copy.read_text(encoding="utf-8").replace(
            '(property "Value" "10k"', '(property "Value" "20k"', 1
        )
        sch_copy.write_text(mutated_text, encoding="utf-8")

        # Reload schematic, detect stale dependency, and recalculate
        doc2 = SchematicDocument.load(sch_copy)
        comps2 = doc2.get_components(recursive=True)
        note = doc2.get_smartnote(note_id)
        assert note is not None

        changed_refs = [
            ref
            for ref, prev_val in note.meta.last_values.items()
            if ref in comps2 and comps2[ref].value != prev_val
        ]
        assert changed_refs == ["R11"]

        res2 = render_template(note.meta.source, comps2)
        assert res2.ok
        assert res2.rendered == "Divider: 50.00%, Vout: 1.650 V (±1.0%), SubSheet: 4.7 kΩ"

        # Write refreshed metadata back to schematic
        note.meta.last_values = {ref: comps2[ref].value for ref in res2.referenced_refs}
        note.meta.status = "synced"
        doc2.upsert_smartnote(
            note_id=note.uuid,
            x=note.x,
            y=note.y,
            scale=note.scale,
            png_bytes=note.png_bytes,
            meta=note.meta,
        )
        doc2.save()

        # Final verification
        final_note = SchematicDocument.load(sch_copy).get_smartnote(note_id)
        assert final_note is not None
        assert final_note.meta.last_values["R11"] == "20k"

    def test_real_kicad9_rectifier_schematic_roundtrip(self, tmp_path: Path) -> None:
        """Verify component extraction, CRLF preservation, and round-trip on real KiCad 9 rectifier schematic."""
        rectifier_dir = Path(__file__).parent / "rectifier"
        baseline_sch = rectifier_dir / "rectifier-1.kicad_sch"
        if not baseline_sch.is_file():
            baseline_sch = rectifier_dir / "rectifier.kicad_sch"
        if not baseline_sch.is_file():
            pytest.skip("Real KiCad 9 rectifier fixture not present")

        sch_copy = tmp_path / "rectifier.kicad_sch"
        shutil.copy2(baseline_sch, sch_copy)
        orig_bytes = sch_copy.read_bytes()

        doc = SchematicDocument.load(sch_copy)
        comps = doc.get_components(recursive=True)
        assert set(comps.keys()) == {"R1", "R2", "C1", "D1", "V1"}
        assert comps["R1"].value == "1k"
        assert comps["R2"].value == "100k"
        assert comps["C1"].value == "100n"
        assert comps["D1"].value == "1N4148"

        source = (
            "### 整流滤波参数\n"
            "- 时间常数 τ = {{ R2 * C1 | unit('ms', 2) }}\n"
            "- 截止频率 fc = {{ 1 / (2 * pi * R2 * C1) | unit('Hz', 2) }}\n"
            "- 并联等效 R1||R2 = {{ par(R1, R2) | unit('Ω', 2) }}\n"
            "- 整流二极管：{{ D1 }}"
        )
        res = render_template(source, comps)
        assert res.ok
        assert "10.00 ms" in res.rendered
        assert "15.92 Hz" in res.rendered
        assert "990.10 Ω" in res.rendered
        assert "1N4148" in res.rendered

        note_id = "12345678-1234-4123-8123-123456789abc"
        doc.upsert_smartnote(
            note_id=note_id,
            x=150.0,
            y=130.0,
            scale=0.5,
            png_bytes=create_minimal_png(64, 32, (30, 120, 220, 255)),
            meta=SmartNoteMeta(
                note_id=note_id,
                source=source,
                referenced_refs=res.referenced_refs,
                last_values={r: comps[r].value for r in res.referenced_refs},
            ),
        )
        doc.save()

        # Verify line-ending consistency matches original file (CRLF on Windows, LF on Linux)
        saved_bytes = sch_copy.read_bytes()
        if b"\r\n" in orig_bytes:
            assert b"\r\n" in saved_bytes
            assert b"\n" not in saved_bytes.replace(b"\r\n", b"")
        else:
            assert b"\r\n" not in saved_bytes

        # Reload, verify metadata, delete, and assert 100% byte-for-byte restoration
        reloaded = SchematicDocument.load(sch_copy)
        note = reloaded.get_smartnote(note_id)
        assert note is not None
        assert note.meta.source == source

        assert reloaded.delete_smartnote(note_id) is True
        reloaded.save()
        assert sch_copy.read_bytes() == orig_bytes

    def test_real_kicad9_saved_smartnote_text_chunk_survival(self) -> None:
        """Verify SmartNote PNG tEXt metadata survived a real KiCad 9 open/move/edit/Ctrl+S cycle."""
        saved_sch = Path(__file__).parent / "rectifier" / "rectifier.kicad_sch"
        if not saved_sch.is_file():
            pytest.skip("KiCad 9 saved rectifier.kicad_sch not present")

        doc = SchematicDocument.load(saved_sch)
        notes = doc.list_smartnotes()
        if not notes:
            pytest.skip("No embedded SmartNote in rectifier.kicad_sch")

        note = notes[0]
        comps = doc.get_components(recursive=True)
        res = render_template(note.meta.source, comps)
        assert res.ok
        assert "R1" in comps and "R2" in comps and "C1" in comps
        assert len(res.referenced_refs) >= 1 and res.rendered.strip()
