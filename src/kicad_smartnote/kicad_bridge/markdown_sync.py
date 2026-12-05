"""Bidirectional synchronization between KiCad SmartNote cards and named project `.md` files.

Stores every SmartNote's editable Markdown + formula source as a clean, Git-friendly
plaintext file under `<kicad_project_dir>/smartnotes/<卡片名称>.md` with lightweight
YAML frontmatter:

    ---
    name: 整流桥RC滤波计算
    note_id: 11111111-2222-3333-4444-555555555555
    schematic: rectifier.kicad_sch
    theme: light
    ---

    ### 整流桥RC滤波计算
    ...

Capabilities:
- Human-readable filenames driven by the user's card name (like KiCad hierarchical
  sheet names -> `.kicad_sch` files), falling back to the first Markdown heading
  when unnamed, and auto-deduplicating on collisions (`名称_2.md`).
- Safe renaming: changing a card's name cleanly renames the existing `.md` file
  without leaving orphan duplicates, while keeping `note_id` immutable.
- Reverse sync (external editor `.md` save -> `.kicad_sch` card): parses edited `.md`,
  evaluates formulas against the latest schematic components, re-renders the 4x PNG
  card, and writes it back losslessly into `.kicad_sch` at its exact `(x, y)` position.
"""

from __future__ import annotations

import datetime
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from kicad_smartnote.engine.evaluator import ComponentInfo, TemplateResult, render_template
from kicad_smartnote.kicad_bridge.sexpr_parser import (
    DEFAULT_BG_MODE,
    SchematicDocument,
    SmartNoteMeta,
    normalize_bg_mode,
)

SMARTNOTES_DIR_NAME = "smartnotes"

_FRONTMATTER_RE = re.compile(
    r"\A\ufeff?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)",
    re.DOTALL,
)
_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
_INVALID_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


@dataclass(slots=True)
class MarkdownNoteFile:
    """Parsed representation of a `<project>/smartnotes/*.md` file."""

    path: Path
    note_id: str
    source: str
    name: str = ""
    theme: str = "light"
    bg_mode: str = DEFAULT_BG_MODE
    transparent_bg: bool = False
    schematic: str = ""


@dataclass(slots=True)
class MarkdownSyncResult:
    """Outcome of reverse-syncing an externally edited `.md` file back into a schematic."""

    md_path: Path
    schematic_path: Path
    note_id: str
    source: str
    name: str = ""
    theme: str = "light"
    bg_mode: str = DEFAULT_BG_MODE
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


def _looks_like_uuid(text: str) -> bool:
    return bool(_UUID_RE.match(text.strip()))


def sanitize_filename_stem(raw_name: str, *, fallback: str = "smartnote") -> str:
    """Convert an arbitrary card name into a clean, cross-platform Windows/POSIX file stem."""
    cleaned = _INVALID_FILENAME_CHARS_RE.sub("_", str(raw_name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ._-")
    if cleaned.lower().endswith(".md"):
        cleaned = cleaned[:-3].strip(" ._-")
    if len(cleaned) > 60:
        cleaned = cleaned[:60].strip(" ._-")
    if not cleaned or cleaned.upper() in _WINDOWS_RESERVED_NAMES:
        fb = _INVALID_FILENAME_CHARS_RE.sub("_", str(fallback or "smartnote").strip()).strip(" .")
        return fb or "smartnote"
    return cleaned


def infer_note_name(name: str, source: str, note_id: str = "") -> str:
    """Resolve a human-readable card name from explicit `name`, first Markdown heading, or short ID."""
    explicit = str(name or "").strip()
    if explicit:
        return explicit

    for raw_line in _normalize_newlines(source).splitlines():
        line = raw_line.strip()
        if not line:
            continue
        # Strip leading Markdown heading/blockquote/list prefixes and inline formatting
        candidate = re.sub(r"^[#>\-\*\+\d.\s]+", "", line).strip()
        candidate = re.sub(r"[`*_~]+", "", candidate).strip()
        # Avoid taking a raw formula/table delimiter as a title
        if not candidate or candidate.startswith("|") or candidate.startswith("$$"):
            continue
        if len(candidate) > 40:
            candidate = candidate[:40].strip()
        if candidate:
            return candidate

    short_id = note_id.strip()[:8]
    return f"note_{short_id}" if short_id else "smartnote"


def format_note_markdown(
    note_id: str,
    source: str,
    *,
    name: str = "",
    schematic_name: str = "",
    theme: str = "light",
    bg_mode: str | None = None,
    transparent_bg: bool | None = None,
) -> str:
    """Serialize a SmartNote into a clean Markdown document with YAML frontmatter."""
    clean_theme = "dark" if str(theme).strip().lower() == "dark" else "light"
    resolved_bg = normalize_bg_mode(bg_mode, transparent_bg)
    clean_name = str(name or "").strip()
    lines = ["---"]
    if clean_name:
        lines.append(f"name: {clean_name}")
    lines.append(f"note_id: {note_id.strip()}")
    if schematic_name.strip():
        lines.append(f"schematic: {schematic_name.strip()}")
    lines.append(f"theme: {clean_theme}")
    lines.append(f"bg_mode: {resolved_bg}")
    if resolved_bg == "transparent":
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
    name = ""
    schematic = fallback_schematic
    theme = "light"
    raw_bg_mode: str | None = None
    raw_transparent: bool | None = None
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
            elif key_l == "name" and val:
                name = val
            elif key_l == "schematic" and val:
                schematic = val
            elif key_l == "theme" and val.lower() in {"light", "dark"}:
                theme = val.lower()
            elif key_l == "bg_mode" and val:
                raw_bg_mode = val.lower()
            elif key_l == "transparent_bg":
                raw_transparent = val.lower() in {"true", "1", "yes", "on"}

    resolved_bg = normalize_bg_mode(raw_bg_mode, raw_transparent)

    # If frontmatter omitted `name` and filename is human-readable (not raw UUID), adopt stem as name
    if not name and path is not None and not _looks_like_uuid(path.stem):
        name = path.stem

    body = body.lstrip("\n").rstrip("\n")
    return MarkdownNoteFile(
        path=path or Path(f"{sanitize_filename_stem(name or note_id)}.md"),
        note_id=note_id,
        source=body,
        name=name,
        theme=theme,
        bg_mode=resolved_bg,
        transparent_bg=(resolved_bg == "transparent"),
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


def find_existing_note_markdown(schematic_path: Path | str, note_id: str) -> Path | None:
    """Return the existing `.md` file belonging to `note_id` under `smartnotes/`, or `None`."""
    notes_dir = smartnotes_dir_for(schematic_path)
    if not notes_dir.is_dir():
        return None

    # Scan all `.md` files and match by frontmatter `note_id` (preferring human-named over legacy UUID)
    legacy_uuid_path = notes_dir / f"{note_id}.md"
    for candidate in sorted(notes_dir.glob("*.md")):
        if os.path.normcase(str(candidate)) == os.path.normcase(str(legacy_uuid_path)):
            continue
        try:
            parsed = read_note_markdown(candidate)
            if parsed.note_id == note_id:
                return candidate
        except OSError:
            continue

    if legacy_uuid_path.is_file():
        return legacy_uuid_path
    return None


def find_note_markdown_path(
    schematic_path: Path | str,
    note_id: str,
    *,
    name: str = "",
    source: str = "",
) -> Path:
    """Locate existing `.md` file for `note_id` (even if renamed), else compute its target named path."""
    existing = find_existing_note_markdown(schematic_path, note_id)
    if existing is not None:
        return existing
    effective_name = infer_note_name(name, source, note_id)
    return _allocate_named_path(schematic_path, note_id, effective_name)


def _allocate_named_path(
    schematic_path: Path | str,
    note_id: str,
    desired_name: str,
    *,
    current_path: Path | None = None,
) -> Path:
    """Compute `<project>/smartnotes/<sanitized_name>.md`, deduplicating if owned by another card."""
    notes_dir = smartnotes_dir_for(schematic_path)
    base_stem = sanitize_filename_stem(desired_name, fallback=f"note_{note_id[:8]}" if note_id else "smartnote")
    current_key = os.path.normcase(str(current_path.resolve())) if current_path else ""

    for idx in range(1, 1000):
        stem = base_stem if idx == 1 else f"{base_stem}_{idx}"
        candidate = (notes_dir / f"{stem}.md").resolve()
        if os.path.normcase(str(candidate)) == current_key:
            return candidate
        if not candidate.exists():
            return candidate
        try:
            parsed = read_note_markdown(candidate)
            if parsed.note_id == note_id:
                return candidate
        except OSError:
            continue

    return (notes_dir / f"{base_stem}_{note_id[:8]}.md").resolve()


def write_note_markdown(
    schematic_path: Path | str,
    *,
    note_id: str,
    source: str,
    name: str = "",
    theme: str = "light",
    bg_mode: str | None = None,
    transparent_bg: bool | None = None,
) -> tuple[Path, bool]:
    """Write, rename, or update `<project>/smartnotes/<卡片名称>.md` only if content or name changed.

    Returns `(md_path, wrote_or_renamed)`.
    """
    sch = Path(schematic_path).resolve()
    existing = find_existing_note_markdown(sch, note_id)
    explicit_name = str(name or "").strip()

    if explicit_name:
        effective_name = explicit_name
        target_path = _allocate_named_path(sch, note_id, effective_name, current_path=existing)
    elif existing is not None and not _looks_like_uuid(existing.stem):
        # Preserve a user-renamed file stem when no explicit new name was provided
        try:
            prev_parsed = read_note_markdown(existing)
            effective_name = prev_parsed.name or existing.stem
        except OSError:
            effective_name = existing.stem
        target_path = existing.resolve()
    else:
        effective_name = infer_note_name("", source, note_id)
        target_path = _allocate_named_path(sch, note_id, effective_name, current_path=existing)

    target_path.parent.mkdir(parents=True, exist_ok=True)

    formatted = format_note_markdown(
        note_id=note_id,
        source=source,
        name=effective_name,
        schematic_name=sch.name,
        theme=theme,
        bg_mode=bg_mode,
        transparent_bg=transparent_bg,
    )

    renamed = False
    if existing is not None and os.path.normcase(str(existing.resolve())) != os.path.normcase(str(target_path)):
        try:
            existing.rename(target_path)
            renamed = True
        except OSError:
            pass

    if target_path.is_file():
        try:
            current_text = _normalize_newlines(target_path.read_text(encoding="utf-8").lstrip("\ufeff"))
            if current_text == formatted:
                return target_path, renamed
        except OSError:
            pass

    target_path.write_text(formatted, encoding="utf-8", newline="\n")
    return target_path, True


def export_schematic_notes_to_markdown(
    schematic_path: Path | str,
    *,
    overwrite_existing: bool = False,
) -> list[Path]:
    """Export SmartNotes embedded in `schematic_path` into `<project>/smartnotes/<name>.md`.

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
        stable_id = note.canonical_id
        existing_path = find_existing_note_markdown(sch, stable_id)
        if not overwrite_existing and existing_path is not None and existing_path.is_file():
            continue
        md_path, did_write = write_note_markdown(
            sch,
            note_id=stable_id,
            source=note.meta.source,
            name=note.meta.name,
            theme=note.meta.theme,
            bg_mode=note.meta.bg_mode,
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
      - Skips work when `source`, `name`, and `theme` are unchanged (unless `force=True`).
      - Re-renders 4x PNG against current schematic components and updates the card
        losslessly at its exact `(x, y)` coordinates.
    - If `note_id` is not yet saved inside `.kicad_sch`:
      - Still evaluates & renders the PNG so the companion can refresh `📋 粘贴` cache.
    """
    t0 = time.perf_counter()
    md_file = Path(md_path).resolve()
    default_sch = Path(schematic_path).resolve()
    parsed = read_note_markdown(md_file, fallback_schematic=default_sch.name)
    target_sch = resolve_target_schematic(parsed, default_sch)

    effective_name = parsed.name or infer_note_name("", parsed.source, parsed.note_id)
    result = MarkdownSyncResult(
        md_path=md_file,
        schematic_path=target_sch,
        note_id=parsed.note_id,
        source=parsed.source,
        name=effective_name,
        theme=parsed.theme,
        bg_mode=parsed.bg_mode,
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
        same_bg = normalize_bg_mode(existing.meta.bg_mode) == parsed.bg_mode
        existing_effective_name = infer_note_name(
            existing.meta.name, existing.meta.source, existing.uuid
        )
        same_name = (not parsed.name) or (parsed.name == existing_effective_name)
        if not force and same_source and same_theme and same_bg and same_name:
            result.elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return result
        dpr = max(1.0, float(existing.meta.dpi) / 96.0) if existing.meta.dpi else 4.0
    else:
        dpr = 4.0

    try:
        rendered_card, new_meta, eval_res = renderer.render_smartnote(  # type: ignore[attr-defined]
            parsed.source,
            components,
            note_id=parsed.note_id,
            name=effective_name,
            theme=parsed.theme,
            bg_mode=parsed.bg_mode,
            dpr=dpr,
            show_status=True,
        )
    except TypeError:
        # Compatibility with lightweight mock renderers in tests that don't accept `name=`/`bg_mode=`
        rendered_card, new_meta, eval_res = renderer.render_smartnote(  # type: ignore[attr-defined]
            parsed.source,
            components,
            note_id=parsed.note_id,
            theme=parsed.theme,
            transparent_bg=parsed.transparent_bg,
            dpr=dpr,
            show_status=True,
        )
        new_meta.name = effective_name
        new_meta.bg_mode = parsed.bg_mode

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


_IGNORED_SCAN_DIRS = frozenset({".git", ".venv", "__pycache__", "smartnotes", "backups", "backup"})


@dataclass
class ProjectNotesExportResult:
    """Summary of exporting all SmartNote cards across a KiCad project into one root Markdown file."""

    output_path: Path
    project_root: Path
    project_name: str
    schematic_count: int = 0
    note_count: int = 0
    sheet_note_counts: dict[str, int] = field(default_factory=dict)


def find_project_root(schematic_path: Path | str) -> tuple[Path, str]:
    """Locate the KiCad project root directory (containing `*.kicad_pro`) and project name."""
    sch = Path(schematic_path).resolve()
    start_dir = sch.parent if sch.is_file() or sch.suffix else sch
    cur = start_dir
    for _ in range(4):
        pro_files = sorted(cur.glob("*.kicad_pro"))
        if pro_files:
            # Prefer a .kicad_pro matching the schematic stem if multiple exist
            matched = next((p for p in pro_files if p.stem == sch.stem), pro_files[0])
            return cur, matched.stem
        if cur.parent == cur:
            break
        cur = cur.parent
    return start_dir, sch.stem


def discover_project_schematics(
    project_root: Path,
    *,
    primary_sch: Path | None = None,
    project_name: str = "",
) -> list[Path]:
    """Discover all `.kicad_sch` files under `project_root`, skipping backup/hidden directories."""
    found: list[Path] = []
    root = project_root.resolve()
    for p in sorted(root.rglob("*.kicad_sch")):
        rel_parts = p.relative_to(root).parts[:-1]
        if any(
            part.startswith(".")
            or part.lower() in _IGNORED_SCAN_DIRS
            or part.lower().endswith("-backups")
            for part in rel_parts
        ):
            continue
        found.append(p.resolve())

    if primary_sch is not None and primary_sch.resolve().is_file():
        prim = primary_sch.resolve()
        if prim not in found:
            found.insert(0, prim)

    # Sort so root `<project_name>.kicad_sch` comes first, then `primary_sch`, then remaining sheets
    def _sort_key(path: Path) -> tuple[int, int, str]:
        is_root_pro = 0 if (project_name and path.parent == root and path.stem == project_name) else 1
        is_primary = 0 if (primary_sch is not None and path == primary_sch.resolve()) else 1
        return (is_root_pro, is_primary, path.relative_to(root).as_posix().lower() if path.is_relative_to(root) else str(path).lower())

    found.sort(key=_sort_key)
    return found


def export_project_notes_markdown(
    schematic_path: Path | str,
    output_path: Path | str | None = None,
    *,
    lang: str = "zh_CN",
) -> ProjectNotesExportResult:
    """Aggregate all SmartNote cards across all schematics in a KiCad project into one root `.md` file.

    Evaluates all `{{ ... }}` parametric expressions against the project's latest component values
    so the exported Markdown file is self-contained and ready to view in VS Code / Obsidian / GitHub.
    """
    sch = Path(schematic_path).resolve()
    project_root, project_name = find_project_root(sch)
    out_file = (
        Path(output_path).resolve()
        if output_path is not None
        else (project_root / f"{project_name}_DesignNotes.md")
    )

    schematics = discover_project_schematics(
        project_root, primary_sch=sch, project_name=project_name
    )

    # 1. Build unified component dictionary across all project schematics
    all_components: dict[str, ComponentInfo] = {}
    sheet_docs: list[tuple[Path, SchematicDocument]] = []
    for sch_file in schematics:
        try:
            doc = SchematicDocument.load(sch_file)
        except Exception:
            continue
        sheet_docs.append((sch_file, doc))
        for ref, comp in doc.get_components(recursive=True).items():
            all_components.setdefault(ref, comp)

    # 2. Collect SmartNotes per sheet (deduplicated by canonical note_id, preferring smartnotes/*.md edits)
    is_zh = str(lang).lower().startswith("zh")
    seen_ids: set[str] = set()
    # list of (sheet_rel_label, list of (note_name, note_id, evaluated_md, ref_summary, errors))
    grouped_sections: list[tuple[str, list[tuple[str, str, str, list[str], list[str]]]]] = []
    sheet_note_counts: dict[str, int] = {}
    total_notes = 0

    for sch_file, doc in sheet_docs:
        notes = doc.list_smartnotes()
        if not notes:
            continue
        rel_label = (
            sch_file.relative_to(project_root).as_posix()
            if sch_file.is_relative_to(project_root)
            else sch_file.name
        )
        entries: list[tuple[str, str, str, list[str], list[str]]] = []
        for note in notes:
            cid = note.canonical_id
            if cid in seen_ids:
                continue
            seen_ids.add(cid)

            src = note.meta.source
            name = note.meta.name
            disk_md = find_existing_note_markdown(sch_file, cid)
            if disk_md is not None and disk_md.is_file():
                try:
                    parsed = read_note_markdown(disk_md, fallback_schematic=sch_file.name)
                    if parsed.source.strip():
                        src = parsed.source
                        name = parsed.name or name
                except OSError:
                    pass

            display_name = infer_note_name(name, src, cid)
            eval_res = render_template(src, all_components)
            ref_items = [
                f"`{r}`={all_components[r].value}"
                for r in eval_res.referenced_refs
                if r in all_components
            ]
            entries.append((display_name, cid, eval_res.rendered.strip(), ref_items, list(eval_res.errors)))

        if entries:
            grouped_sections.append((rel_label, entries))
            sheet_note_counts[rel_label] = len(entries)
            total_notes += len(entries)

    # 3. Also collect any standalone `.md` files under `<project_root>/smartnotes/` not yet placed on sheets
    notes_dir = project_root / SMARTNOTES_DIR_NAME
    standalone_entries: list[tuple[str, str, str, list[str], list[str]]] = []
    if notes_dir.is_dir():
        for md_file in sorted(notes_dir.glob("*.md")):
            try:
                parsed = read_note_markdown(md_file)
            except OSError:
                continue
            if not parsed.source.strip():
                continue
            if parsed.note_id and parsed.note_id in seen_ids:
                continue
            if parsed.note_id:
                seen_ids.add(parsed.note_id)
            display_name = parsed.name or md_file.stem
            eval_res = render_template(parsed.source, all_components)
            ref_items = [
                f"`{r}`={all_components[r].value}"
                for r in eval_res.referenced_refs
                if r in all_components
            ]
            standalone_entries.append(
                (display_name, parsed.note_id or md_file.stem, eval_res.rendered.strip(), ref_items, list(eval_res.errors))
            )
    if standalone_entries:
        standalone_label = "smartnotes/ (未放置到图纸)" if is_zh else "smartnotes/ (Unplaced Notes)"
        grouped_sections.append((standalone_label, standalone_entries))
        sheet_note_counts[standalone_label] = len(standalone_entries)
        total_notes += len(standalone_entries)

    # 4. Compose the aggregated Markdown document
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines: list[str] = []
    if is_zh:
        lines.append(f"# {project_name} — 设计笔记汇总")
        lines.append("")
        lines.append(
            f"> 由 **KiCad SmartNote** 自动汇总导出 · 导出时间：{now_str} · "
            f"扫描图纸：{len(sheet_docs)} 张 · 笔记卡片：{total_notes} 条"
        )
    else:
        lines.append(f"# {project_name} — Design Notes Summary")
        lines.append("")
        lines.append(
            f"> Exported by **KiCad SmartNote** · Generated: {now_str} · "
            f"Schematics scanned: {len(sheet_docs)} · Notes: {total_notes}"
        )
    lines.append("")

    if not grouped_sections:
        lines.append(
            "_当前工程中暂未发现 SmartNote 笔记卡片。_"
            if is_zh
            else "_No SmartNote cards were found in this project._"
        )
        lines.append("")
    else:
        lines.append("## 目录" if is_zh else "## Table of Contents")
        lines.append("")
        for sheet_label, entries in grouped_sections:
            lines.append(f"- **{sheet_label}**")
            for display_name, _, _, _, _ in entries:
                lines.append(f"  - {display_name}")
        lines.append("")
        lines.append("---")
        lines.append("")

        for sheet_label, entries in grouped_sections:
            lines.append(f"## 📄 {sheet_label}")
            lines.append("")
            for display_name, _, rendered_md, ref_items, errors in entries:
                lines.append(f"### {display_name}")
                lines.append("")
                lines.append(rendered_md)
                lines.append("")
                if ref_items:
                    prefix = "**引用元件**" if is_zh else "**Referenced Components**"
                    lines.append(f"> {prefix}: {', '.join(ref_items)}")
                    lines.append("")
                if errors:
                    warn_prefix = "**⚠ 计算警告**" if is_zh else "**⚠ Evaluation Warnings**"
                    lines.append(f"> {warn_prefix}: `{'; '.join(errors)}`")
                    lines.append("")
                lines.append("---")
                lines.append("")

    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")

    return ProjectNotesExportResult(
        output_path=out_file,
        project_root=project_root,
        project_name=project_name,
        schematic_count=len(sheet_docs),
        note_count=total_notes,
        sheet_note_counts=sheet_note_counts,
    )
