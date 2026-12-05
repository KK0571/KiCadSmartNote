"""Configurable hotkey storage, normalization, and Win32 virtual-key parser for KiCad SmartNote.

Default hotkeys avoid KiCad 9 canvas shortcuts, Windows menu mnemonics (Alt+E),
and GPU overlay hotkeys (Alt+R):
  - `new_note`:        Ctrl+Alt+N
  - `edit_note`:       Ctrl+Alt+E
  - `update_selected`: Ctrl+Alt+U
  - `recalc_all`:      Ctrl+Alt+R

User customizations are persisted under `"hotkeys"` in `~/.kicad_smartnote_prefs.json`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from kicad_smartnote.i18n import DEFAULT_PREFS_PATH

# Win32 RegisterHotKey modifier bitmasks
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

HOTKEY_ACTION_ORDER: tuple[str, ...] = (
    "new_note",
    "edit_note",
    "update_selected",
    "recalc_all",
)

DEFAULT_HOTKEYS: dict[str, str] = {
    "new_note": "Ctrl+Alt+N",
    "edit_note": "Ctrl+Alt+E",
    "update_selected": "Ctrl+Alt+U",
    "recalc_all": "Ctrl+Alt+R",
}

_MOD_ALIASES: dict[str, tuple[str, int]] = {
    "ctrl": ("Ctrl", MOD_CONTROL),
    "control": ("Ctrl", MOD_CONTROL),
    "alt": ("Alt", MOD_ALT),
    "shift": ("Shift", MOD_SHIFT),
    "win": ("Win", MOD_WIN),
    "meta": ("Win", MOD_WIN),
    "super": ("Win", MOD_WIN),
}

_SPECIAL_VKS: dict[str, tuple[str, int]] = {
    "space": ("Space", 0x20),
    "ins": ("Insert", 0x2D),
    "insert": ("Insert", 0x2D),
    "del": ("Delete", 0x2E),
    "delete": ("Delete", 0x2E),
    "home": ("Home", 0x24),
    "end": ("End", 0x23),
    "pgup": ("PgUp", 0x21),
    "pageup": ("PgUp", 0x21),
    "pgdown": ("PgDown", 0x22),
    "pagedown": ("PgDown", 0x22),
    "up": ("Up", 0x26),
    "down": ("Down", 0x28),
    "left": ("Left", 0x25),
    "right": ("Right", 0x27),
    "tab": ("Tab", 0x09),
    "return": ("Enter", 0x0D),
    "enter": ("Enter", 0x0D),
    "backspace": ("Backspace", 0x08),
    ";": (";", 0xBA),
    "=": ("=", 0xBB),
    ",": (",", 0xBC),
    "-": ("-", 0xBD),
    ".": (".", 0xBE),
    "/": ("/", 0xBF),
    "`": ("`", 0xC0),
    "[": ("[", 0xDB),
    "\\": ("\\", 0xDC),
    "]": ("]", 0xDD),
    "'": ("'", 0xDE),
}

for _fn in range(1, 13):
    _SPECIAL_VKS[f"f{_fn}"] = (f"F{_fn}", 0x6F + _fn)

_current_hotkeys: dict[str, str] = dict(DEFAULT_HOTKEYS)
_hotkeys_loaded: bool = False


def parse_hotkey_string(combo: str | None) -> tuple[int, int] | None:
    """Parse a shortcut string like `'Ctrl+Alt+N'` into `(win32_modifiers, vk_code)`.

    Returns `None` if `combo` is empty/disabled or invalid.
    """
    if not combo or not str(combo).strip():
        return None

    parts = [p.strip() for p in str(combo).split("+") if p.strip()]
    if not parts:
        return None

    mods = 0
    key_token: str | None = None
    for part in parts:
        lower = part.lower()
        if lower in _MOD_ALIASES:
            mods |= _MOD_ALIASES[lower][1]
        elif key_token is None:
            key_token = part
        else:
            # More than one non-modifier key is invalid for RegisterHotKey
            return None

    if key_token is None:
        return None

    vk: int | None = None
    if len(key_token) == 1 and key_token.isalnum():
        vk = ord(key_token.upper())
    elif key_token.lower() in _SPECIAL_VKS:
        vk = _SPECIAL_VKS[key_token.lower()][1]

    if vk is None:
        return None

    # Require at least one modifier unless it's a function key (F1-F12)
    is_fn_key = 0x70 <= vk <= 0x7B
    if mods == 0 and not is_fn_key:
        return None

    return (mods | MOD_NOREPEAT), vk


def normalize_hotkey_string(combo: str | None) -> str:
    """Normalize a hotkey string into canonical `'Ctrl+Alt+Shift+Win+Key'` form, or `''` if empty/invalid."""
    parsed = parse_hotkey_string(combo)
    if parsed is None:
        return ""
    mods, vk = parsed
    tokens: list[str] = []
    if mods & MOD_CONTROL:
        tokens.append("Ctrl")
    if mods & MOD_ALT:
        tokens.append("Alt")
    if mods & MOD_SHIFT:
        tokens.append("Shift")
    if mods & MOD_WIN:
        tokens.append("Win")

    key_label = ""
    if 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A:
        key_label = chr(vk)
    else:
        for label, code in _SPECIAL_VKS.values():
            if code == vk:
                key_label = label
                break
    if not key_label:
        return ""
    tokens.append(key_label)
    return "+".join(tokens)


def load_hotkeys(prefs_path: Path | None = None) -> dict[str, str]:
    """Load persisted hotkey bindings from JSON, falling back to `DEFAULT_HOTKEYS` per action."""
    path = prefs_path or DEFAULT_PREFS_PATH
    result = dict(DEFAULT_HOTKEYS)
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            raw_map = data.get("hotkeys") if isinstance(data, dict) else None
            if isinstance(raw_map, dict):
                for action in HOTKEY_ACTION_ORDER:
                    if action in raw_map:
                        val = str(raw_map[action] or "").strip()
                        result[action] = normalize_hotkey_string(val) if val else ""
    except Exception:
        pass
    return result


def save_hotkeys(
    bindings: Mapping[str, str],
    prefs_path: Path | None = None,
) -> dict[str, str]:
    """Normalize and persist hotkey bindings into `~/.kicad_smartnote_prefs.json`."""
    path = prefs_path or DEFAULT_PREFS_PATH
    normalized: dict[str, str] = {}
    for action in HOTKEY_ACTION_ORDER:
        raw = str(bindings.get(action, DEFAULT_HOTKEYS[action]) or "").strip()
        normalized[action] = normalize_hotkey_string(raw) if raw else ""

    data: dict[str, Any] = {}
    try:
        if path.is_file():
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
    except Exception:
        data = {}

    data["hotkeys"] = normalized
    try:
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return normalized


def init_hotkeys(prefs_path: Path | None = None) -> dict[str, str]:
    """Load persisted hotkeys once into module state and return a copy."""
    global _current_hotkeys, _hotkeys_loaded
    _current_hotkeys = load_hotkeys(prefs_path)
    _hotkeys_loaded = True
    return dict(_current_hotkeys)


def get_hotkeys() -> dict[str, str]:
    """Return a copy of the active hotkey bindings."""
    global _current_hotkeys, _hotkeys_loaded
    if not _hotkeys_loaded:
        _current_hotkeys = load_hotkeys()
        _hotkeys_loaded = True
    return dict(_current_hotkeys)


def get_hotkey(action: str) -> str:
    """Return the active hotkey string for `action` (or `''` if disabled)."""
    return get_hotkeys().get(action, "")


def format_hotkey_suffix(action: str) -> str:
    """Format `' (Ctrl+Alt+N)'` for menu labels/tooltips, or `''` if disabled."""
    hk = get_hotkey(action)
    return f" ({hk})" if hk else ""


def set_hotkeys(
    bindings: Mapping[str, str],
    *,
    persist: bool = False,
    prefs_path: Path | None = None,
) -> dict[str, str]:
    """Update active hotkey bindings (optionally persisting to disk)."""
    global _current_hotkeys, _hotkeys_loaded
    if persist:
        _current_hotkeys = save_hotkeys(bindings, prefs_path=prefs_path)
    else:
        normalized: dict[str, str] = {}
        for action in HOTKEY_ACTION_ORDER:
            raw = str(bindings.get(action, DEFAULT_HOTKEYS[action]) or "").strip()
            normalized[action] = normalize_hotkey_string(raw) if raw else ""
        _current_hotkeys = normalized
    _hotkeys_loaded = True
    return dict(_current_hotkeys)
