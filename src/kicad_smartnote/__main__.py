"""Enable `python -m kicad_smartnote` execution across all platforms."""

from __future__ import annotations

from kicad_smartnote.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
