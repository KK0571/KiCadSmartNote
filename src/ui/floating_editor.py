"""Frameless always-on-top floating SmartNote editor with live preview and blur auto-render.

Features:
- Embeds offline CodeMirror 6 + Marked + KaTeX (`editor.html`) via `QWebEngineView`
  and `QWebChannel` for bidirectional real-time communication.
- Live schematic component autocomplete (`{{`, `@`, and `<Ref>.` attribute completion).
- Real-time Python-evaluated preview on every keystroke (<5 ms eval + instant KaTeX).
- Auto-commits & hides on `QEvent.Type.WindowDeactivate` (clicking back onto KiCad),
  `Ctrl+Enter`, or `Esc`, triggering the Phase 2 high-DPI PNG render & write-back pipeline.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from PySide6.QtCore import QEvent, QEventLoop, QObject, QPoint, QTimer, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QVBoxLayout, QWidget

from engine.evaluator import ComponentInfo, render_template
from ui.card_renderer import EDITOR_HTML_PATH


@dataclass(frozen=True)
class EditorCommitPayload:
    """Data emitted when the user finishes editing (blur, Ctrl+Enter, Esc, or button)."""

    note_id: str
    source: str
    theme: str
    transparent_bg: bool
    x_mm: float
    y_mm: float
    name: str = ""


class _EditorBridge(QObject):
    """QWebChannel object exposed to `renderer.js` as `channel.objects.pyBridge`."""

    previewRequested = Signal(str, str, bool)
    commitTriggered = Signal(str, str, bool, str)

    @Slot(str, str, bool)
    def requestPreview(self, source: str, theme: str, transparent_bg: bool) -> None:
        self.previewRequested.emit(source, theme, transparent_bg)

    @Slot(str, str, bool, str)
    def commit(self, source: str, theme: str, transparent_bg: bool, name: str = "") -> None:
        self.commitTriggered.emit(source, theme, transparent_bg, name)


class FloatingEditorWindow(QWidget):
    """Frameless always-on-top floating SmartNote editor with focus-out auto-render."""

    commitRequested = Signal(object)  # Emits EditorCommitPayload

    def __init__(
        self,
        html_path: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._html_path = html_path or EDITOR_HTML_PATH
        self._components: dict[str, ComponentInfo] = {}
        self._active_note_id: str = ""
        self._active_x_mm: float = 150.0
        self._active_y_mm: float = 120.0
        self._is_editing: bool = False
        self._committing: bool = False
        self._blur_commit_enabled: bool = True
        self._page_ready: bool = False

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.resize(860, 480)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._view = QWebEngineView(self)
        settings = self._view.page().settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)

        self._bridge = _EditorBridge(self)
        self._bridge.previewRequested.connect(self._on_preview_requested)
        self._bridge.commitTriggered.connect(self._on_js_commit)

        self._channel = QWebChannel(self._view.page())
        self._channel.registerObject("pyBridge", self._bridge)
        self._view.page().setWebChannel(self._channel)

        layout.addWidget(self._view)
        self._load_editor_page()

    @property
    def is_editing(self) -> bool:
        return self._is_editing

    def set_blur_commit_enabled(self, enabled: bool) -> None:
        """Toggle automatic commit on WindowDeactivate (enabled by default)."""
        self._blur_commit_enabled = bool(enabled)

    def _load_editor_page(self) -> None:
        loop = QEventLoop()
        loaded = [False]

        def _on_load(ok: bool) -> None:
            loaded[0] = ok
            loop.quit()

        self._view.loadFinished.connect(_on_load)
        self._view.load(QUrl.fromLocalFile(str(self._html_path.resolve())))

        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(10_000)
        loop.exec()
        timer.stop()

        if not loaded[0]:
            raise RuntimeError(f"Failed to load floating editor page: {self._html_path}")

        self._run_js("window.SmartNoteApp.setMode('editor');")
        self._page_ready = True

    def _run_js(self, script: str, timeout_ms: int = 3000) -> Any:
        loop = QEventLoop()
        out: list[Any] = [None]

        def _cb(val: Any) -> None:
            out[0] = val
            loop.quit()

        self._view.page().runJavaScript(script, _cb)
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(timeout_ms)
        loop.exec()
        timer.stop()
        return out[0]

    def _run_js_json(self, expr: str, timeout_ms: int = 3000) -> Any:
        raw = self._run_js(f"JSON.stringify({expr})", timeout_ms=timeout_ms)
        if isinstance(raw, str) and raw:
            return json.loads(raw)
        return None

    def open_note(
        self,
        *,
        note_id: str,
        source: str,
        components: Mapping[str, ComponentInfo],
        name: str = "",
        x_mm: float = 150.0,
        y_mm: float = 120.0,
        theme: str = "light",
        transparent_bg: bool = False,
        screen_pos: tuple[int, int] | None = None,
    ) -> None:
        """Open the floating editor pre-populated with `source` and live schematic components."""
        self._active_note_id = note_id
        self._active_x_mm = float(x_mm)
        self._active_y_mm = float(y_mm)
        self._components = dict(components)
        self._committing = False

        # Push schematic component catalog into CodeMirror 6 autocomplete
        catalog = [
            {
                "ref": comp.ref,
                "value": comp.value,
                "pkg": comp.pkg,
                "footprint": comp.footprint,
                "fields": dict(comp.fields),
            }
            for _, comp in sorted(self._components.items())
        ]
        self._run_js(
            f"""(() => {{
                window.SmartNoteApp.setMode('editor');
                window.SmartNoteApp.setTheme({json.dumps(theme)});
                window.SmartNoteApp.setTransparentBg({json.dumps(transparent_bg)});
                window.SmartNoteApp.setNoteName({json.dumps(name)});
                window.SmartNoteApp.setComponents({json.dumps(catalog)});
                window.SmartNoteApp.setEditorValue({json.dumps(source)});
            }})()"""
        )

        # Render initial live preview synchronously
        self._on_preview_requested(source, theme, transparent_bg)

        # Position near cursor / card, clamped inside visible desktop screen geometry
        self._position_near(screen_pos)
        self._is_editing = True
        self.show()
        self.raise_()
        self.activateWindow()
        self._view.setFocus()
        self._run_js("window.SmartNoteApp.focusEditor();")

    def _position_near(self, screen_pos: tuple[int, int] | None) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen_pos is not None:
            pt = QPoint(int(screen_pos[0]), int(screen_pos[1]))
            target_screen = QGuiApplication.screenAt(pt)
            if target_screen is not None:
                screen = target_screen
        if screen is None:
            return
        avail = screen.availableGeometry()
        if screen_pos is None:
            x = avail.center().x() - self.width() // 2
            y = avail.center().y() - self.height() // 2
        else:
            x = int(screen_pos[0]) - self.width() // 4
            y = int(screen_pos[1]) - 40
        x = max(avail.left() + 8, min(x, avail.right() - self.width() - 8))
        y = max(avail.top() + 8, min(y, avail.bottom() - self.height() - 8))
        self.move(x, y)

    def _on_preview_requested(self, source: str, theme: str, transparent_bg: bool) -> None:
        eval_res = render_template(source, self._components)
        if not eval_res.ok:
            status_type = "error"
            status_text = f"⚠ {len(eval_res.errors)} Error(s)"
            error_badge = eval_res.errors[0]
        else:
            status_type = "synced"
            status_text = "✓ Synced"
            error_badge = ""

        payload = {
            "markdown": eval_res.rendered,
            "theme": theme,
            "transparentBg": transparent_bg,
            "statusType": status_type,
            "statusText": status_text,
            "errorBadge": error_badge,
        }
        self._view.page().runJavaScript(
            f"window.SmartNoteApp.renderPreview({json.dumps(payload)});"
        )

    def _on_js_commit(
        self, source: str, theme: str, transparent_bg: bool, name: str = ""
    ) -> None:
        # Defer out of the QWebChannel IPC slot so downstream CardRenderer.render()
        # never runs a nested QEventLoop re-entrantly inside QtWebEngine's IPC dispatcher.
        QTimer.singleShot(
            0,
            lambda s=source, t=theme, bg=transparent_bg, n=name: self._finish_edit(
                source=s, theme=t, transparent_bg=bg, name=n
            ),
        )

    def commit_and_close(self) -> None:
        """Pull current editor state from CodeMirror 6, emit commit, and hide window."""
        if not self._is_editing or self._committing:
            return
        state = self._run_js_json("window.SmartNoteApp.getEditorState()") or {}
        self._finish_edit(
            source=str(state.get("source", "")),
            theme=str(state.get("theme", "light")),
            transparent_bg=bool(state.get("transparentBg", False)),
            name=str(state.get("name", "")),
        )

    def _finish_edit(
        self, *, source: str, theme: str, transparent_bg: bool, name: str = ""
    ) -> None:
        if not self._is_editing or self._committing:
            return
        self._committing = True
        self._is_editing = False
        payload = EditorCommitPayload(
            note_id=self._active_note_id,
            name=name.strip(),
            source=source,
            theme=theme,
            transparent_bg=transparent_bg,
            x_mm=self._active_x_mm,
            y_mm=self._active_y_mm,
        )
        self.hide()
        self._committing = False
        # Emit on the next event-loop tick so hide() settles and QWebChannel is fully unwound
        QTimer.singleShot(0, lambda p=payload: self.commitRequested.emit(p))

    def event(self, event: QEvent) -> bool:
        """Auto-commit and render back to KiCad when the floating editor loses focus."""
        if (
            event.type() == QEvent.Type.WindowDeactivate
            and self._is_editing
            and self._blur_commit_enabled
            and not self._committing
        ):
            # Defer slightly via singleShot(0) so focus transitions within Qt settle first
            QTimer.singleShot(0, self._handle_blur_deactivate)
        return super().event(event)

    def _handle_blur_deactivate(self) -> None:
        if self._is_editing and not self.isActiveWindow() and not self._committing:
            self.commit_and_close()
