"""Watchdog-based `.kicad_sch` save monitor and automatic SmartNote recalculation engine.

Core guarantees:
- Detects KiCad 9/10 saves (both in-place writes and atomic temp-file renames)
  across the root schematic and any hierarchical sub-sheets.
- Debounces rapid burst filesystem events (~250 ms) and suppresses self-write
  feedback loops via SHA-256 content fingerprinting + short cooldown window.
- Safely marshals background `watchdog` events onto the Qt GUI thread so
  `CardRenderer` (QWebEngineView) can re-render affected 4x PNG cards in <1 s.
"""

from __future__ import annotations

import hashlib
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QTimer, Signal
from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from kicad_smartnote.engine.evaluator import ComponentInfo, render_template
from kicad_smartnote.kicad_bridge.markdown_sync import (
    SMARTNOTES_DIR_NAME,
    MarkdownSyncResult,
    smartnotes_dir_for,
    sync_markdown_to_schematic,
)
from kicad_smartnote.kicad_bridge.sexpr_parser import SchematicDocument, SmartNoteImage


@dataclass
class RecalcSummary:
    """Summary returned by a single recalculation pass over a `.kicad_sch` file."""

    schematic_path: Path
    total_notes: int = 0
    updated_note_ids: list[str] = field(default_factory=list)
    changed_refs: dict[str, tuple[str, str]] = field(default_factory=dict)
    missing_refs: list[str] = field(default_factory=list)
    elapsed_ms: float = 0.0
    wrote_file: bool = False


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def detect_changed_refs(
    note: SmartNoteImage,
    components: dict[str, ComponentInfo],
) -> tuple[dict[str, tuple[str, str]], list[str]]:
    """Return `(changed_refs, missing_refs)` comparing a note's snapshot to live components."""
    changed: dict[str, tuple[str, str]] = {}
    missing: list[str] = []

    refs_to_check = list(dict.fromkeys([*note.meta.referenced_refs, *note.meta.last_values.keys()]))
    for ref in refs_to_check:
        prev_val = note.meta.last_values.get(ref)
        comp = components.get(ref)
        if comp is None:
            missing.append(ref)
            if prev_val is not None:
                changed[ref] = (prev_val, "<DELETED>")
        elif prev_val is not None and comp.value != prev_val:
            changed[ref] = (prev_val, comp.value)
        elif prev_val is None:
            # Previously missing component now exists again
            changed[ref] = ("<MISSING>", comp.value)
    return changed, missing


def recalculate_schematic(
    schematic_path: Path | str,
    renderer: object,
    *,
    force: bool = False,
) -> RecalcSummary:
    """Inspect all SmartNote cards in `schematic_path`, re-render stale ones, and save losslessly.

    `renderer` must expose `.render_smartnote(source, components, note_id=..., theme=..., dpr=...)`
    (satisfied by `ui.card_renderer.CardRenderer` or a lightweight mock in unit tests).
    """
    t0 = time.perf_counter()
    path = Path(schematic_path)
    doc = SchematicDocument.load(path)
    components = doc.get_components(recursive=True)
    notes = doc.list_smartnotes()

    summary = RecalcSummary(schematic_path=path, total_notes=len(notes))
    if not notes:
        summary.elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return summary

    dirty = False
    for note in notes:
        changed, missing = detect_changed_refs(note, components)
        # Also detect newly introduced missing refs from the template itself
        eval_preview = render_template(note.meta.source, components)
        for mref in eval_preview.missing_refs:
            if mref not in missing:
                missing.append(mref)

        status_changed = (eval_preview.ok and note.meta.status != "synced") or (
            not eval_preview.ok and note.meta.errors != eval_preview.errors
        )

        # Also check if any custom attribute (e.g., pkg/mpn) referenced in source changed
        needs_update = force or bool(changed) or bool(missing and note.meta.status == "synced") or status_changed

        if not needs_update:
            continue

        dpr = max(1.0, float(note.meta.dpi) / 96.0) if note.meta.dpi else 4.0
        stable_id = note.canonical_id
        try:
            rendered_card, new_meta, _ = renderer.render_smartnote(  # type: ignore[attr-defined]
                note.meta.source,
                components,
                note_id=stable_id,
                name=note.meta.name,
                theme=note.meta.theme,
                bg_mode=note.meta.bg_mode,
                dpr=dpr,
                show_status=True,
            )
        except TypeError:
            rendered_card, new_meta, _ = renderer.render_smartnote(  # type: ignore[attr-defined]
                note.meta.source,
                components,
                note_id=stable_id,
                name=note.meta.name,
                theme=note.meta.theme,
                dpr=dpr,
                show_status=True,
            )
            new_meta.bg_mode = note.meta.bg_mode

        # Keep user's exact dragged position (note.x, note.y) intact!
        doc.upsert_smartnote(
            note_id=stable_id,
            x=note.x,
            y=note.y,
            scale=rendered_card.kicad_scale,
            png_bytes=rendered_card.png_bytes,
            meta=new_meta,
        )
        dirty = True
        summary.updated_note_ids.append(stable_id)
        summary.changed_refs.update(changed)
        for mref in missing:
            if mref not in summary.missing_refs:
                summary.missing_refs.append(mref)

    if dirty:
        doc.save(path)
        summary.wrote_file = True

    summary.elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return summary


def _norm_dir(path: Path) -> str:
    return os.path.normcase(str(path.resolve()))


class _KiCadProjectEventHandler(FileSystemEventHandler):
    """Watchdog handler forwarding `.kicad_sch` and `smartnotes/*.md` saves."""

    def __init__(
        self,
        project_dir: Path,
        on_sch_event: Callable[[Path], None],
        on_md_event: Callable[[Path], None],
    ) -> None:
        super().__init__()
        self._project_dir_key = _norm_dir(project_dir)
        self._smartnotes_dir_key = _norm_dir(project_dir / SMARTNOTES_DIR_NAME)
        self._on_sch_event = on_sch_event
        self._on_md_event = on_md_event

    def _maybe_dispatch(self, raw_path: str | bytes) -> None:
        p = Path(raw_path.decode("utf-8", errors="ignore") if isinstance(raw_path, bytes) else raw_path)
        suffix = p.suffix.lower()
        if suffix not in {".kicad_sch", ".md"}:
            return
        try:
            parent_key = _norm_dir(p.parent)
        except OSError:
            return
        if suffix == ".kicad_sch" and parent_key == self._project_dir_key:
            self._on_sch_event(p)
        elif suffix == ".md" and parent_key == self._smartnotes_dir_key:
            self._on_md_event(p)

    def on_modified(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._maybe_dispatch(event.src_path)

    def on_created(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._maybe_dispatch(event.src_path)

    def on_moved(self, event: FileSystemEvent) -> None:
        if not event.is_directory and getattr(event, "dest_path", None):
            self._maybe_dispatch(event.dest_path)


class SchematicWatcher(QObject):
    """Debounced Qt-integrated file watcher for `.kicad_sch` and `smartnotes/*.md` sync."""

    _rawFileChanged = Signal(str)
    _rawMdChanged = Signal(str)
    recalculated = Signal(object)  # Emits RecalcSummary
    markdownSynced = Signal(object)  # Emits MarkdownSyncResult
    errorOccurred = Signal(str)

    def __init__(
        self,
        schematic_path: Path | str,
        renderer: object,
        *,
        debounce_ms: int = 250,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._schematic_path = Path(schematic_path).resolve()
        self._renderer = renderer
        self._debounce_ms = int(debounce_ms)

        self._observer: Observer | None = None
        self._last_written_hash: str | None = None
        self._suppress_until: float = 0.0
        self._last_md_hashes: dict[str, str] = {}
        self._pending_md_paths: set[Path] = set()
        self._running: bool = False

        self._debounce_timer = QTimer(self)
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.timeout.connect(self._on_debounced_save)
        self._rawFileChanged.connect(self._schedule_debounce)

        self._md_debounce_timer = QTimer(self)
        self._md_debounce_timer.setSingleShot(True)
        self._md_debounce_timer.timeout.connect(self._on_debounced_md_save)
        self._rawMdChanged.connect(self._schedule_md_debounce)

    @property
    def schematic_path(self) -> Path:
        return self._schematic_path

    @property
    def smartnotes_dir(self) -> Path:
        return smartnotes_dir_for(self._schematic_path)

    @property
    def is_running(self) -> bool:
        return self._running

    def set_schematic(self, schematic_path: Path | str) -> None:
        was_running = self._running
        if was_running:
            self.stop()
        self._schematic_path = Path(schematic_path).resolve()
        self._last_written_hash = None
        self._last_md_hashes.clear()
        self._pending_md_paths.clear()
        if was_running:
            self.start()

    def mark_self_write(self, cooldown_sec: float = 1.0) -> None:
        """Record the `.kicad_sch` hash we just wrote so our own save never triggers a recalc loop."""
        try:
            if self._schematic_path.is_file():
                self._last_written_hash = _sha256_file(self._schematic_path)
        except OSError:
            pass
        self._suppress_until = time.monotonic() + cooldown_sec

    def mark_md_self_write(self, md_path: Path | str) -> None:
        """Record the `.md` file hash we just exported so it never triggers reverse-sync echo."""
        p = Path(md_path).resolve()
        try:
            if p.is_file():
                self._last_md_hashes[os.path.normcase(str(p))] = _sha256_file(p)
        except OSError:
            pass

    def start(self) -> None:
        if self._running:
            return
        watch_dir = self._schematic_path.parent
        if not watch_dir.is_dir():
            raise FileNotFoundError(f"Schematic directory not found: {watch_dir}")

        handler = _KiCadProjectEventHandler(
            watch_dir,
            self._on_watchdog_thread_event,
            self._on_watchdog_md_event,
        )
        observer = Observer(timeout=0.05)
        observer.schedule(handler, str(watch_dir), recursive=True)
        observer.start()
        self._observer = observer
        self._running = True

    def stop(self) -> None:
        self._debounce_timer.stop()
        self._md_debounce_timer.stop()
        self._pending_md_paths.clear()
        if self._observer is not None:
            self._observer.stop()
            self._observer.join(timeout=2.0)
            self._observer = None
        self._running = False

    def _on_watchdog_thread_event(self, changed_path: Path) -> None:
        # Watch any `.kicad_sch` in the project folder (root schematic or hierarchical sub-sheets!)
        self._rawFileChanged.emit(str(changed_path))

    def _on_watchdog_md_event(self, changed_md: Path) -> None:
        self._rawMdChanged.emit(str(changed_md))

    def _schedule_debounce(self, _changed_path_str: str) -> None:
        self._debounce_timer.start(self._debounce_ms)

    def _schedule_md_debounce(self, changed_md_str: str) -> None:
        self._pending_md_paths.add(Path(changed_md_str).resolve())
        self._md_debounce_timer.start(self._debounce_ms)

    def _on_debounced_save(self) -> None:
        if not self._schematic_path.is_file():
            return

        # Ignore our own writes via hash + cooldown check
        try:
            current_hash = _sha256_file(self._schematic_path)
        except OSError:
            return

        if current_hash == self._last_written_hash and time.monotonic() < self._suppress_until:
            return
        if current_hash == self._last_written_hash:
            return

        self.trigger_recalc(force=False)

    def _on_debounced_md_save(self) -> None:
        pending = sorted(self._pending_md_paths)
        self._pending_md_paths.clear()
        for md_path in pending:
            if not md_path.is_file():
                continue
            key = os.path.normcase(str(md_path))
            try:
                current_hash = _sha256_file(md_path)
            except OSError:
                continue
            if self._last_md_hashes.get(key) == current_hash:
                continue
            self._last_md_hashes[key] = current_hash
            self.trigger_markdown_sync(md_path)

    def trigger_markdown_sync(
        self,
        md_path: Path | str,
        *,
        force: bool = False,
    ) -> MarkdownSyncResult | None:
        """Reverse-sync an edited `.md` file back into the schematic and suppress self-write echo."""
        try:
            result = sync_markdown_to_schematic(
                md_path,
                self._schematic_path,
                self._renderer,
                force=force,
            )
            if result.wrote_schematic:
                self.mark_self_write(cooldown_sec=1.5)
            if result.updated:
                self.markdownSynced.emit(result)
            return result
        except Exception as exc:
            self.errorOccurred.emit(f"Markdown 同步失败 ({Path(md_path).name}): {exc}")
            return None

    def trigger_recalc(self, *, force: bool = False) -> RecalcSummary | None:
        """Run a recalculation pass on the GUI thread and suppress self-write echo."""
        try:
            summary = recalculate_schematic(
                self._schematic_path,
                self._renderer,
                force=force,
            )
            if summary.wrote_file:
                self.mark_self_write(cooldown_sec=1.5)
            self.recalculated.emit(summary)
            return summary
        except Exception as exc:
            self.errorOccurred.emit(str(exc))
            return None
