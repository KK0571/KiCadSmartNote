"""Build a 100% self-contained Windows 64-bit KiCad 9 PCM `.zip` plugin package.

Produces:
  1. `dist/KiCadSmartNote/KiCadSmartNote.exe` (PyInstaller --onedir standalone binary)
  2. `dist/kicad-smartnote-<version>-win64-pcm.zip` (installable on ANY Windows 10/11 PC
     with KiCad 9 via Plugin & Content Manager -> "Install from File...", ZERO Python
     or internet dependency required on the target machine!)
  3. `dist/安装说明.md` (standalone installation & user manual copied beside the zip)

Usage:
    uv run python kicad_plugin/build_standalone_pcm.py [--skip-pyinstaller]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
PLUGIN_DIR = REPO_ROOT / "kicad_plugin"
PLUGIN_SRC_DIR = PLUGIN_DIR / "plugins"
METADATA_PATH = PLUGIN_DIR / "metadata.json"
INSTALL_DOC_PATH = REPO_ROOT / "INSTALL.md"

if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

from build_pcm_zip import _render_icon_png  # noqa: E402

# Unused heavy Qt/stdlib modules excluded to keep the standalone zip compact & fast
_EXCLUDED_MODULES = [
    "tkinter",
    "unittest",
    "test",
    "pytest",
    "PySide6.Qt3DAnimation",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DExtras",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DRender",
    "PySide6.QtBluetooth",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtDesigner",
    "PySide6.QtGraphs",
    "PySide6.QtGraphsWidgets",
    "PySide6.QtHelp",
    "PySide6.QtHttpServer",
    "PySide6.QtLocation",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtNfc",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtQuick3D",
    "PySide6.QtRemoteObjects",
    "PySide6.QtScxml",
    "PySide6.QtSensors",
    "PySide6.QtSerialBus",
    "PySide6.QtSerialPort",
    "PySide6.QtSpatialAudio",
    "PySide6.QtSql",
    "PySide6.QtStateMachine",
    "PySide6.QtSvg",
    "PySide6.QtSvgWidgets",
    "PySide6.QtTest",
    "PySide6.QtTextToSpeech",
    "PySide6.QtUiTools",
    "PySide6.QtWebSockets",
    "PySide6.QtXml",
]


def _platform_tag() -> str:
    if sys.platform == "win32":
        return "win64"
    if sys.platform == "darwin":
        return "macos"
    return "linux64"


def _exe_filename() -> str:
    return "KiCadSmartNote.exe" if sys.platform == "win32" else "KiCadSmartNote"


def build_pyinstaller_onedir(
    *,
    dist_dir: Path,
    work_dir: Path,
    clean: bool = False,
) -> Path:
    """Build `dist_dir/KiCadSmartNote/KiCadSmartNote[.exe]` using PyInstaller --onedir.

    Incremental by default (reuses `work_dir` TOC/hook cache for much faster rebuilds);
    pass `clean=True` after upgrading PySide6 or changing heavy dependencies.
    """
    dist_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    spec_path = work_dir / "KiCadSmartNote.spec"
    if not clean and spec_path.is_file():
        cmd = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--distpath",
            str(dist_dir),
            "--workpath",
            str(work_dir),
            str(spec_path),
        ]
        print("[BUILD] Running incremental PyInstaller using cached spec...", flush=True)
    else:
        data_sep = os.pathsep
        hidden_imports = [
            "PySide6.QtWebChannel",
            "PySide6.QtWebEngineWidgets",
            "PySide6.QtWebEngineCore",
        ]
        if sys.platform == "win32":
            hidden_imports.extend(
                [
                    "win32gui",
                    "win32process",
                    "win32clipboard",
                    "win32con",
                    "watchdog.observers.read_directory_changes",
                ]
            )
        elif sys.platform.startswith("linux"):
            hidden_imports.append("watchdog.observers.inotify")

        cmd = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            *(["--clean"] if clean else []),
            "--onedir",
            "--windowed",
            "--name",
            "KiCadSmartNote",
            "--distpath",
            str(dist_dir),
            "--workpath",
            str(work_dir),
            "--specpath",
            str(work_dir),
            "--paths",
            str(SRC_DIR),
            # Bundle 100% offline frontend assets (HTML, CSS, JS, Marked, KaTeX + 20 woff2 fonts, CodeMirror 6)
            "--add-data",
            f"{SRC_DIR / 'kicad_smartnote' / 'ui' / 'web_assets'}{data_sep}kicad_smartnote/ui/web_assets",
            "--add-data",
            f"{SRC_DIR / 'kicad_smartnote' / 'ui' / 'assets'}{data_sep}kicad_smartnote/ui/assets",
            # Bundle Pint unit definition registries (default_en.txt, constants_en.txt, etc.)
            "--collect-data",
            "pint",
        ]
        for hi in hidden_imports:
            cmd.extend(["--hidden-import", hi])
        for mod in _EXCLUDED_MODULES:
            cmd.extend(["--exclude-module", mod])
        cmd.append(str(SRC_DIR / "kicad_smartnote" / "main.py"))
        print(f"[BUILD] Running full PyInstaller --onedir ({_platform_tag()})...", flush=True)

    subprocess.run(cmd, check=True, cwd=str(REPO_ROOT))

    bundle_dir = dist_dir / "KiCadSmartNote"
    exe_path = bundle_dir / _exe_filename()
    if not exe_path.is_file():
        raise RuntimeError(f"Expected PyInstaller executable not found: {exe_path}")
    return bundle_dir


_KEEP_WEBENGINE_LOCALES = frozenset({"en-us.pak", "zh-cn.pak"})
_REMOVE_RESOURCE_FILES = frozenset(
    {
        "qtwebengine_devtools_resources.pak",
        "qtwebengine_devtools_resources.debug.pak",
        "qtwebengine_resources.debug.pak",
    }
)


def prune_standalone_bundle(bundle_dir: Path) -> tuple[int, int]:
    """Strip unused PySide6/Chromium debug packs, extra locales, and QML trees.

    Saves ~45-55 MB compressed (~170+ MB uncompressed) and ~2,800 tiny files without
    affecting QtWidgets + QtWebEngineView rendering or zh_CN / en_US localization.
    Returns `(removed_file_count, freed_bytes)`.
    """
    pyside_dir = bundle_dir / "_internal" / "PySide6"
    if not pyside_dir.is_dir():
        return 0, 0

    removed_files = 0
    freed_bytes = 0

    def _rm_file(p: Path) -> None:
        nonlocal removed_files, freed_bytes
        if p.is_file():
            try:
                sz = p.stat().st_size
                p.unlink()
                removed_files += 1
                freed_bytes += sz
            except OSError:
                pass

    # 1. Strip Chromium DevTools & *.debug.pak resources (~27 MB compressed / ~85 MB raw)
    res_dir = pyside_dir / "resources"
    if res_dir.is_dir():
        for item in list(res_dir.iterdir()):
            name_lower = item.name.lower()
            if name_lower in _REMOVE_RESOURCE_FILES or name_lower.endswith(".debug.pak"):
                _rm_file(item)

    # 2. Strip unused Qt / Chromium translation packs, keeping only zh_CN & en_US (~13 MB compressed)
    trans_dir = pyside_dir / "translations"
    if trans_dir.is_dir():
        locales_dir = trans_dir / "qtwebengine_locales"
        if locales_dir.is_dir():
            for item in list(locales_dir.iterdir()):
                if item.is_file() and item.name.lower() not in _KEEP_WEBENGINE_LOCALES:
                    _rm_file(item)
        for item in list(trans_dir.iterdir()):
            if item.is_file() and item.suffix.lower() == ".qm":
                low = item.name.lower()
                if not ("_en" in low or "_zh_cn" in low):
                    _rm_file(item)

    # 3. Strip unused QML directory tree (~2,620 files / ~7 MB compressed; app is pure QtWidgets)
    qml_dir = pyside_dir / "qml"
    if qml_dir.is_dir():
        for item in qml_dir.rglob("*"):
            if item.is_file():
                try:
                    freed_bytes += item.stat().st_size
                    removed_files += 1
                except OSError:
                    pass
        shutil.rmtree(qml_dir, ignore_errors=True)

    print(
        f"[PRUNE] Removed {removed_files} unused PySide6 files "
        f"(freed {freed_bytes / (1024 * 1024):.1f} MB raw)",
        flush=True,
    )
    return removed_files, freed_bytes


def pack_standalone_pcm_zip(
    *,
    bundle_dir: Path,
    output_zip: Path | None = None,
    compresslevel: int = 6,
) -> Path:
    """Pack `bundle_dir` + PCM metadata/icons/plugin launcher into a KiCad 9 PCM `.zip`."""
    meta = json.loads(METADATA_PATH.read_text(encoding="utf-8"))
    version = meta["versions"][0]["version"]

    out_zip = output_zip or (
        REPO_ROOT / "dist" / f"kicad-smartnote-{version}-{_platform_tag()}-pcm.zip"
    )
    out_zip.parent.mkdir(parents=True, exist_ok=True)

    icon_pcm = _render_icon_png(128)
    icon_toolbar = _render_icon_png(32)

    file_count = 0
    with zipfile.ZipFile(
        out_zip, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=compresslevel
    ) as zf:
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
        zf.writestr("plugins/icon.png", icon_toolbar)
        if INSTALL_DOC_PATH.is_file():
            zf.writestr("plugins/INSTALL.md", INSTALL_DOC_PATH.read_text(encoding="utf-8"))

        # Pack the entire self-contained PyInstaller --onedir runtime under `plugins/bin/`
        for item in sorted(bundle_dir.rglob("*")):
            if item.is_file():
                rel = item.relative_to(bundle_dir).as_posix()
                arcname = f"plugins/bin/{rel}"
                if sys.platform != "win32":
                    zinfo = zipfile.ZipInfo.from_file(item, arcname=arcname)
                    zinfo.compress_type = zipfile.ZIP_DEFLATED
                    mode = item.stat().st_mode
                    if item.name in ("KiCadSmartNote", "QtWebEngineProcess"):
                        mode |= stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
                    zinfo.external_attr = (mode & 0xFFFF) << 16
                    zf.writestr(zinfo, item.read_bytes(), compresslevel=compresslevel)
                else:
                    zf.write(item, arcname=arcname)
                file_count += 1

    # Also place a human-readable Chinese installation guide right beside the zip
    if INSTALL_DOC_PATH.is_file():
        shutil.copy2(INSTALL_DOC_PATH, out_zip.parent / "安装说明.md")

    size_mb = out_zip.stat().st_size / (1024 * 1024)
    print(
        f"[STANDALONE PCM ZIP READY] {out_zip} ({size_mb:.1f} MB, {file_count} bundled runtime files)",
        flush=True,
    )
    return out_zip


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build standalone self-contained KiCad 9 PCM ZIP package for Windows 64-bit"
    )
    parser.add_argument(
        "--skip-pyinstaller",
        action="store_true",
        help="Reuse existing dist/KiCadSmartNote bundle instead of re-running PyInstaller",
    )
    parser.add_argument(
        "--clean",
        action="store_true",
        help="Force a full clean PyInstaller rebuild (slower; default is incremental cache reuse)",
    )
    parser.add_argument(
        "--fast-zip",
        action="store_true",
        help="Use fast ZIP compression (level=1) for rapid local test builds",
    )
    parser.add_argument(
        "--no-prune",
        action="store_true",
        help="Skip pruning unused PySide6 DevTools/locales/QML resources",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Custom output .zip path",
    )
    args = parser.parse_args(argv)

    dist_dir = REPO_ROOT / "dist"
    work_dir = REPO_ROOT / "build" / "pyinstaller"

    if args.skip_pyinstaller:
        bundle_dir = dist_dir / "KiCadSmartNote"
        if not (bundle_dir / _exe_filename()).is_file():
            raise SystemExit(f"Existing bundle not found: {bundle_dir}")
    else:
        bundle_dir = build_pyinstaller_onedir(
            dist_dir=dist_dir, work_dir=work_dir, clean=args.clean
        )

    if not args.no_prune:
        prune_standalone_bundle(bundle_dir)

    pack_standalone_pcm_zip(
        bundle_dir=bundle_dir,
        output_zip=args.output,
        compresslevel=1 if args.fast_zip else 6,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
