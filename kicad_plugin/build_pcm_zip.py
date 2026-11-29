"""Build a KiCad 9 PCM-compliant local `.zip` package for "Install from File...".

Archive layout (strict KiCad 9 PCM v1 specification):
    kicad-smartnote-0.1.0-pcm.zip
    ├── metadata.json
    ├── resources/
    │   └── icon.png                 (64x64 RGBA PNG for PCM UI)
    └── plugins/
        ├── __init__.py
        ├── smartnote_action.py
        ├── smartnote_runtime.json   (bound to this local Python venv & src/main.py)
        └── icon.png                 (24x24 RGBA PNG for toolbar button)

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

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter  # noqa: E402

from install_plugin import resolve_venv_executables  # noqa: E402

METADATA_PATH = REPO_ROOT / "kicad_plugin" / "metadata.json"
PLUGIN_SRC_DIR = REPO_ROOT / "kicad_plugin" / "plugins"


def _render_icon_png(size: int) -> bytes:
    """Render a crisp `size x size` RGBA PNG icon for KiCad PCM and toolbar."""
    app = QGuiApplication.instance()
    if app is None:
        app = QGuiApplication([])

    img = QImage(size, size, QImage.Format.Format_RGBA8888)
    img.fill(Qt.GlobalColor.transparent)
    painter = QPainter(img)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pad = max(1, size // 16)
    radius = max(3, size // 5)
    painter.setBrush(QColor("#1e3a8a"))
    painter.setPen(QColor("#93c5fd"))
    painter.drawRoundedRect(pad, pad, size - 2 * pad, size - 2 * pad, radius, radius)

    painter.setPen(QColor("#ffffff"))
    font = QFont("Segoe UI", max(8, int(size * 0.38)), QFont.Weight.Bold)
    painter.setFont(font)
    painter.drawText(img.rect(), Qt.AlignmentFlag.AlignCenter, "SN")
    painter.end()

    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    buf.close()
    return bytes(ba.data())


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
    main_py = repo_root / "src" / "main.py"
    runtime_cfg = {
        "repo_root": str(repo_root),
        "python": str(py_exe),
        "pythonw": str(pyw_exe),
        "main_py": str(main_py),
    }

    icon_64 = _render_icon_png(64)
    icon_24 = _render_icon_png(24)

    with zipfile.ZipFile(out_path, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("metadata.json", METADATA_PATH.read_text(encoding="utf-8"))
        zf.writestr("resources/icon.png", icon_64)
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
        zf.writestr("plugins/icon.png", icon_24)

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
