"""Windows KiCad Schematic Editor window detection & coordinate mapping helpers.

Responsibilities:
- Detect active KiCad 9/10 Schematic Editor (`eeschema`) windows via Win32 APIs (`pywin32`).
- Map screen pixel coordinates <-> schematic millimeter coordinates using a
  calibratable viewport transform (`ViewportTransform`).
- Hit-test schematic points against embedded `SmartNoteImage` bounding boxes so
  double-clicking a card or pressing `Alt+E` opens the exact targeted card.
"""

from __future__ import annotations

import json
import os
import re
import struct
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from kicad_smartnote.kicad_bridge.sexpr_parser import SmartNoteImage, iter_png_chunks
from kicad_smartnote.ui.card_renderer import compute_physical_size_mm

try:
    import win32gui
    import win32process

    HAS_WIN32 = True
except ImportError:  # pragma: no cover - non-Windows fallback
    HAS_WIN32 = False


# KiCad 9/10 schematic editor window title markers (English & Simplified Chinese UI)
_KICAD_SCH_TITLE_KEYWORDS = (
    "schematic editor",
    "eeschema",
    "原理图编辑器",
    ".kicad_sch",
)


@dataclass(frozen=True)
class WindowRect:
    """Screen-space rectangle in physical pixels."""

    hwnd: int
    title: str
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)

    def contains(self, screen_x: int, screen_y: int) -> bool:
        return self.left <= screen_x <= self.right and self.top <= screen_y <= self.bottom

    def canvas_rect(
        self,
        *,
        top_chrome_px: int = 110,
        bottom_chrome_px: int = 36,
        left_chrome_px: int = 44,
        right_chrome_px: int = 44,
    ) -> tuple[int, int, int, int]:
        """Return approximate drawable canvas area inside the KiCad eeschema window."""
        return (
            self.left + left_chrome_px,
            self.top + top_chrome_px,
            max(self.left + left_chrome_px, self.right - right_chrome_px),
            max(self.top + top_chrome_px, self.bottom - bottom_chrome_px),
        )


@dataclass(frozen=True)
class ViewportTransform:
    """Linear transform mapping KiCad canvas screen pixels <-> schematic millimeters.

    Default parameters correspond to an A4 KiCad sheet (297 x 210 mm) fit inside
    the active eeschema canvas, and can be recalibrated dynamically whenever the
    user zooms or pans.
    """

    canvas_left_px: float
    canvas_top_px: float
    px_per_mm: float = 4.0
    origin_x_mm: float = 0.0
    origin_y_mm: float = 0.0

    def screen_to_mm(self, screen_x: float, screen_y: float) -> tuple[float, float]:
        x_mm = self.origin_x_mm + (screen_x - self.canvas_left_px) / self.px_per_mm
        y_mm = self.origin_y_mm + (screen_y - self.canvas_top_px) / self.px_per_mm
        return round(x_mm, 2), round(y_mm, 2)

    def mm_to_screen(self, x_mm: float, y_mm: float) -> tuple[int, int]:
        sx = self.canvas_left_px + (x_mm - self.origin_x_mm) * self.px_per_mm
        sy = self.canvas_top_px + (y_mm - self.origin_y_mm) * self.px_per_mm
        return int(round(sx)), int(round(sy))

    @classmethod
    def fit_sheet(
        cls,
        window: WindowRect,
        sheet_width_mm: float = 297.0,
        sheet_height_mm: float = 210.0,
    ) -> ViewportTransform:
        """Create an approximate transform assuming an A4 sheet centered in the canvas."""
        cl, ct, cr, cb = window.canvas_rect()
        cw = max(1, cr - cl)
        ch = max(1, cb - ct)
        px_per_mm = min(cw / sheet_width_mm, ch / sheet_height_mm)
        offset_x = (cw - sheet_width_mm * px_per_mm) / 2.0
        offset_y = (ch - sheet_height_mm * px_per_mm) / 2.0
        return cls(
            canvas_left_px=cl + offset_x,
            canvas_top_px=ct + offset_y,
            px_per_mm=max(0.5, px_per_mm),
            origin_x_mm=0.0,
            origin_y_mm=0.0,
        )


def png_dimensions(png_bytes: bytes) -> tuple[int, int]:
    """Read `(width_px, height_px)` directly from a PNG's IHDR chunk."""
    chunks = iter_png_chunks(png_bytes, verify_crc=False)
    for chunk_type, data in chunks:
        if chunk_type == b"IHDR" and len(data) >= 8:
            w, h = struct.unpack(">II", data[:8])
            return int(w), int(h)
    return 0, 0


def note_bounding_box_mm(note: SmartNoteImage) -> tuple[float, float, float, float]:
    """Return `(left_mm, top_mm, right_mm, bottom_mm)` of a KiCad `(image ...)` node.

    In KiCad schematics, `(image (at X Y) ...)` places the image CENTER at `(X, Y)`.
    """
    w_px, h_px = png_dimensions(note.png_bytes)
    w_mm, h_mm = compute_physical_size_mm(w_px, h_px, note.scale)
    half_w = w_mm / 2.0
    half_h = h_mm / 2.0
    return (note.x - half_w, note.y - half_h, note.x + half_w, note.y + half_h)


def find_note_at_mm(
    notes: Iterable[SmartNoteImage],
    x_mm: float,
    y_mm: float,
    margin_mm: float = 2.0,
) -> SmartNoteImage | None:
    """Return the SmartNote whose schematic bounding box contains `(x_mm, y_mm)`."""
    for note in notes:
        left, top, right, bottom = note_bounding_box_mm(note)
        if (left - margin_mm) <= x_mm <= (right + margin_mm) and (top - margin_mm) <= y_mm <= (
            bottom + margin_mm
        ):
            return note
    return None


def find_nearest_note_mm(
    notes: Iterable[SmartNoteImage],
    x_mm: float,
    y_mm: float,
) -> SmartNoteImage | None:
    """Return the SmartNote closest to `(x_mm, y_mm)`, or None if `notes` is empty."""
    best: SmartNoteImage | None = None
    best_dist_sq = float("inf")
    for note in notes:
        d2 = (note.x - x_mm) ** 2 + (note.y - y_mm) ** 2
        if d2 < best_dist_sq:
            best_dist_sq = d2
            best = note
    return best


def is_kicad_schematic_title(title: str) -> bool:
    """Check whether a window title belongs to KiCad's Schematic Editor (`eeschema`)."""
    lower = title.lower()
    return any(kw in lower for kw in _KICAD_SCH_TITLE_KEYWORDS)


def get_foreground_kicad_window() -> WindowRect | None:
    """Return the `WindowRect` of the foreground window if it is KiCad Schematic Editor."""
    if not HAS_WIN32:
        return None
    hwnd = win32gui.GetForegroundWindow()
    if not hwnd:
        return None
    title = win32gui.GetWindowText(hwnd) or ""
    if not is_kicad_schematic_title(title):
        return None
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    return WindowRect(hwnd=hwnd, title=title, left=left, top=top, right=right, bottom=bottom)


def find_kicad_schematic_windows() -> list[WindowRect]:
    """Enumerate all visible KiCad Schematic Editor top-level windows."""
    if not HAS_WIN32:
        return []
    found: list[WindowRect] = []

    def _enum_cb(hwnd: int, _extra: object) -> bool:
        if not win32gui.IsWindowVisible(hwnd):
            return True
        title = win32gui.GetWindowText(hwnd) or ""
        if is_kicad_schematic_title(title):
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            found.append(
                WindowRect(hwnd=hwnd, title=title, left=left, top=top, right=right, bottom=bottom)
            )
        return True

    win32gui.EnumWindows(_enum_cb, None)
    return found


def bring_kicad_schematic_to_front() -> WindowRect | None:
    """Restore & focus an open KiCad Schematic Editor window, returning its rect if found."""
    if not HAS_WIN32:
        return None
    windows = find_kicad_schematic_windows()
    if not windows:
        return None
    target = windows[0]
    try:
        SW_RESTORE = 9
        if win32gui.IsIconic(target.hwnd):
            win32gui.ShowWindow(target.hwnd, SW_RESTORE)
        win32gui.SetForegroundWindow(target.hwnd)
    except Exception:
        pass
    return target


def is_point_in_kicad_canvas(screen_x: int, screen_y: int) -> WindowRect | None:
    """Return the foreground KiCad Schematic Editor window if `(screen_x, screen_y)` lies in its canvas."""
    win = get_foreground_kicad_window()
    if win is None:
        return None
    cl, ct, cr, cb = win.canvas_rect()
    if cl <= screen_x <= cr and ct <= screen_y <= cb:
        return win
    return None


def _extract_direct_schematic_path(title: str) -> str | None:
    """Extract an embedded absolute `.kicad_sch` path (Windows or POSIX) from a window title."""
    if not title:
        return None
    direct = re.search(r"((?:[A-Za-z]:[\\/]|/)[^*?\"<>|]+?\.kicad_sch)", title)
    return direct.group(1) if direct else None


def resolve_schematic_from_kicad_title(
    title: str,
    *,
    kicad_config_dirs: Iterable[Path] | None = None,
) -> Path | None:
    """Resolve the active `.kicad_sch` path from KiCad 9/10's window title & recent file history."""
    if not title:
        return None

    # 1. Direct full path inside title (some KiCad builds display full Windows or POSIX path)
    direct_path = _extract_direct_schematic_path(title)
    if direct_path:
        p = Path(direct_path)
        if p.is_file():
            return p.resolve()

    # Extract sheet stem AND optional `[project_name]` before " — " or " - "
    # Handles KiCad 9 titles like:
    #   "*rectifier [rectifier] — 原理图编辑器"
    #   "rectifier_phase2_preview [rectifier] — 原理图编辑器"
    #   "rectifier — Schematic Editor"
    left_part = re.split(r"\s+[—\-]\s+", title.strip(), maxsplit=1)[0].strip()
    left_part = left_part.lstrip("*").strip()

    proj_match = re.search(r"\[([^\]]+)\]\s*$", left_part)
    project_stem = proj_match.group(1).strip() if proj_match else ""
    sheet_stem = re.sub(r"\s*\[[^\]]*\]\s*$", "", left_part).strip()
    if sheet_stem.lower().endswith(".kicad_sch"):
        sheet_stem = sheet_stem[: -len(".kicad_sch")]
    if not sheet_stem and not project_stem:
        return None

    # 2. Look up recent KiCad 9/10 schematic & project paths across eeschema.json, kicad.json, kicad_common.json
    if kicad_config_dirs is None:
        dirs: list[Path] = []
        if sys.platform == "win32":
            appdata = os.environ.get("APPDATA", "")
            if appdata:
                for ver in ("9.0", "10.0", "8.0"):
                    dirs.append(Path(appdata) / "kicad" / ver)
        elif sys.platform == "darwin":
            base = Path.home() / "Library" / "Preferences" / "kicad"
            for ver in ("9.0", "10.0", "8.0"):
                dirs.append(base / ver)
        else:
            xdg = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))
            for ver in ("9.0", "10.0", "8.0"):
                dirs.append(xdg / "kicad" / ver)
    else:
        dirs = list(kicad_config_dirs)

    candidate_paths: list[Path] = []
    for cfg_dir in dirs:
        for cfg_name in ("eeschema.json", "kicad.json", "kicad_common.json"):
            cfg_json = cfg_dir / cfg_name
            if not cfg_json.is_file():
                continue
            try:
                data = json.loads(cfg_json.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(data, dict):
                continue
            for section_key in ("system", "session", "history"):
                section = data.get(section_key)
                if not isinstance(section, dict):
                    continue
                for key, val in section.items():
                    if isinstance(val, list):
                        for entry in val:
                            if isinstance(entry, str) and entry.strip():
                                candidate_paths.append(Path(entry))
                            elif isinstance(entry, dict) and isinstance(entry.get("path"), str):
                                candidate_paths.append(Path(entry["path"]))
                    elif key in ("working_dir", "mru_path") and isinstance(val, str) and val.strip():
                        candidate_paths.append(Path(val))

    sheet_lower = sheet_stem.lower()
    project_lower = project_stem.lower()

    # Pass 1: Exact sheet match inside matching project directory (handles hierarchical sub-sheets!)
    seen_dirs: list[Path] = []
    for cand in candidate_paths:
        if cand.is_dir():
            if cand not in seen_dirs:
                seen_dirs.append(cand)
            continue
        parent = cand.parent
        if parent not in seen_dirs and parent.is_dir():
            seen_dirs.append(parent)
        if cand.suffix.lower() == ".kicad_sch" and cand.stem.lower() == sheet_lower and cand.is_file():
            return cand.resolve()
        if cand.suffix.lower() == ".kicad_pro":
            if project_lower and cand.stem.lower() == project_lower:
                sub = cand.parent / f"{sheet_stem}.kicad_sch"
                if sub.is_file():
                    return sub.resolve()
                root_sch = cand.with_suffix(".kicad_sch")
                if root_sch.is_file():
                    return root_sch.resolve()

    # Pass 2: Search sibling `.kicad_sch` files in any recent project directory
    for proj_dir in seen_dirs:
        direct_sub = proj_dir / f"{sheet_stem}.kicad_sch"
        if direct_sub.is_file():
            return direct_sub.resolve()
        if project_stem:
            proj_sch = proj_dir / f"{project_stem}.kicad_sch"
            if proj_sch.is_file():
                return proj_sch.resolve()

    return None
