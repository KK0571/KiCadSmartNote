"""Build a KiCad 9 PCM-compliant local `.zip` package for "Install from File...".

Archive layout (strict KiCad 9 PCM v1 specification):
    kicad-smartnote-<version>-pcm.zip
    ├── metadata.json
    ├── resources/
    │   └── icon.png                 (128x128 RGBA PNG for PCM UI)
    └── plugins/
        ├── __init__.py
        ├── smartnote_action.py
        ├── smartnote_runtime.json   (bound to this local Python venv & kicad_smartnote)
        └── icon.png                 (32x32 RGBA PNG for toolbar button)

Usage:
    uv run python kicad_plugin/build_pcm_zip.py
"""

from __future__ import annotations

import argparse
import json
import sys
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from install_plugin import resolve_venv_executables  # noqa: E402
from kicad_smartnote.kicad_bridge.plugin_installer import render_plugin_icon_png  # noqa: E402

METADATA_PATH = REPO_ROOT / "kicad_plugin" / "metadata.json"
PLUGIN_SRC_DIR = REPO_ROOT / "kicad_plugin" / "plugins"


def _render_icon_png(size: int) -> bytes:
    """Render a crisp 4x-supersampled `size x size` RGBA PNG icon for KiCad PCM and toolbar."""
    return render_plugin_icon_png(size)


def build_pcm_zip(
    *,
    output_zip: Path | None = None,
    repo_root: Path = REPO_ROOT,
) -> Path:
    """Package KiCad SmartNote into a KiCad 9 PCM local-install `.zip` archive."""
    meta = json.loads(METADATA_PATH.read_text(encoding="utf-8"))
    version = meta["versions"][0]["version"]

    out_path = output_zip or (repo_root / "dist" / f"kicad-smartnote-{version}-pcm.zip")
    out_path.parent.mkdir(parents=True, exist_ok=True)

    py_exe, pyw_exe = resolve_venv_executables(repo_root)
    main_py = repo_root / "src" / "kicad_smartnote" / "main.py"
    runtime_cfg = {
        "repo_root": str(repo_root),
        "python": str(py_exe),
        "pythonw": str(pyw_exe),
        "main_py": str(main_py),
    }

    icon_pcm = _render_icon_png(128)
    icon_toolbar = _render_icon_png(32)

    with zipfile.ZipFile(out_path, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("metadata.json", METADATA_PATH.read_text(encoding="utf-8"))
        zf.writestr("resources/icon.png", icon_pcm)
        zf.writestr(
            "plugins/__init__.py",
            (PLUGIN_SRC_DIR / "__init__.py").read_text(encoding="utf-8"),
        )
        zf.writestr(
            "plugins/smartnote_action.py",
            (PLUGIN_SRC_DIR / "smartnote_action.py").read_text(encoding="utf-8"),
        )
        zf.writestr(
            "plugins/smartnote_runtime.json",
            json.dumps(runtime_cfg, indent=2, ensure_ascii=False),
        )
        zf.writestr("plugins/icon.png", icon_toolbar)

    return out_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build KiCad 9 PCM local-install ZIP package")
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Destination .zip file path (default: dist/kicad-smartnote-<ver>-pcm.zip)",
    )
    args = parser.parse_args(argv)
    zip_path = build_pcm_zip(output_zip=args.output)
    print(f"[PCM ZIP BUILT] {zip_path} ({zip_path.stat().st_size / 1024:.1f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
