"""Bidirectional synchronization between KiCad SmartNote cards and project `.md` files.

Stores every SmartNote's editable Markdown + formula source as a clean, Git-friendly
plaintext file under `<kicad_project_dir>/smartnotes/<note_id>.md` with lightweight
YAML frontmatter:

    ---
    note_id: 11111111-2222-3333-4444-555555555555
    schematic: rectifier.kicad_sch
    theme: light
    ---

    ### 设计参数校验
    ...

Capabilities:
- Forward sync (KiCad / SmartNote editor -> `.md`): writes/updates `.md` whenever a
  card is created, edited, or bound to a schematic (only writes on actual change).
- Reverse sync (external editor `.md` save -> `.kicad_sch` card): parses the edited
  `.md`, evaluates formulas against the latest schematic components, re-renders the
  4x PNG card, and writes it back losslessly into `.kicad_sch` while preserving the
  card's exact `(x, y)` coordinates.
- Supports user-renamed `.md` files inside `smartnotes/` by matching `note_id:` in
  frontmatter, and gracefully falls back to filename stem if frontmatter is removed.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from engine.evaluator import TemplateResult
from kicad_bridge.sexpr_parser import SchematicDocument, SmartNoteMeta

SMARTNOTES_DIR_NAME = "smartnotes"

_FRONTMATTER_RE = re.compile(
    r"\A\ufeff?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)",
    re.DOTALL,
)


@dataclass(slots=True)
class MarkdownNoteFile:
    """Parsed representation of a `<project>/smartnotes/*.md` file."""

    path: Path
    note_id: str
    source: str
    theme: str = "light"
    transparent_bg: bool = False
    schematic: str = ""


@dataclass(slots=True)
class MarkdownSyncResult:
    """Outcome of reverse-syncing an externally edited `.md` file back into a schematic."""

    md_path: Path
    schematic_path: Path
    note_id: str
    source: str
    theme: str = "light"
    transparent_bg: bool = False
    updated: bool = False
    wrote_schematic: bool = False
    in_schematic: bool = False
    x: float = 100.0
    y: float = 80.0
    scale: float = 0.372
    png_bytes: bytes = b""
    meta: SmartNoteMeta | None = None
    eval_result: TemplateResult | None = None
    elapsed_ms: float = 0.0
    errors: list[str] = field(default_factory=list)


def smartnotes_dir_for(schematic_path: Path | str) -> Path:
    """Return `<kicad_project_dir>/smartnotes` for the given schematic file."""
    return Path(schematic_path).resolve().parent / SMARTNOTES_DIR_NAME


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def format_note_markdown(
    note_id: str,
    source: str,
    *,
    schematic_name: str = "",
    theme: str = "light",
    transparent_bg: bool = False,
) -> str:
    """Serialize a SmartNote into a clean Markdown document with YAML frontmatter."""
    clean_theme = "dark" if str(theme).strip().lower() == "dark" else "light"
    lines = ["---", f"note_id: {note_id.strip()}"]
    if schematic_name.strip():
        lines.append(f"schematic: {schematic_name.strip()}")
    lines.append(f"theme: {clean_theme}")
    if transparent_bg:
        lines.append("transparent_bg: true")
    lines.append("---")
    lines.append("")

    body = _normalize_newlines(source).strip("\n")
    return "\n".join(lines) + body + "\n"


def parse_note_markdown(
    text: str,
    *,
    path: Path | None = None,
    fallback_note_id: str = "",
    fallback_schematic: str = "",
) -> MarkdownNoteFile:
    """Parse a SmartNote `.md` file (with or without YAML frontmatter)."""
    normalized = _normalize_newlines(text.lstrip("\ufeff"))
    note_id = fallback_note_id or (path.stem if path is not None else "")
    schematic = fallback_schematic
    theme = "light"
    transparent_bg = False
    body = normalized

    match = _FRONTMATTER_RE.match(normalized)
    if match:
        header_block = match.group(1)
        body = normalized[match.end() :]
        for raw_line in header_block.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or ":" not in line:
                continue
            key, _, raw_val = line.partition(":")
            key_l = key.strip().lower()
            val = raw_val.strip().strip('"').strip("'").strip()
            if key_l == "note_id" and val:
                note_id = val
            elif key_l == "schematic" and val:
                schematic = val
            elif key_l == "theme" and val.lower() in {"light", "dark"}:
                theme = val.lower()
            elif key_l == "transparent_bg":
                transparent_bg = val.lower() in {"true", "1", "yes", "on"}

    # Strip leading blank separator lines added after frontmatter, keep internal layout
    body = body.lstrip("\n").rstrip("\n")
    return MarkdownNoteFile(
        path=path or Path(f"{note_id}.md"),
        note_id=note_id,
        source=body,
        theme=theme,
        transparent_bg=transparent_bg,
        schematic=schematic,
    )


def read_note_markdown(
    md_path: Path | str,
    *,
    fallback_schematic: str = "",
) -> MarkdownNoteFile:
    """Read and parse a SmartNote `.md` file from disk."""
    p = Path(md_path).resolve()
    raw = p.read_text(encoding="utf-8")
    return parse_note_markdown(
        raw,
        path=p,
        fallback_note_id=p.stem,
        fallback_schematic=fallback_schematic,
    )


def find_note_markdown_path(schematic_path: Path | str, note_id: str) -> Path:
    """Locate existing `.md` file for `note_id` (even if renamed), else return default path."""
    notes_dir = smartnotes_dir_for(schematic_path)
    default_path = notes_dir / f"{note_id}.md"
    if default_path.is_file():
        return default_path

    if notes_dir.is_dir():
        for candidate in sorted(notes_dir.glob("*.md")):
            try:
                parsed = read_note_markdown(candidate)
                if parsed.note_id == note_id:
                    return candidate
            except OSError:
                continue
    return default_path


def write_note_markdown(
    schematic_path: Path | str,
    *,
    note_id: str,
    source: str,
    theme: str = "light",
    transparent_bg: bool = False,
) -> tuple[Path, bool]:
    """Write or update `<project>/smartnotes/<note_id>.md` only if content changed.

    Returns `(md_path, wrote_file)`.
    """
    sch = Path(schematic_path).resolve()
    md_path = find_note_markdown_path(sch, note_id)
    md_path.parent.mkdir(parents=True, exist_ok=True)

    formatted = format_note_markdown(
        note_id=note_id,
        source=source,
        schematic_name=sch.name,
        theme=theme,
        transparent_bg=transparent_bg,
    )

    if md_path.is_file():
        try:
            existing = _normalize_newlines(md_path.read_text(encoding="utf-8").lstrip("\ufeff"))
            if existing == formatted:
                return md_path, False
        except OSError:
            pass

    md_path.write_text(formatted, encoding="utf-8", newline="\n")
    return md_path, True


def export_schematic_notes_to_markdown(
    schematic_path: Path | str,
    *,
    overwrite_existing: bool = False,
) -> list[Path]:
    """Export SmartNotes embedded in `schematic_path` into `<project>/smartnotes/*.md`.

    When `overwrite_existing=False` (default for initial project bind), existing `.md`
    files that already exist on disk are preserved so external user edits are never
    accidentally clobbered.
    """
    sch = Path(schematic_path).resolve()
    if not sch.is_file():
        return []
    doc = SchematicDocument.load(sch)
    notes = doc.list_smartnotes()
    if not notes:
        return []

    written: list[Path] = []
    for note in notes:
        existing_path = find_note_markdown_path(sch, note.uuid)
        if not overwrite_existing and existing_path.is_file():
            continue
        md_path, did_write = write_note_markdown(
            sch,
            note_id=note.uuid,
            source=note.meta.source,
            theme=note.meta.theme,
            transparent_bg=False,
        )
        if did_write:
            written.append(md_path)
    return written


def resolve_target_schematic(
    md_note: MarkdownNoteFile,
    default_schematic: Path | str,
) -> Path:
    """Resolve which `.kicad_sch` file a `.md` note belongs to."""
    fallback = Path(default_schematic).resolve()
    if md_note.schematic:
        candidate = (fallback.parent / md_note.schematic).resolve()
        if candidate.is_file():
            return candidate
    return fallback


def sync_markdown_to_schematic(
    md_path: Path | str,
    schematic_path: Path | str,
    renderer: object,
    *,
    force: bool = False,
) -> MarkdownSyncResult:
    """Reverse-sync an externally modified `.md` file back into its `.kicad_sch` card.

    - If `note_id` exists in the target `.kicad_sch`:
      - Skips work when `source` and `theme` are unchanged (unless `force=True`).
      - Re-renders 4x PNG against current schematic components and updates the card
        losslessly at its exact `(x, y)` coordinates.
    - If `note_id` is not yet saved inside `.kicad_sch` (e.g., created live and not
      yet saved in KiCad, or a newly authored `.md` file):
      - Still evaluates & renders the PNG so the companion can refresh `📋 粘贴` cache.
    """
    t0 = time.perf_counter()
    md_file = Path(md_path).resolve()
    default_sch = Path(schematic_path).resolve()
    parsed = read_note_markdown(md_file, fallback_schematic=default_sch.name)
    target_sch = resolve_target_schematic(parsed, default_sch)

    result = MarkdownSyncResult(
        md_path=md_file,
        schematic_path=target_sch,
        note_id=parsed.note_id,
        source=parsed.source,
        theme=parsed.theme,
        transparent_bg=parsed.transparent_bg,
    )

    if not parsed.source.strip() or not target_sch.is_file():
        result.elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return result

    doc = SchematicDocument.load(target_sch)
    components = doc.get_components(recursive=True)
    existing = doc.get_smartnote(parsed.note_id)

    if existing is not None:
        result.in_schematic = True
        result.x = existing.x
        result.y = existing.y
        same_source = _normalize_newlines(existing.meta.source).strip("\n") == parsed.source
        same_theme = existing.meta.theme == parsed.theme
        if not force and same_source and same_theme:
            result.elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return result
        dpr = max(1.0, float(existing.meta.dpi) / 96.0) if existing.meta.dpi else 4.0
    else:
        dpr = 4.0

    rendered_card, new_meta, eval_res = renderer.render_smartnote(  # type: ignore[attr-defined]
        parsed.source,
        components,
        note_id=parsed.note_id,
        theme=parsed.theme,
        transparent_bg=parsed.transparent_bg,
        dpr=dpr,
        show_status=True,
    )

    result.updated = True
    result.scale = rendered_card.kicad_scale
    result.png_bytes = rendered_card.png_bytes
    result.meta = new_meta
    result.eval_result = eval_res
    result.errors = list(eval_res.errors)

    if existing is not None:
        doc.upsert_smartnote(
            note_id=parsed.note_id,
            x=existing.x,
            y=existing.y,
            scale=rendered_card.kicad_scale,
            png_bytes=rendered_card.png_bytes,
            meta=new_meta,
        )
        doc.save(target_sch)
        result.wrote_schematic = True

    result.elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return result
