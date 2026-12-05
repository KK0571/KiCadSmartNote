"""KiCad 9/10 Clipboard S-Expression Bridge for live Add / Select-Edit / Select-Update.

How it achieves native-like schematic integration without schematic IPC APIs:
- **Inspect selected card (`Alt+E` / `Alt+U`)**: saves the user's clipboard, sends
  `Ctrl+C` to the foreground KiCad Schematic Editor, parses the copied KiCad
  `(image ...)` S-expression from `CF_UNICODETEXT`, extracts `SmartNoteMeta` from
  its embedded PNG `tEXt` chunk, and restores the user's clipboard.
- **Live add / replace (`Alt+N` / `Alt+E` / `Alt+U`)**: formats a standard KiCad
  `(image ...)` S-expression onto the clipboard and sends (`Delete` +) `Ctrl+V`
  to KiCad so the 4x PNG card appears immediately on the live canvas and enters
  KiCad's native `Ctrl+Z` undo stack without requiring manual "File -> Revert".
"""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes as wintypes
import sys
import time
from typing import Any

import sexpdata
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

try:
    import win32clipboard
    import win32con
    import win32gui

    HAS_WIN32_CLIPBOARD = True
except ImportError:  # pragma: no cover
    HAS_WIN32_CLIPBOARD = False

from kicad_smartnote.kicad_bridge.sexpr_parser import (
    SmartNoteImage,
    extract_smartnote_meta,
    format_image_sexpr,
)

# Win32 SendInput constants
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002

VK_CONTROL = 0x11
VK_MENU = 0x12       # Alt
VK_LMENU = 0xA4
VK_RMENU = 0xA5
VK_SHIFT = 0x10
VK_DELETE = 0x2E
VK_C = 0x43
VK_S = 0x53
VK_V = 0x56

_CLIPBOARD_SENTINEL = "__KICAD_SMARTNOTE_CLIPBOARD_PROBE__"


def _sym_name(atom: Any) -> str:
    if isinstance(atom, sexpdata.Symbol):
        return atom.value()
    return str(atom)


def _find_child(node: list[Any], tag: str) -> list[Any] | None:
    for item in node[1:]:
        if isinstance(item, list) and item and _sym_name(item[0]) == tag:
            return item
    return None


def _extract_image_nodes(root: Any) -> list[list[Any]]:
    """Find `(image ...)` nodes from either a standalone `(image ...)` or `(kicad_sch ...)` clipboard payload."""
    if not isinstance(root, list) or not root:
        return []
    head = _sym_name(root[0])
    if head == "image":
        return [root]
    # KiCad 9 may wrap copied schematic items in a container expression or return multiple items
    images: list[list[Any]] = []
    for item in root[1:]:
        if isinstance(item, list) and item and _sym_name(item[0]) == "image":
            images.append(item)
    return images


def parse_smartnote_from_sexpr(clipboard_text: str) -> SmartNoteImage | None:
    """Parse a KiCad clipboard S-expression and return the embedded `SmartNoteImage`, if any."""
    text = clipboard_text.strip()
    if not text or "(image" not in text:
        return None

    # KiCad may place one or multiple top-level S-expressions on the clipboard;
    # wrapping in a synthetic list handles both single and multi-item copies safely.
    try:
        parsed = sexpdata.loads(f"(__clip__ {text})")
    except Exception:
        return None

    image_nodes: list[list[Any]] = []
    if isinstance(parsed, list):
        for item in parsed[1:]:
            image_nodes.extend(_extract_image_nodes(item))

    for node in image_nodes:
        data_node = _find_child(node, "data")
        if not data_node:
            continue
        b64_str = "".join(_sym_name(chunk) for chunk in data_node[1:])
        try:
            png_bytes = base64.b64decode(b64_str)
        except Exception:
            continue

        meta = extract_smartnote_meta(png_bytes)
        if meta is None:
            continue

        at_node = _find_child(node, "at")
        x = float(at_node[1]) if at_node and len(at_node) >= 3 else 0.0
        y = float(at_node[2]) if at_node and len(at_node) >= 3 else 0.0

        scale_node = _find_child(node, "scale")
        scale = float(scale_node[1]) if scale_node and len(scale_node) >= 2 else 1.0

        uuid_node = _find_child(node, "uuid")
        img_uuid = _sym_name(uuid_node[1]) if uuid_node and len(uuid_node) >= 2 else meta.note_id
        if not meta.note_id and img_uuid:
            meta.note_id = img_uuid

        return SmartNoteImage(
            uuid=img_uuid,
            x=x,
            y=y,
            scale=scale,
            png_bytes=png_bytes,
            meta=meta,
        )

    return None


def format_smartnote_for_clipboard(
    *,
    note_uuid: str,
    x: float,
    y: float,
    scale: float,
    png_bytes: bytes,
    wrap_kicad_sch: bool = False,
) -> str:
    """Format a KiCad 9/10-compatible bare `(image ...)` S-expression for `Ctrl+V` paste.

    KiCad 9 Eeschema's `Paste` (`SCH_IO_KICAD_SEXPR::LoadContent`) parses bare
    schematic item S-expressions such as `(image ...)`, `(symbol ...)`, `(wire ...)`.
    Wrapping in `(kicad_sch ...)` causes Eeschema to fall back to pasting raw text
    as a `SCH_TEXT` item.
    """
    image_block = format_image_sexpr(
        note_uuid=note_uuid,
        x=x,
        y=y,
        scale=scale,
        png_bytes=png_bytes,
        indent="\t" if wrap_kicad_sch else "",
        newline="\n",
    )
    if not wrap_kicad_sch:
        return image_block
    return (
        "(kicad_sch\n"
        "\t(version 20250114)\n"
        '\t(generator "eeschema")\n'
        '\t(generator_version "9.0")\n'
        "\t(lib_symbols)\n"
        f"{image_block}\n"
        ")"
    )


# ---------------------------------------------------------------------------
# Win32 Keyboard Input Helpers (SendInput)
# ---------------------------------------------------------------------------

if sys.platform == "win32":

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        ]

    class _INPUT_UNION(ctypes.Union):
        # Including _MOUSEINPUT is mandatory on 64-bit Windows so sizeof(_INPUT) == 40
        _fields_ = [
            ("mi", _MOUSEINPUT),
            ("ki", _KEYBDINPUT),
            ("hi", _HARDWAREINPUT),
        ]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("union", _INPUT_UNION)]


def _send_vk_event(vk: int, flags: int = 0) -> int:
    """Send a single Win32 keyboard INPUT event with hardware scan code."""
    if sys.platform != "win32":
        return 0
    user32 = ctypes.windll.user32
    scan = int(user32.MapVirtualKeyW(vk, 0))
    inp = _INPUT()
    inp.type = INPUT_KEYBOARD
    inp.union.ki = _KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)
    return int(user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT)))


def _send_vk_sequence(events: list[tuple[int, int]], step_delay: float = 0.012) -> int:
    """Send a sequence of `(vk, flags)` keyboard events with small inter-event delays."""
    if sys.platform != "win32" or not events:
        return 0
    total_sent = 0
    for idx, (vk, flags) in enumerate(events):
        total_sent += _send_vk_event(vk, flags)
        if step_delay > 0 and idx + 1 < len(events):
            time.sleep(step_delay)
    return total_sent


def _release_alt_modifiers() -> None:
    """Release logically-held Alt keys so global `Alt+*` hotkeys don't corrupt `Ctrl+C`/`Ctrl+V`."""
    _send_vk_sequence(
        [
            (VK_LMENU, KEYEVENTF_KEYUP),
            (VK_RMENU, KEYEVENTF_KEYUP),
            (VK_MENU, KEYEVENTF_KEYUP),
        ],
        step_delay=0.005,
    )


def _send_ctrl_key(vk: int) -> int:
    _release_alt_modifiers()
    return _send_vk_sequence(
        [
            (VK_CONTROL, 0),
            (vk, 0),
            (vk, KEYEVENTF_KEYUP),
            (VK_CONTROL, KEYEVENTF_KEYUP),
        ],
        step_delay=0.015,
    )


def _send_key(vk: int) -> int:
    _release_alt_modifiers()
    return _send_vk_sequence([(vk, 0), (vk, KEYEVENTF_KEYUP)], step_delay=0.015)


def _set_clipboard_text_sync(text: str) -> bool:
    """Write Unicode text directly into Windows kernel global clipboard memory (no OLE delay)."""
    if sys.platform == "win32" and HAS_WIN32_CLIPBOARD:
        for _ in range(5):
            try:
                win32clipboard.OpenClipboard()
                try:
                    win32clipboard.EmptyClipboard()
                    win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
                finally:
                    win32clipboard.CloseClipboard()
                return True
            except Exception:
                time.sleep(0.015)
    app = QApplication.instance()
    if app is not None:
        app.clipboard().setText(text)
        app.processEvents()
        return True
    return False


def _get_clipboard_text_sync() -> str:
    """Read Unicode text directly from Windows clipboard with Qt fallback."""
    if sys.platform == "win32" and HAS_WIN32_CLIPBOARD:
        for _ in range(5):
            try:
                win32clipboard.OpenClipboard()
                try:
                    if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                        data = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
                        return str(data) if data is not None else ""
                    return ""
                finally:
                    win32clipboard.CloseClipboard()
            except Exception:
                time.sleep(0.015)
    app = QApplication.instance()
    return app.clipboard().text() if app is not None else ""


def _find_canvas_child_hwnd(parent_hwnd: int) -> int:
    """Find KiCad's largest visible child widget (the OpenGL/GAL schematic canvas)."""
    if sys.platform != "win32" or not HAS_WIN32_CLIPBOARD or not parent_hwnd:
        return parent_hwnd
    best_hwnd = parent_hwnd
    best_area = 0

    def _enum(child_hwnd: int, _extra: object) -> bool:
        nonlocal best_hwnd, best_area
        try:
            if not win32gui.IsWindowVisible(child_hwnd):
                return True
            l, t, r, b = win32gui.GetWindowRect(child_hwnd)
            area = max(0, r - l) * max(0, b - t)
            if area > best_area:
                best_area = area
                best_hwnd = child_hwnd
        except Exception:
            pass
        return True

    try:
        win32gui.EnumChildWindows(parent_hwnd, _enum, None)
    except Exception:
        pass
    return best_hwnd


def _focus_hwnd(hwnd: int) -> None:
    """Reliably bring KiCad's window AND its inner drawing canvas to focus on Windows 11."""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        fg_hwnd = user32.GetForegroundWindow()
        cur_tid = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        target_tid = user32.GetWindowThreadProcessId(hwnd, None)

        attached_fg = False
        attached_target = False
        if fg_tid and fg_tid != cur_tid:
            attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        if target_tid and target_tid != cur_tid and target_tid != fg_tid:
            attached_target = bool(user32.AttachThreadInput(cur_tid, target_tid, True))
        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            canvas_hwnd = _find_canvas_child_hwnd(hwnd)
            user32.SetFocus(canvas_hwnd or hwnd)
        finally:
            if attached_target:
                user32.AttachThreadInput(cur_tid, target_tid, False)
            if attached_fg:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
    except Exception:
        pass


class WindowsClipboardBridge:
    """High-level bridge between KiCad 9/10 live selection and SmartNote actions."""

    def __init__(self) -> None:
        self.last_copied_wrapped: bool | None = None

    def inspect_selected_smartnote(
        self,
        kicad_hwnd: int,
        *,
        timeout_sec: float = 0.35,
    ) -> SmartNoteImage | None:
        """Send `Ctrl+C` to KiCad, parse any selected SmartNote `(image ...)`, and restore clipboard."""
        previous_text = _get_clipboard_text_sync()

        try:
            _set_clipboard_text_sync(_CLIPBOARD_SENTINEL)

            _focus_hwnd(kicad_hwnd)
            time.sleep(0.05)
            _send_ctrl_key(VK_C)

            copied = _CLIPBOARD_SENTINEL
            deadline = time.monotonic() + timeout_sec
            while time.monotonic() < deadline:
                current = _get_clipboard_text_sync()
                if current and current != _CLIPBOARD_SENTINEL:
                    copied = current
                    break
                time.sleep(0.015)

            if copied == _CLIPBOARD_SENTINEL:
                return None

            # Auto-detect whether this exact KiCad build wraps copied items in (kicad_sch ...)
            stripped = copied.lstrip()
            self.last_copied_wrapped = stripped.startswith("(kicad_sch")
            return parse_smartnote_from_sexpr(copied)
        finally:
            _set_clipboard_text_sync(previous_text)

    def trigger_kicad_save(
        self,
        kicad_hwnd: int,
        wait_sec: float = 0.25,
        schematic_path: object = None,
    ) -> None:
        """Send `Ctrl+S` to KiCad and wait until the save flushes to disk (up to `max(wait_sec, 0.8)`s)."""
        from pathlib import Path

        path_obj = Path(schematic_path) if schematic_path is not None else None
        before_mtime = path_obj.stat().st_mtime_ns if (path_obj and path_obj.is_file()) else None

        # Skip Ctrl+S if KiCad's title has no unsaved `*` indicator
        # (`*` is illegal in Windows paths, so its presence unambiguously marks dirty state)
        has_unsaved = True
        if sys.platform == "win32" and HAS_WIN32_CLIPBOARD and kicad_hwnd:
            try:
                title = win32gui.GetWindowText(kicad_hwnd) or ""
                has_unsaved = "*" in title
            except Exception:
                pass
        if not has_unsaved:
            return

        _focus_hwnd(kicad_hwnd)
        time.sleep(0.04)
        _send_ctrl_key(VK_S)

        # Wait until either the `*` unsaved marker disappears or file mtime advances
        deadline = time.monotonic() + max(wait_sec, 0.8)
        while time.monotonic() < deadline:
            time.sleep(0.025)
            if path_obj is not None and path_obj.is_file() and before_mtime is not None:
                if path_obj.stat().st_mtime_ns != before_mtime:
                    time.sleep(0.04)
                    return
            if sys.platform == "win32" and HAS_WIN32_CLIPBOARD and kicad_hwnd:
                try:
                    title = win32gui.GetWindowText(kicad_hwnd) or ""
                    if title and "*" not in title:
                        time.sleep(0.04)
                        return
                except Exception:
                    pass

    def paste_smartnote_into_kicad(
        self,
        kicad_hwnd: int,
        *,
        note_uuid: str,
        x: float,
        y: float,
        scale: float,
        png_bytes: bytes,
        replace_selected: bool = False,
        defer_ms: int = 120,
        restore_clipboard: bool = True,
        restore_delay_ms: int = 350,
    ) -> bool:
        """Synchronously put SmartNote `(image ...)` onto Win32 clipboard and paste live into KiCad.

        When `restore_clipboard=True`, restores the user's previous clipboard text shortly after
        KiCad processes `Ctrl+V` (only if the clipboard still holds our SmartNote payload, so any
        subsequent user `Ctrl+C` is never clobbered).
        """
        previous_text = _get_clipboard_text_sync() if restore_clipboard else ""
        wrap = False if self.last_copied_wrapped is None else self.last_copied_wrapped
        sexpr = format_smartnote_for_clipboard(
            note_uuid=note_uuid,
            x=x,
            y=y,
            scale=scale,
            png_bytes=png_bytes,
            wrap_kicad_sch=wrap,
        )
        if not _set_clipboard_text_sync(sexpr):
            return False

        def _restore_previous_clipboard() -> None:
            if not restore_clipboard or previous_text == sexpr:
                return
            if _get_clipboard_text_sync() == sexpr:
                _set_clipboard_text_sync(previous_text)

        def _dispatch_paste() -> int:
            _focus_hwnd(kicad_hwnd)
            time.sleep(0.05)
            if replace_selected:
                _send_key(VK_DELETE)
                time.sleep(0.06)
            sent = _send_ctrl_key(VK_V)
            if restore_clipboard and previous_text != sexpr:
                if QApplication.instance() is not None and restore_delay_ms > 0:
                    QTimer.singleShot(restore_delay_ms, _restore_previous_clipboard)
                else:
                    if restore_delay_ms > 0:
                        time.sleep(restore_delay_ms / 1000.0)
                    _restore_previous_clipboard()
            return sent

        # Defer SendInput slightly so Qt finishes hiding any popup/editor window first
        if defer_ms > 0 and QApplication.instance() is not None:
            QTimer.singleShot(defer_ms, _dispatch_paste)
            return True
        return _dispatch_paste() > 0
