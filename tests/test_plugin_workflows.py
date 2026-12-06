"""Phase 4 tests: clipboard S-expr codec, KiCad title resolver, docked menu bar, and plugin installer."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from kicad_smartnote.kicad_bridge.clipboard_bridge import (
    format_smartnote_for_clipboard,
    parse_smartnote_from_sexpr,
)
from kicad_smartnote.kicad_bridge.coord_mapper import resolve_schematic_from_kicad_title
from kicad_smartnote.kicad_bridge.sexpr_parser import (
    SmartNoteMeta,
    create_minimal_png,
    embed_smartnote_meta,
)
from kicad_smartnote.ui.docked_menubar import DockedKiCadMenuBar

# Import installer directly from kicad_plugin/
_PLUGIN_ROOT = Path(__file__).resolve().parent.parent / "kicad_plugin"
if str(_PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(_PLUGIN_ROOT))
from install_plugin import install_kicad_plugin  # noqa: E402


def _ensure_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


class TestClipboardBridge:
    def test_clipboard_sexpr_roundtrip_standalone_and_wrapped(self) -> None:
        meta = SmartNoteMeta(
            note_id="abcd1234-5678-49ab-8cde-0123456789ef",
            source="### 剪贴板测试\n- $\\tau = {{ R2 * C1 | unit('ms', 2) }}$",
            theme="dark",
            referenced_refs=["R2", "C1"],
            last_values={"R2": "470k", "C1": "100n"},
        )
        png = embed_smartnote_meta(create_minimal_png(16, 12, (20, 40, 80, 255)), meta)
        clip_text = format_smartnote_for_clipboard(
            note_uuid=meta.note_id,
            x=182.46,
            y=163.43,
            scale=0.372,
            png_bytes=png,
        )

        # 1. Default KiCad 9 clipboard payload is bare `(image ...)` (not `(kicad_sch ...)`)
        assert clip_text.lstrip().startswith("(image")
        parsed = parse_smartnote_from_sexpr(clip_text)
        assert parsed is not None
        assert parsed.uuid == meta.note_id
        assert parsed.x == pytest.approx(182.46)
        assert parsed.y == pytest.approx(163.43)
        assert parsed.scale == pytest.approx(0.372)
        assert parsed.meta == meta

        # 2. Container-wrapped `(kicad_sch ... (image ...))` payload is also accepted by parser
        wrapped_clip = format_smartnote_for_clipboard(
            note_uuid=meta.note_id,
            x=182.46,
            y=163.43,
            scale=0.372,
            png_bytes=png,
            wrap_kicad_sch=True,
        )
        assert wrapped_clip.lstrip().startswith("(kicad_sch")
        parsed_wrapped = parse_smartnote_from_sexpr(wrapped_clip)
        assert parsed_wrapped is not None
        assert parsed_wrapped.uuid == meta.note_id
        assert parsed_wrapped.meta.source == meta.source

    def test_clipboard_ignores_regular_image_and_plain_text(self) -> None:
        plain_png = create_minimal_png(4, 4)
        plain_clip = format_smartnote_for_clipboard(
            note_uuid="plain-img", x=10.0, y=10.0, scale=1.0, png_bytes=plain_png
        )
        assert parse_smartnote_from_sexpr(plain_clip) is None
        assert parse_smartnote_from_sexpr("hello world") is None
        assert parse_smartnote_from_sexpr("") is None


class TestSchematicTitleDiscovery:
    def test_resolve_from_kicad_common_history_english_and_chinese(self, tmp_path: Path) -> None:
        proj_dir = tmp_path / "my_board"
        proj_dir.mkdir()
        sch_file = proj_dir / "rectifier.kicad_sch"
        pro_file = proj_dir / "rectifier.kicad_pro"
        sch_file.write_text("(kicad_sch)", encoding="utf-8")
        pro_file.write_text("{}", encoding="utf-8")

        cfg_dir = tmp_path / "kicad_cfg_9.0"
        cfg_dir.mkdir()
        (cfg_dir / "kicad_common.json").write_text(
            json.dumps(
                {
                    "session": {
                        "remembered_files": [str(pro_file)],
                    }
                }
            ),
            encoding="utf-8",
        )

        # English title
        r1 = resolve_schematic_from_kicad_title(
            "rectifier — Schematic Editor", kicad_config_dirs=[cfg_dir]
        )
        assert r1 == sch_file.resolve()

        # Chinese title with unsaved '*' marker and [project] suffix (real KiCad 9.0.7 format)
        r2 = resolve_schematic_from_kicad_title(
            "*rectifier [rectifier] — 原理图编辑器", kicad_config_dirs=[cfg_dir]
        )
        assert r2 == sch_file.resolve()

        # Hierarchical sub-sheet inside the same project (e.g. page 2)
        sub_sch = proj_dir / "rectifier_phase2_preview.kicad_sch"
        sub_sch.write_text("(kicad_sch)", encoding="utf-8")
        r_sub = resolve_schematic_from_kicad_title(
            "rectifier_phase2_preview [rectifier] — 原理图编辑器", kicad_config_dirs=[cfg_dir]
        )
        assert r_sub == sub_sch.resolve()

        # Direct full path inside title (current OS path)
        r3 = resolve_schematic_from_kicad_title(f"{sch_file} - Schematic Editor")
        assert r3 == sch_file.resolve()

    def test_extract_direct_schematic_path_supports_windows_and_posix(self) -> None:
        from kicad_smartnote.kicad_bridge.coord_mapper import _extract_direct_schematic_path

        assert (
            _extract_direct_schematic_path(r"C:\Projects\Demo\rectifier.kicad_sch - Schematic Editor")
            == r"C:\Projects\Demo\rectifier.kicad_sch"
        )
        assert (
            _extract_direct_schematic_path(r"*D:\My Designs\amp.kicad_sch — 原理图编辑器")
            == r"D:\My Designs\amp.kicad_sch"
        )
        assert (
            _extract_direct_schematic_path("/tmp/pytest-chroot/demo/rectifier.kicad_sch - Schematic Editor")
            == "/tmp/pytest-chroot/demo/rectifier.kicad_sch"
        )
        assert (
            _extract_direct_schematic_path("*/home/user/my proj/power.kicad_sch — 原理图编辑器")
            == "/home/user/my proj/power.kicad_sch"
        )
        assert _extract_direct_schematic_path("rectifier — Schematic Editor") is None

    def test_win64_sendinput_struct_size_is_40_bytes(self) -> None:
        if sys.platform != "win32":
            pytest.skip("Windows-only SendInput struct check")
        import ctypes
        from kicad_smartnote.kicad_bridge.clipboard_bridge import _INPUT

        expected = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28
        assert ctypes.sizeof(_INPUT) == expected


class TestDockedMenuBarAndInstaller:
    def test_docked_menubar_signals_and_draggable_offset_persistence(self, tmp_path: Path) -> None:
        _ensure_app()
        prefs = tmp_path / "dock_prefs.json"
        bar = DockedKiCadMenuBar(prefs_path=prefs)
        try:
            triggered: list[str] = []
            bar.addRequested.connect(lambda: triggered.append("add"))
            bar.editSelectedRequested.connect(lambda: triggered.append("edit"))
            bar.updateSelectedRequested.connect(lambda: triggered.append("update_selected"))
            bar.updateAllRequested.connect(lambda: triggered.append("update_all"))
            bar.pasteLatestRequested.connect(lambda: triggered.append("paste"))
            bar.quitRequested.connect(lambda: triggered.append("quit"))

            bar.set_schematic_label("rectifier.kicad_sch")
            bar.set_watch_checked(False)
            assert bar._act_watch.isChecked() is False

            # Custom dragged position offset persists to disk and reloads cleanly
            bar.set_offset_from_top_right(260, 80)
            assert bar.offset_from_top_right == (260, 80)
            assert prefs.is_file()

            bar2 = DockedKiCadMenuBar(prefs_path=prefs)
            try:
                assert bar2.offset_from_top_right == (260, 80)
                bar2.reset_position()
                assert bar2.offset_from_top_right == (155, 34)
            finally:
                bar2.close()

            bar.addRequested.emit()
            bar.editSelectedRequested.emit()
            bar.updateSelectedRequested.emit()
            bar.updateAllRequested.emit()
            bar.pasteLatestRequested.emit()
            bar.quitRequested.emit()
            assert triggered == ["add", "edit", "update_selected", "update_all", "paste", "quit"]
        finally:
            bar.close()

    def test_plugin_installer_writes_valid_plugin_bundle(self, tmp_path: Path) -> None:
        plugin_dir = tmp_path / "kicad9_plugins" / "kicad_smartnote"
        bat_path = tmp_path / "Start_KiCad_SmartNote.bat"
        info = install_kicad_plugin(
            target_dir=plugin_dir,
            launcher_bat_path=bat_path,
            dry_run=False,
        )

        assert Path(info["plugin_dir"]) == plugin_dir
        assert (plugin_dir / "__init__.py").is_file()
        assert (plugin_dir / "smartnote_action.py").is_file()
        runtime_json = plugin_dir / "smartnote_runtime.json"
        assert runtime_json.is_file()
        cfg = json.loads(runtime_json.read_text(encoding="utf-8"))
        assert Path(cfg["main_py"]).name == "main.py"
        assert bat_path.is_file()
        assert "main.py" in bat_path.read_text(encoding="utf-8")

    def test_pcm_zip_package_matches_kicad9_schema(self, tmp_path: Path) -> None:
        import struct
        import zipfile
        from build_pcm_zip import build_pcm_zip
        from kicad_smartnote.kicad_bridge.sexpr_parser import iter_png_chunks

        out_zip = tmp_path / "kicad-smartnote-test-pcm.zip"
        built = build_pcm_zip(output_zip=out_zip)
        assert built == out_zip and out_zip.is_file()

        with zipfile.ZipFile(out_zip, "r") as zf:
            names = set(zf.namelist())
            assert names == {
                "metadata.json",
                "resources/icon.png",
                "plugins/__init__.py",
                "plugins/smartnote_action.py",
                "plugins/smartnote_runtime.json",
                "plugins/icon.png",
            }
            meta = json.loads(zf.read("metadata.json").decode("utf-8"))
            assert meta["$schema"] == "https://go.kicad.org/pcm/schemas/v1"
            assert meta["type"] == "plugin"
            assert meta["identifier"] == "com.kicad.smartnote"
            assert meta["versions"][0]["kicad_version"] == "9.0"

            # Verify PCM icon PNG (128x128) and toolbar icon PNG (32x32)
            icon_chunks = iter_png_chunks(zf.read("resources/icon.png"), verify_crc=True)
            ihdr = [d for t, d in icon_chunks if t == b"IHDR"][0]
            assert struct.unpack(">II", ihdr[:8]) == (128, 128)
            tb_chunks = iter_png_chunks(zf.read("plugins/icon.png"), verify_crc=True)
            tb_ihdr = [d for t, d in tb_chunks if t == b"IHDR"][0]
            assert struct.unpack(">II", tb_ihdr[:8]) == (32, 32)

    def test_standalone_pcm_zip_packs_portable_bin_and_install_doc(self, tmp_path: Path) -> None:
        import zipfile
        from build_standalone_pcm import pack_standalone_pcm_zip

        # Simulate a PyInstaller --onedir output directory
        fake_bundle = tmp_path / "KiCadSmartNote"
        (fake_bundle / "_internal").mkdir(parents=True)
        (fake_bundle / "KiCadSmartNote.exe").write_bytes(b"MZ_FAKE_EXE")
        (fake_bundle / "_internal" / "marker.txt").write_text("ok", encoding="utf-8")

        out_zip = tmp_path / "dist" / "kicad-smartnote-0.1.0-win64-pcm.zip"
        built = pack_standalone_pcm_zip(bundle_dir=fake_bundle, output_zip=out_zip)
        assert built == out_zip and out_zip.is_file()
        assert (out_zip.parent / "安装说明.md").is_file()

        with zipfile.ZipFile(out_zip, "r") as zf:
            names = set(zf.namelist())
            assert "metadata.json" in names
            assert "resources/icon.png" in names
            assert "plugins/__init__.py" in names
            assert "plugins/smartnote_action.py" in names
            assert "plugins/icon.png" in names
            assert "plugins/INSTALL.md" in names
            assert "plugins/bin/KiCadSmartNote.exe" in names
            assert "plugins/bin/_internal/marker.txt" in names
            # Must NOT contain machine-specific smartnote_runtime.json!
            assert "plugins/smartnote_runtime.json" not in names


class TestUpdateAndPasteSync:
    def test_trigger_kicad_save_skips_clean_window_and_waits_for_mtime_on_dirty(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import kicad_smartnote.kicad_bridge.clipboard_bridge as cb

        sch = tmp_path / "demo.kicad_sch"
        sch.write_text("(kicad_sch)", encoding="utf-8")

        sent_keys: list[int] = []
        monkeypatch.setattr(cb, "_focus_hwnd", lambda _hwnd: True)

        def _fake_send(vk: int) -> None:
            sent_keys.append(vk)
            # Simulate KiCad flushing the schematic file to disk on Ctrl+S
            sch.write_text("(kicad_sch (version 20250114))", encoding="utf-8")

        monkeypatch.setattr(cb, "_send_ctrl_key", _fake_send)
        monkeypatch.setattr(cb, "HAS_WIN32_CLIPBOARD", True)
        monkeypatch.setattr(cb.sys, "platform", "win32")

        class _FakeWin32Gui:
            title = "demo [demo] — 原理图编辑器"

            @classmethod
            def GetWindowText(cls, _hwnd: int) -> str:
                return cls.title

        monkeypatch.setattr(cb, "win32gui", _FakeWin32Gui, raising=False)
        bridge = cb.WindowsClipboardBridge()

        # 1. Clean title (no `*`) -> skips Ctrl+S completely
        bridge.trigger_kicad_save(12345, wait_sec=0.2, schematic_path=sch)
        assert sent_keys == []

        # 2. Dirty title (leading `*`) -> sends Ctrl+S and returns once mtime updates
        _FakeWin32Gui.title = "*demo [demo] — 原理图编辑器"
        bridge.trigger_kicad_save(12345, wait_sec=0.2, schematic_path=sch)
        assert sent_keys == [cb.VK_S]

    def test_update_selected_note_falls_back_when_component_selected_and_refreshes_paste_cache(
        self, tmp_path: Path
    ) -> None:
        from types import SimpleNamespace
        from kicad_smartnote.engine.evaluator import render_template
        from kicad_smartnote.kicad_bridge.file_watcher import RecalcSummary
        from kicad_smartnote.kicad_bridge.sexpr_parser import SchematicDocument, extract_smartnote_meta
        from kicad_smartnote.main import SmartNoteCompanion

        # Copy sample schematic and embed a SmartNote referencing R1
        fixture = Path(__file__).resolve().parent / "fixtures" / "sample.kicad_sch"
        sch = tmp_path / "board.kicad_sch"
        sch.write_text(fixture.read_text(encoding="utf-8"), encoding="utf-8")

        doc = SchematicDocument.load(sch)
        meta_old = SmartNoteMeta(
            note_id="11111111-2222-3333-4444-555555555555",
            source="R11 = {{ R11 }}",
            theme="light",
            referenced_refs=["R11"],
            last_values={"R11": "10k"},
        )
        old_png = embed_smartnote_meta(create_minimal_png(8, 8, (10, 10, 10, 255)), meta_old)
        doc.upsert_smartnote(
            note_id=meta_old.note_id,
            x=100.0,
            y=50.0,
            scale=0.372,
            png_bytes=old_png,
            meta=meta_old,
        )
        doc.save()

        # Simulate user editing R11 from 10k -> 47k in KiCad (saved when trigger_kicad_save runs)
        saved_calls: list[Path | None] = []
        pasted_calls: list[dict[str, object]] = []

        class _FakeBridge:
            def inspect_selected_smartnote(self, _hwnd: int) -> None:
                # User just finished editing R11, so R11 (not the SmartNote card) is selected!
                return None

            def trigger_kicad_save(
                self, _hwnd: int, wait_sec: float = 0.25, schematic_path: Path | None = None
            ) -> None:
                saved_calls.append(schematic_path)
                # Flush edited component value to disk
                txt = sch.read_text(encoding="utf-8").replace('"10k"', '"47k"', 1)
                sch.write_text(txt, encoding="utf-8")

            def paste_smartnote_into_kicad(self, _hwnd: int, **kwargs: object) -> bool:
                pasted_calls.append(kwargs)
                return True

        class _FakeRenderer:
            def render_smartnote(
                self,
                source: str,
                components: dict[str, object],
                *,
                note_id: str,
                theme: str = "light",
                transparent_bg: bool = False,
                dpr: float = 4.0,
                show_status: bool = True,
            ):
                eval_res = render_template(source, components)  # type: ignore[arg-type]
                last_vals = {
                    ref: getattr(components[ref], "value", "")
                    for ref in eval_res.referenced_refs
                    if ref in components
                }
                new_meta = SmartNoteMeta(
                    note_id=note_id,
                    source=source,
                    theme=theme,
                    referenced_refs=eval_res.referenced_refs,
                    last_values=last_vals,
                )
                png = embed_smartnote_meta(create_minimal_png(10, 10, (20, 30, 40, 255)), new_meta)
                card = SimpleNamespace(
                    png_bytes=png, kicad_scale=0.372, render_time_ms=12.0
                )
                return card, new_meta, eval_res

        # Build a lightweight companion instance bypassing full Qt tray/hook boot
        companion = SmartNoteCompanion.__new__(SmartNoteCompanion)
        companion._schematic_path = sch
        companion._clipboard_bridge = _FakeBridge()  # type: ignore[assignment]
        companion._renderer = _FakeRenderer()  # type: ignore[assignment]
        companion._watcher = None
        companion._last_rendered_paste = None
        companion._pending_md_overrides = {}
        companion._ensure_schematic_bound = lambda: True  # type: ignore[method-assign]
        companion._active_kicad_hwnd = lambda: 99999  # type: ignore[method-assign]
        notifications: list[tuple[str, str]] = []
        companion._notify = lambda t, m: notifications.append((t, m))  # type: ignore[method-assign]

        companion.update_selected_note()

        assert saved_calls == [sch]
        assert len(pasted_calls) == 1
        assert pasted_calls[0]["replace_selected"] is False
        pasted_meta = extract_smartnote_meta(pasted_calls[0]["png_bytes"])  # type: ignore[arg-type]
        assert pasted_meta is not None
        assert pasted_meta.last_values["R11"] == "47k"
        assert companion._last_rendered_paste is not None
        assert companion._last_rendered_paste["png_bytes"] == pasted_calls[0]["png_bytes"]

        # Verify `_on_watcher_recalculated` also refreshes `_last_rendered_paste` from disk
        doc2 = SchematicDocument.load(sch)
        meta_disk = SmartNoteMeta(
            note_id=meta_old.note_id,
            source="R11 = {{ R11 }}",
            theme="light",
            referenced_refs=["R11"],
            last_values={"R11": "100k"},
        )
        disk_png = embed_smartnote_meta(create_minimal_png(12, 12, (5, 5, 5, 255)), meta_disk)
        doc2.upsert_smartnote(
            note_id=meta_old.note_id,
            x=100.0,
            y=50.0,
            scale=0.372,
            png_bytes=disk_png,
            meta=meta_disk,
        )
        doc2.save()

        companion._on_watcher_recalculated(
            RecalcSummary(
                schematic_path=sch,
                total_notes=1,
                updated_note_ids=[meta_old.note_id],
                changed_refs={"R11": ("47k", "100k")},
                wrote_file=True,
                elapsed_ms=45.0,
            )
        )
        refreshed_meta = extract_smartnote_meta(companion._last_rendered_paste["png_bytes"])  # type: ignore[arg-type]
        assert refreshed_meta is not None
        assert refreshed_meta.last_values["R11"] == "100k"

    def test_ipc_wake_and_idempotent_shutdown(self, tmp_path: Path) -> None:
        from PySide6.QtNetwork import QLocalServer
        from kicad_smartnote.main import SmartNoteCompanion, _send_wake_to_running_instance

        app = _ensure_app()
        server_name = f"SmartNoteTestIPC_{tmp_path.name}"
        QLocalServer.removeServer(server_name)
        server = QLocalServer()
        assert server.listen(server_name)
        received: list[str] = []
        try:
            sch_path = tmp_path / "demo.kicad_sch"
            sch_path.write_text("(kicad_sch)", encoding="utf-8")
            import subprocess

            # Spawn a real child process to test genuine cross-process QLocalSocket IPC
            # (avoids Qt thread-affinity quirks when running QLocalSocket in a Python thread).
            src_dir = str(Path(__file__).resolve().parent.parent / "src")
            child_code = (
                "import sys; from pathlib import Path; "
                f"sys.path.insert(0, {src_dir!r}); "
                "from kicad_smartnote.main import _send_wake_to_running_instance; "
                f"ok = _send_wake_to_running_instance(Path({str(sch_path)!r}), "
                f"server_name={server_name!r}, timeout_ms=2000); "
                "sys.exit(0 if ok else 2)"
            )
            proc = subprocess.Popen([sys.executable, "-c", child_code])
            try:
                if server.waitForNewConnection(4000):
                    sock = server.nextPendingConnection()
                    if sock is not None:
                        if sock.bytesAvailable() > 0 or sock.waitForReadyRead(1000):
                            received.append(bytes(sock.readAll()).decode("utf-8"))
                        sock.write(b"OK\n")
                        sock.flush()
                        sock.waitForBytesWritten(500)
                        sock.disconnectFromServer()
                        sock.deleteLater()
                rc = proc.wait(timeout=5.0)
            finally:
                if proc.poll() is None:
                    proc.kill()
            assert rc == 0
            assert len(received) == 1
            assert "demo.kicad_sch" in received[0]
        finally:
            server.close()
            QLocalServer.removeServer(server_name)

        # Verify shutdown() is idempotent and releases singleton mutex immediately
        released = 0
        closed_renderer = 0

        def _release() -> None:
            nonlocal released
            released += 1

        class _DummyRenderer:
            def close(self) -> None:
                nonlocal closed_renderer
                closed_renderer += 1

        class _DummyApp:
            def quit(self) -> None:
                pass

        comp = SmartNoteCompanion.__new__(SmartNoteCompanion)
        comp._shutting_down = False
        comp._ipc_server = None
        comp._on_release_singleton = _release
        comp._dblclick_hook = None
        comp._hotkey_filter = None
        comp._dock_bar = None
        comp._watcher = None
        comp._editor = None
        comp._help_dialog = None
        comp._hotkey_dialog = None
        comp._renderer = _DummyRenderer()  # type: ignore[assignment]
        comp._tray = None
        comp._app = _DummyApp()  # type: ignore[assignment]

        comp.shutdown()
        comp.shutdown()  # Second call (e.g. from app.aboutToQuit) must be a no-op
        assert released == 1
        assert closed_renderer == 1

    def test_plugin_launcher_sanitizes_kicad_embedded_python_env(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import importlib.util
        from kicad_smartnote.kicad_bridge.plugin_installer import install_kicad_plugin_files

        dest = tmp_path / "kicad_smartnote"
        install_kicad_plugin_files(target_dir=dest)
        action_py = dest / "smartnote_action.py"
        assert action_py.is_file()

        spec = importlib.util.spec_from_file_location("test_smartnote_action", action_py)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        monkeypatch.setenv("PYTHONNOUSERSITE", "1")
        monkeypatch.setenv("PYTHONHOME", r"D:\Program Files\KiCad\9.0\bin")
        monkeypatch.setenv("PYTHONPATH", r"D:\Program Files\KiCad\9.0\bin\Lib")
        monkeypatch.setenv("QT_PLUGIN_PATH", r"D:\Program Files\KiCad\9.0\plugins")
        monkeypatch.setenv("VIRTUAL_ENV", r"C:\fake\venv")
        monkeypatch.setenv("SMARTNOTE_KEEP_ME", "ok")

        cleaned = mod._clean_subprocess_env()
        assert "PYTHONNOUSERSITE" not in cleaned
        assert "PYTHONHOME" not in cleaned
        assert "PYTHONPATH" not in cleaned
        assert "QT_PLUGIN_PATH" not in cleaned
        assert "VIRTUAL_ENV" not in cleaned
        assert cleaned.get("SMARTNOTE_KEEP_ME") == "ok"

        cfg = json.loads((dest / "smartnote_runtime.json").read_text(encoding="utf-8"))
        assert cfg["module"] == "kicad_smartnote"

    def test_cli_doctor_and_module_entry(self, tmp_path: Path) -> None:
        from kicad_smartnote.cli import main as cli_main

        dest = tmp_path / "kicad_smartnote"
        assert cli_main(["--install-plugin", "--plugin-dir", str(dest)]) == 0
        assert (dest / "smartnote_action.py").is_file()
        assert (dest / "icon.png").is_file()
        assert cli_main(["--doctor", "--plugin-dir", str(dest)]) == 0
        assert cli_main(["--uninstall-plugin", "--plugin-dir", str(dest)]) == 0
        assert not dest.exists()

    def test_version_numbers_are_synchronized(self) -> None:
        import tomllib
        from kicad_smartnote import __version__

        repo_root = Path(__file__).resolve().parent.parent
        pyproject = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
        pcm_meta = json.loads((repo_root / "kicad_plugin" / "metadata.json").read_text(encoding="utf-8"))

        assert pyproject["project"]["version"] == __version__
        assert pcm_meta["versions"][0]["version"] == __version__



