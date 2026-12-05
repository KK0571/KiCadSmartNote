"""Lossless KiCad 9/10 `.kicad_sch` S-expression parser and PNG `tEXt` metadata store.

Design highlights:
- Zero non-standard S-expression tokens: SmartNote metadata (JSON source, theme,
  dependency snapshot, status) is stored inside the embedded PNG's standard
  `tEXt` chunk (`keyword="KiCadSmartNote"`), ensuring 100% survival across KiCad
  9/10 open/save cycles and 0 ERC warnings.
- Truly lossless `.kicad_sch` modification: uses a span-aware S-expression
  scanner so updating, inserting, or deleting an `(image ...)` node modifies
  ONLY that node's exact character span, leaving every other symbol, wire,
  property, and indentation byte-for-byte identical.
- Full hierarchical sheet support: recursively traverses `(sheet ...)` sub-sheets
  and resolves KiCad 8/9/10 `(instances ...)` reference overrides.
"""

from __future__ import annotations

import base64
import json
import re
import struct
import uuid as uuid_lib
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import sexpdata

from kicad_smartnote.engine.evaluator import ComponentInfo

# ---------------------------------------------------------------------------
# PNG `tEXt` Metadata Chunk Codec (pure stdlib, lossless on image pixel data)
# ---------------------------------------------------------------------------

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
SMARTNOTE_PNG_KEYWORD = "KiCadSmartNote"
_BASE64_LINE_WIDTH = 76


VALID_BG_MODES = ("translucent", "transparent", "solid")
DEFAULT_BG_MODE = "translucent"


def normalize_bg_mode(bg_mode: str | None = None, transparent_bg: bool | None = None) -> str:
    """Resolve canonical card background mode: `'translucent'` (default), `'transparent'`, or `'solid'`."""
    if isinstance(bg_mode, str):
        cleaned = bg_mode.strip().lower()
        if cleaned in VALID_BG_MODES:
            return cleaned
    if transparent_bg is True:
        return "transparent"
    if transparent_bg is False:
        return "solid"
    return DEFAULT_BG_MODE


@dataclass
class SmartNoteMeta:
    """Metadata serialized into the PNG `tEXt` chunk of a SmartNote image."""

    source: str
    note_id: str = ""
    name: str = ""
    version: int = 1
    theme: str = "light"
    bg_mode: str = DEFAULT_BG_MODE
    dpi: int = 384
    referenced_refs: list[str] = field(default_factory=list)
    last_values: dict[str, str] = field(default_factory=dict)
    status: str = "synced"
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "note_id": self.note_id,
            "name": self.name,
            "source": self.source,
            "theme": self.theme,
            "bg_mode": normalize_bg_mode(self.bg_mode),
            "dpi": self.dpi,
            "referenced_refs": list(self.referenced_refs),
            "last_values": dict(self.last_values),
            "status": self.status,
            "errors": list(self.errors),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SmartNoteMeta:
        raw_bg = data.get("bg_mode")
        raw_trans = data.get("transparent_bg")
        return cls(
            version=int(data.get("version", 1)),
            note_id=str(data.get("note_id", "")),
            name=str(data.get("name", "")),
            source=str(data.get("source", "")),
            theme=str(data.get("theme", "light")),
            bg_mode=normalize_bg_mode(
                str(raw_bg) if raw_bg is not None else None,
                bool(raw_trans) if raw_trans is not None else None,
            ),
            dpi=int(data.get("dpi", 384)),
            referenced_refs=[str(r) for r in data.get("referenced_refs", [])],
            last_values={str(k): str(v) for k, v in data.get("last_values", {}).items()},
            status=str(data.get("status", "synced")),
            errors=[str(e) for e in data.get("errors", [])],
        )


def build_png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    """Pack a single PNG chunk with big-endian length and CRC32."""
    if len(chunk_type) != 4:
        raise ValueError(f"PNG chunk type must be 4 bytes, got {chunk_type!r}")
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def iter_png_chunks(png_bytes: bytes, verify_crc: bool = True) -> list[tuple[bytes, bytes]]:
    """Parse a PNG byte stream into a list of `(chunk_type, chunk_data)` pairs."""
    if not png_bytes.startswith(PNG_SIGNATURE):
        raise ValueError("Invalid PNG signature")

    chunks: list[tuple[bytes, bytes]] = []
    offset = len(PNG_SIGNATURE)
    total = len(png_bytes)

    while offset < total:
        if offset + 12 > total:
            raise ValueError(f"Truncated PNG chunk header at byte offset {offset}")
        length = struct.unpack(">I", png_bytes[offset : offset + 4])[0]
        chunk_type = png_bytes[offset + 4 : offset + 8]
        data_start = offset + 8
        data_end = data_start + length
        crc_end = data_end + 4
        if crc_end > total:
            raise ValueError(f"Truncated PNG chunk {chunk_type!r} at byte offset {offset}")
        chunk_data = png_bytes[data_start:data_end]
        if verify_crc:
            expected_crc = struct.unpack(">I", png_bytes[data_end:crc_end])[0]
            actual_crc = zlib.crc32(chunk_type + chunk_data) & 0xFFFFFFFF
            if actual_crc != expected_crc:
                raise ValueError(
                    f"PNG CRC mismatch in chunk {chunk_type!r}: "
                    f"expected 0x{expected_crc:08x}, got 0x{actual_crc:08x}"
                )
        chunks.append((chunk_type, chunk_data))
        offset = crc_end
        if chunk_type == b"IEND":
            break

    if not chunks or chunks[-1][0] != b"IEND":
        raise ValueError("PNG stream missing IEND chunk")
    return chunks


def create_minimal_png(
    width: int = 1,
    height: int = 1,
    rgba: tuple[int, int, int, int] = (0, 0, 0, 0),
) -> bytes:
    """Create a valid 8-bit RGBA PNG image in pure stdlib (useful for CLI/testing)."""
    if width <= 0 or height <= 0:
        raise ValueError("PNG dimensions must be positive")
    r, g, b, a = rgba
    # IHDR: width, height, bit_depth=8, color_type=6 (RGBA), compression=0, filter=0, interlace=0
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    # Each scanline starts with filter byte 0 (None) followed by width * 4 RGBA bytes
    row = b"\x00" + bytes([r, g, b, a]) * width
    raw_scanlines = row * height
    idat_data = zlib.compress(raw_scanlines, level=6)
    return (
        PNG_SIGNATURE
        + build_png_chunk(b"IHDR", ihdr_data)
        + build_png_chunk(b"IDAT", idat_data)
        + build_png_chunk(b"IEND", b"")
    )


def embed_smartnote_meta(
    png_bytes: bytes,
    meta: SmartNoteMeta,
    keyword: str = SMARTNOTE_PNG_KEYWORD,
) -> bytes:
    """Embed or replace SmartNote JSON metadata inside a PNG `tEXt` chunk.

    Uses `json.dumps(..., ensure_ascii=True)` so the payload is strictly ASCII
    (100% valid Latin-1 per the PNG `tEXt` specification) while preserving all
    Unicode characters (Chinese text, LaTeX, Ω, µ, ±) losslessly.
    """
    kw_bytes = keyword.encode("latin-1")
    if not (1 <= len(kw_bytes) <= 79):
        raise ValueError("PNG tEXt keyword length must be between 1 and 79 bytes")

    chunks = iter_png_chunks(png_bytes, verify_crc=True)
    payload_json = json.dumps(
        meta.to_dict(), ensure_ascii=True, separators=(",", ":")
    ).encode("ascii")
    text_chunk_data = kw_bytes + b"\x00" + payload_json

    out_parts: list[bytes] = [PNG_SIGNATURE]
    inserted = False
    for chunk_type, chunk_data in chunks:
        # Strip any prior SmartNote tEXt chunk with the same keyword
        if chunk_type == b"tEXt":
            sep_idx = chunk_data.find(b"\x00")
            if sep_idx != -1 and chunk_data[:sep_idx] == kw_bytes:
                continue
        if chunk_type == b"IEND" and not inserted:
            out_parts.append(build_png_chunk(b"tEXt", text_chunk_data))
            inserted = True
        out_parts.append(build_png_chunk(chunk_type, chunk_data))

    return b"".join(out_parts)


def extract_smartnote_meta(
    png_bytes: bytes,
    keyword: str = SMARTNOTE_PNG_KEYWORD,
) -> SmartNoteMeta | None:
    """Extract SmartNote JSON metadata from a PNG's `tEXt` (or `iTXt`) chunk, if present."""
    try:
        chunks = iter_png_chunks(png_bytes, verify_crc=True)
    except ValueError:
        return None

    kw_bytes = keyword.encode("latin-1")
    for chunk_type, chunk_data in chunks:
        if chunk_type == b"tEXt":
            sep_idx = chunk_data.find(b"\x00")
            if sep_idx != -1 and chunk_data[:sep_idx] == kw_bytes:
                raw_json = chunk_data[sep_idx + 1 :].decode("latin-1")
                parsed = json.loads(raw_json)
                if isinstance(parsed, dict):
                    return SmartNoteMeta.from_dict(parsed)
        elif chunk_type == b"iTXt":
            # Graceful fallback if an external tool re-encoded tEXt into iTXt
            sep_idx = chunk_data.find(b"\x00")
            if sep_idx != -1 and chunk_data[:sep_idx] == kw_bytes:
                rest = chunk_data[sep_idx + 1 :]
                if len(rest) >= 2:
                    comp_flag = rest[0]
                    # Skip compression flag (1), compression method (1), language tag\0, translated kw\0
                    after_flags = rest[2:]
                    lang_end = after_flags.find(b"\x00")
                    if lang_end != -1:
                        after_lang = after_flags[lang_end + 1 :]
                        trans_end = after_lang.find(b"\x00")
                        if trans_end != -1:
                            text_bytes = after_lang[trans_end + 1 :]
                            if comp_flag == 1:
                                text_bytes = zlib.decompress(text_bytes)
                            parsed = json.loads(text_bytes.decode("utf-8"))
                            if isinstance(parsed, dict):
                                return SmartNoteMeta.from_dict(parsed)
    return None


# ---------------------------------------------------------------------------
# Span-aware S-Expression Scanner for `.kicad_sch`
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SExprSpan:
    """Exact character span `[start, end)` of a top-level child S-expr inside `(kicad_sch ...)`."""

    tag: str
    start: int
    end: int


def _scan_kicad_sch_children(text: str) -> tuple[int, int, list[SExprSpan]]:
    """Scan top-level children of the root `(kicad_sch ...)` expression.

    Returns `(root_start, root_end, children)` where `root_end` is the index
    immediately after the closing `)` of `(kicad_sch ...)`.
    """
    n = len(text)
    i = 0
    in_string = False
    escape = False
    depth = 0
    root_start = -1
    root_end = -1
    child_start = -1
    children: list[SExprSpan] = []

    while i < n:
        ch = text[i]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            i += 1
            continue

        if ch == '"':
            in_string = True
            i += 1
            continue

        if ch == "(":
            depth += 1
            if depth == 1:
                root_start = i
            elif depth == 2:
                child_start = i
            i += 1
            continue

        if ch == ")":
            if depth == 2 and child_start != -1:
                child_end = i + 1
                # Extract tag name immediately after '('
                j = child_start + 1
                while j < child_end and text[j].isspace():
                    j += 1
                k = j
                while k < child_end and not text[k].isspace() and text[k] not in "()\"":
                    k += 1
                tag = text[j:k]
                children.append(SExprSpan(tag=tag, start=child_start, end=child_end))
                child_start = -1
            elif depth == 1:
                root_end = i + 1
                depth = 0
                break
            depth = max(0, depth - 1)
            i += 1
            continue

        i += 1

    if root_start == -1 or root_end == -1:
        raise ValueError("Invalid .kicad_sch file: missing balanced root (kicad_sch ...) expression")

    return root_start, root_end, children


# ---------------------------------------------------------------------------
# S-expression AST Helpers
# ---------------------------------------------------------------------------

_IMPERIAL_PASSIVE_RE = re.compile(
    r"^(?:R|C|L|D|F|LED|FB|CP|C_Pol|R_Array)_(\d{4})_\d{4}Metric.*$",
    re.IGNORECASE,
)


def extract_pkg_name(footprint: str) -> str:
    """Extract a concise human-readable package name from a KiCad Footprint string.

    Examples:
        "Resistor_SMD:R_0603_1608Metric"           -> "0603"
        "Capacitor_SMD:C_0402_1005Metric"          -> "0402"
        "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"      -> "SOIC-8_3.9x4.9mm_P1.27mm"
        "0603"                                     -> "0603"
    """
    fp = footprint.strip()
    if not fp:
        return ""
    if ":" in fp:
        fp = fp.split(":", 1)[1]
    match = _IMPERIAL_PASSIVE_RE.match(fp)
    if match:
        return match.group(1)
    return fp


def _sym_name(atom: Any) -> str:
    if isinstance(atom, sexpdata.Symbol):
        return atom.value()
    return str(atom)


def _find_child(node: list[Any], tag: str) -> list[Any] | None:
    for item in node[1:]:
        if isinstance(item, list) and item and _sym_name(item[0]) == tag:
            return item
    return None


def _find_children(node: list[Any], tag: str) -> list[list[Any]]:
    return [
        item
        for item in node[1:]
        if isinstance(item, list) and item and _sym_name(item[0]) == tag
    ]


def _extract_properties(node: list[Any]) -> dict[str, str]:
    props: dict[str, str] = {}
    for prop in _find_children(node, "property"):
        if len(prop) >= 3:
            key = _sym_name(prop[1])
            val = _sym_name(prop[2])
            props[key] = val
    return props


def _extract_instance_references(symbol_node: list[Any]) -> dict[str, str]:
    """Extract `{sheet_path: reference}` overrides from a KiCad 8/9/10 `(instances ...)` block."""
    result: dict[str, str] = {}
    instances_node = _find_child(symbol_node, "instances")
    if not instances_node:
        return result
    for proj in _find_children(instances_node, "project"):
        for path_node in _find_children(proj, "path"):
            if len(path_node) < 2:
                continue
            path_str = _sym_name(path_node[1])
            ref_node = _find_child(path_node, "reference")
            if ref_node and len(ref_node) >= 2:
                result[path_str] = _sym_name(ref_node[1])
    return result


# ---------------------------------------------------------------------------
# SmartNote Image Representation & S-Expr Formatter
# ---------------------------------------------------------------------------


@dataclass
class SmartNoteImage:
    """A SmartNote card embedded as a standard KiCad `(image ...)` node."""

    uuid: str
    x: float
    y: float
    scale: float
    png_bytes: bytes
    meta: SmartNoteMeta
    span: tuple[int, int] = (0, 0)

    @property
    def canonical_id(self) -> str:
        """Stable SmartNote identity preserved across KiCad Ctrl+V node UUID regenerations."""
        return self.meta.note_id or self.uuid


def format_image_sexpr(
    *,
    note_uuid: str,
    x: float,
    y: float,
    scale: float,
    png_bytes: bytes,
    indent: str = "\t",
    newline: str = "\n",
) -> str:
    """Format a standard KiCad 9/10 `(image ...)` node with 76-char wrapped Base64 data."""
    b64 = base64.b64encode(png_bytes).decode("ascii")
    chunks = [b64[i : i + _BASE64_LINE_WIDTH] for i in range(0, len(b64), _BASE64_LINE_WIDTH)]

    def _fmt_num(v: float) -> str:
        # Format cleanly like KiCad (avoid trailing ".0" when integer, strip noise)
        if float(v).is_integer():
            return str(int(v))
        return f"{v:.6f}".rstrip("0").rstrip(".")

    lines: list[str] = [
        f"{indent}(image",
        f"{indent}\t(at {_fmt_num(x)} {_fmt_num(y)})",
        f"{indent}\t(scale {_fmt_num(scale)})",
        f'{indent}\t(uuid "{note_uuid}")',
        f"{indent}\t(data",
    ]
    for chunk in chunks:
        lines.append(f'{indent}\t\t"{chunk}"')
    lines.append(f"{indent}\t)")
    lines.append(f"{indent})")
    return newline.join(lines)


# ---------------------------------------------------------------------------
# Main SchematicDocument API
# ---------------------------------------------------------------------------


class SchematicDocument:
    """Lossless reader/writer for KiCad 9/10 `.kicad_sch` schematic files."""

    def __init__(self, text: str, path: Path | None = None) -> None:
        self.text = text
        self.path = path
        # Validate balanced root expression upfront
        _scan_kicad_sch_children(self.text)

    @classmethod
    def load(cls, path: Path | str) -> SchematicDocument:
        file_path = Path(path)
        text = file_path.read_bytes().decode("utf-8")
        return cls(text=text, path=file_path)

    @classmethod
    def from_text(cls, text: str, path: Path | str | None = None) -> SchematicDocument:
        return cls(text=text, path=Path(path) if path is not None else None)

    def get_root_uuid(self) -> str:
        """Return the schematic's top-level `(uuid "...")` string, or empty string."""
        _, _, children = _scan_kicad_sch_children(self.text)
        for span in children:
            if span.tag == "uuid":
                node = sexpdata.loads(self.text[span.start : span.end])
                if isinstance(node, list) and len(node) >= 2:
                    return _sym_name(node[1])
        return ""

    def get_components(
        self,
        *,
        recursive: bool = True,
        include_power: bool = False,
    ) -> dict[str, ComponentInfo]:
        """Extract placed component symbols across this schematic and optional hierarchical sheets."""
        components: dict[str, ComponentInfo] = {}
        root_uuid = self.get_root_uuid()
        root_path = f"/{root_uuid}" if root_uuid else "/"
        visited: set[Path] = set()
        if self.path is not None:
            visited.add(self.path.resolve())

        self._collect_components_into(
            doc=self,
            instance_path=root_path,
            components=components,
            recursive=recursive,
            include_power=include_power,
            visited=visited,
        )
        return components

    @classmethod
    def _collect_components_into(
        cls,
        *,
        doc: SchematicDocument,
        instance_path: str,
        components: dict[str, ComponentInfo],
        recursive: bool,
        include_power: bool,
        visited: set[Path],
    ) -> None:
        _, _, children = _scan_kicad_sch_children(doc.text)

        # 1. Placed symbols in this schematic (direct children only; lib_symbols is skipped)
        for span in children:
            if span.tag != "symbol":
                continue
            node = sexpdata.loads(doc.text[span.start : span.end])
            if not isinstance(node, list):
                continue

            props = _extract_properties(node)
            instance_refs = _extract_instance_references(node)

            # Resolve instance-specific reference if available, else fall back to property
            ref = instance_refs.get(instance_path) or props.get("Reference", "").strip()
            if not ref:
                continue
            if not include_power and ref.startswith("#"):
                continue

            value = props.get("Value", "").strip()
            footprint = props.get("Footprint", "").strip()
            pkg = extract_pkg_name(footprint)

            lib_id_node = _find_child(node, "lib_id")
            lib_id = _sym_name(lib_id_node[1]) if lib_id_node and len(lib_id_node) >= 2 else ""
            uuid_node = _find_child(node, "uuid")
            sym_uuid = _sym_name(uuid_node[1]) if uuid_node and len(uuid_node) >= 2 else ""

            custom_fields = {
                k: v
                for k, v in props.items()
                if k not in ("Reference", "Value", "Footprint") and not k.startswith("ki_")
            }

            if ref in components:
                # Merge multi-unit symbol (e.g. U1 unit 1 + unit 2) without losing populated fields
                existing = components[ref]
                merged_fields = dict(existing.fields)
                for k, v in custom_fields.items():
                    if v and (k not in merged_fields or not merged_fields[k]):
                        merged_fields[k] = v
                components[ref] = ComponentInfo(
                    ref=ref,
                    value=existing.value or value,
                    footprint=existing.footprint or footprint,
                    pkg=existing.pkg or pkg,
                    fields=merged_fields,
                    lib_id=existing.lib_id or lib_id,
                    uuid=existing.uuid or sym_uuid,
                    sheet_path=existing.sheet_path,
                )
            else:
                components[ref] = ComponentInfo(
                    ref=ref,
                    value=value,
                    footprint=footprint,
                    pkg=pkg,
                    fields=custom_fields,
                    lib_id=lib_id,
                    uuid=sym_uuid,
                    sheet_path=instance_path,
                )

        # 2. Hierarchical sub-sheets
        if not recursive or doc.path is None:
            return

        base_dir = doc.path.parent
        for span in children:
            if span.tag != "sheet":
                continue
            node = sexpdata.loads(doc.text[span.start : span.end])
            if not isinstance(node, list):
                continue

            props = _extract_properties(node)
            sheetfile = props.get("Sheetfile") or props.get("Sheet file") or ""
            if not sheetfile:
                continue

            sheet_path = (base_dir / sheetfile).resolve()
            if not sheet_path.is_file():
                continue

            sheet_uuid_node = _find_child(node, "uuid")
            sheet_uuid = (
                _sym_name(sheet_uuid_node[1])
                if sheet_uuid_node and len(sheet_uuid_node) >= 2
                else ""
            )
            child_instance_path = (
                f"{instance_path.rstrip('/')}/{sheet_uuid}" if sheet_uuid else instance_path
            )

            # Avoid infinite recursion on cyclic sheet references, while allowing
            # a non-cyclic reusable sheet to be instantiated along distinct paths
            if sheet_path in visited:
                continue

            sub_doc = cls.load(sheet_path)
            sub_visited = visited | {sheet_path}
            cls._collect_components_into(
                doc=sub_doc,
                instance_path=child_instance_path,
                components=components,
                recursive=True,
                include_power=include_power,
                visited=sub_visited,
            )

    def _parse_image_span(self, span: SExprSpan) -> dict[str, Any] | None:
        node = sexpdata.loads(self.text[span.start : span.end])
        if not isinstance(node, list):
            return None

        at_node = _find_child(node, "at")
        x = float(at_node[1]) if at_node and len(at_node) >= 3 else 0.0
        y = float(at_node[2]) if at_node and len(at_node) >= 3 else 0.0

        scale_node = _find_child(node, "scale")
        scale = float(scale_node[1]) if scale_node and len(scale_node) >= 2 else 1.0

        uuid_node = _find_child(node, "uuid")
        img_uuid = _sym_name(uuid_node[1]) if uuid_node and len(uuid_node) >= 2 else ""

        data_node = _find_child(node, "data")
        if not data_node:
            return None
        b64_str = "".join(_sym_name(chunk) for chunk in data_node[1:])
        try:
            png_bytes = base64.b64decode(b64_str)
        except Exception:
            return None

        return {
            "uuid": img_uuid,
            "x": x,
            "y": y,
            "scale": scale,
            "png_bytes": png_bytes,
            "span": (span.start, span.end),
        }

    def list_smartnotes(self) -> list[SmartNoteImage]:
        """Return all SmartNote `(image ...)` cards in this schematic (ignoring regular images)."""
        _, _, children = _scan_kicad_sch_children(self.text)
        notes: list[SmartNoteImage] = []
        for span in children:
            if span.tag != "image":
                continue
            parsed = self._parse_image_span(span)
            if parsed is None:
                continue
            meta = extract_smartnote_meta(parsed["png_bytes"])
            if meta is None:
                continue
            # Ensure note_id is populated from node UUID if missing in metadata
            if not meta.note_id and parsed["uuid"]:
                meta.note_id = parsed["uuid"]
            notes.append(
                SmartNoteImage(
                    uuid=parsed["uuid"],
                    x=parsed["x"],
                    y=parsed["y"],
                    scale=parsed["scale"],
                    png_bytes=parsed["png_bytes"],
                    meta=meta,
                    span=parsed["span"],
                )
            )
        return notes

    def get_smartnote(self, note_id: str) -> SmartNoteImage | None:
        """Look up a single SmartNote by its UUID."""
        for note in self.list_smartnotes():
            if note.uuid == note_id or note.meta.note_id == note_id:
                return note
        return None

    def upsert_smartnote(
        self,
        *,
        x: float,
        y: float,
        png_bytes: bytes,
        meta: SmartNoteMeta,
        note_id: str | None = None,
        scale: float = 0.25,
    ) -> SmartNoteImage:
        """Insert or update a SmartNote `(image ...)` node losslessly.

        - Embeds `meta` inside the PNG `tEXt` chunk (`KiCadSmartNote`).
        - If an `(image ...)` with matching `uuid` exists, replaces ONLY its exact
          character span in `self.text`.
        - Otherwise inserts the new `(image ...)` node immediately before
          `(sheet_instances ...)` (or before the closing `)` of `(kicad_sch ...)`).
        """
        resolved_id = note_id or meta.note_id or str(uuid_lib.uuid4())
        meta.note_id = resolved_id
        enriched_png = embed_smartnote_meta(png_bytes, meta)

        _, root_end, children = _scan_kicad_sch_children(self.text)

        # Match existing SmartNote image by EITHER its S-expr `(uuid ...)` OR its
        # embedded PNG `tEXt` `meta.note_id` (KiCad 9 regenerates S-expr UUIDs on Ctrl+V!).
        existing_span: SExprSpan | None = None
        node_uuid = resolved_id
        for span in children:
            if span.tag != "image":
                continue
            parsed = self._parse_image_span(span)
            if not parsed:
                continue
            if parsed["uuid"] == resolved_id:
                existing_span = span
                node_uuid = parsed["uuid"] or resolved_id
                break
            existing_meta = extract_smartnote_meta(parsed["png_bytes"])
            if existing_meta is not None and existing_meta.note_id == resolved_id:
                existing_span = span
                node_uuid = parsed["uuid"] or resolved_id
                break

        nl = "\r\n" if "\r\n" in self.text else "\n"

        if existing_span is not None:
            # Preserve exact leading indentation of the existing node
            line_start = self.text.rfind("\n", 0, existing_span.start) + 1
            leading_ws = self.text[line_start : existing_span.start]
            indent = leading_ws if leading_ws.strip() == "" else "\t"
            formatted = format_image_sexpr(
                note_uuid=node_uuid,
                x=x,
                y=y,
                scale=scale,
                png_bytes=enriched_png,
                indent=indent,
                newline=nl,
            )
            # Replace from line_start to existing_span.end (formatted includes leading indent)
            self.text = self.text[:line_start] + formatted + self.text[existing_span.end :]
            new_start = line_start + len(indent)
            new_end = line_start + len(formatted)
        else:
            # Insert right before (sheet_instances ...) if present, else before root ')'
            insert_anchor: SExprSpan | None = None
            for span in children:
                if span.tag == "sheet_instances":
                    insert_anchor = span
                    break

            if insert_anchor is not None:
                insert_pos = self.text.rfind("\n", 0, insert_anchor.start) + 1
                leading_ws = self.text[insert_pos : insert_anchor.start]
                indent = leading_ws if leading_ws.strip() == "" else "\t"
                formatted = format_image_sexpr(
                    note_uuid=node_uuid,
                    x=x,
                    y=y,
                    scale=scale,
                    png_bytes=enriched_png,
                    indent=indent,
                    newline=nl,
                )
                self.text = self.text[:insert_pos] + formatted + nl + self.text[insert_pos:]
                new_start = insert_pos + len(indent)
                new_end = insert_pos + len(formatted)
            else:
                # Insert right before the final closing ')' of (kicad_sch ...)
                close_idx = root_end - 1
                prefix = self.text[:close_idx]
                needs_nl = len(prefix) > 0 and not prefix.endswith("\n")
                formatted = format_image_sexpr(
                    note_uuid=node_uuid,
                    x=x,
                    y=y,
                    scale=scale,
                    png_bytes=enriched_png,
                    indent="\t",
                    newline=nl,
                )
                insertion = (nl if needs_nl else "") + formatted + nl
                self.text = prefix + insertion + self.text[close_idx:]
                new_start = len(prefix) + (len(nl) if needs_nl else 0) + 1
                new_end = len(prefix) + len(insertion) - len(nl)

        return SmartNoteImage(
            uuid=node_uuid,
            x=x,
            y=y,
            scale=scale,
            png_bytes=enriched_png,
            meta=meta,
            span=(new_start, new_end),
        )

    def delete_smartnote(self, note_id: str) -> bool:
        """Delete a SmartNote `(image ...)` node by UUID or embedded `meta.note_id`."""
        _, _, children = _scan_kicad_sch_children(self.text)
        for span in children:
            if span.tag != "image":
                continue
            parsed = self._parse_image_span(span)
            if not parsed:
                continue
            matches = parsed["uuid"] == note_id
            if not matches:
                existing_meta = extract_smartnote_meta(parsed["png_bytes"])
                matches = existing_meta is not None and existing_meta.note_id == note_id
            if matches:
                line_start = self.text.rfind("\n", 0, span.start) + 1
                cut_end = span.end
                if cut_end < len(self.text) and self.text[cut_end] == "\n":
                    cut_end += 1
                elif cut_end + 1 < len(self.text) and self.text[cut_end : cut_end + 2] == "\r\n":
                    cut_end += 2
                self.text = self.text[:line_start] + self.text[cut_end:]
                return True
        return False

    def save(self, path: Path | str | None = None) -> Path:
        """Write the modified `.kicad_sch` back to disk in UTF-8."""
        target = Path(path) if path is not None else self.path
        if target is None:
            raise ValueError("No target path provided and document has no associated file path")
        target.write_text(self.text, encoding="utf-8", newline="")
        self.path = target
        return target
