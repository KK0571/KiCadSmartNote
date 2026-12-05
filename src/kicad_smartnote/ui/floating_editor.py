"""Frameless always-on-top floating SmartNote editor with live preview.

Features:
- Embeds offline CodeMirror 6 + Marked + KaTeX (`editor.html`) via `QWebEngineView`
  and `QWebChannel` for bidirectional real-time communication.
- Live schematic component autocomplete (`{{`, `@`, and `<Ref>.` attribute completion).
- Real-time Python-evaluated preview on every keystroke (<5 ms eval + instant KaTeX).
- Commits & hides explicitly on「完成渲染」button, `Ctrl+Enter`, or `Esc`,
  triggering the Phase 2 high-DPI PNG render & write-back pipeline.
  Blur auto-commit on `QEvent.Type.WindowDeactivate` is disabled by default so users
  can switch to external datasheets/docs without interrupting editing.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from PySide6.QtCore import QEvent, QEventLoop, QObject, QPoint, QRect, QTimer, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QGuiApplication, QHideEvent, QMouseEvent, QShowEvent
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QVBoxLayout, QWidget

from kicad_smartnote.engine.evaluator import ComponentInfo, render_template
from kicad_smartnote.i18n import get_editor_locale_dict
from kicad_smartnote.kicad_bridge.sexpr_parser import DEFAULT_BG_MODE, normalize_bg_mode
from kicad_smartnote.ui.card_renderer import EDITOR_HTML_PATH
from kicad_smartnote.ui.docked_menubar import EditorIntegratedMenuBar

# Win32 non-client hit-test constants for native 8-way resizing on frameless windows
_WM_NCHITTEST = 0x0084
_HTLEFT = 10
_HTRIGHT = 11
_HTTOP = 12
_HTTOPLEFT = 13
_HTTOPRIGHT = 14
_HTBOTTOM = 15
_HTBOTTOMLEFT = 16
_HTBOTTOMRIGHT = 17
_RESIZE_MARGIN_PX = 4
_CORNER_HIT_PX = 12


@dataclass(frozen=True)
class EditorCommitPayload:
    """Data emitted when the user finishes editing (button, Ctrl+Enter, Esc, or optional blur)."""

    note_id: str
    source: str
    theme: str
    transparent_bg: bool
    x_mm: float
    y_mm: float
    name: str = ""
    bg_mode: str = DEFAULT_BG_MODE


class _EditorBridge(QObject):
    """QWebChannel object exposed to `renderer.js` as `channel.objects.pyBridge`."""

    previewRequested = Signal(str, str, str)
    commitTriggered = Signal(str, str, str, str)
    dragRequested = Signal()
    resizeRequested = Signal(str)

    @Slot(str, str, str)
    def requestPreview(self, source: str, theme: str, bg_mode: str) -> None:
        self.previewRequested.emit(source, theme, normalize_bg_mode(bg_mode))

    @Slot(str, str, str, str)
    def commit(self, source: str, theme: str, bg_mode: str, name: str = "") -> None:
        self.commitTriggered.emit(source, theme, normalize_bg_mode(bg_mode), name)

    @Slot()
    def startWindowDrag(self) -> None:
        self.dragRequested.emit()

    @Slot(str)
    def startWindowResize(self, edges: str = "bottom-right") -> None:
        self.resizeRequested.emit(edges)


class FloatingEditorWindow(QWidget):
    """Frameless always-on-top movable SmartNote editor with integrated menu bar and live preview."""

    commitRequested = Signal(object)  # Emits EditorCommitPayload
    visibilityChanged = Signal(bool)
    bgModeChanged = Signal(str)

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
        self._blur_commit_enabled: bool = False
        self._page_ready: bool = False
        self._last_visible: bool = False
        self._current_theme: str = "light"
        self._current_bg_mode: str = DEFAULT_BG_MODE
        self._pending_js_callbacks: set[Any] = set()
        self._resize_edges: Qt.Edge = Qt.Edge(0)
        self._resize_start_global: QPoint = QPoint()
        self._resize_start_geom: QRect = QRect()

        self.setObjectName("SmartNoteFloatingEditor")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMouseTracking(True)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setMinimumSize(560, 360)
        self.resize(880, 520)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(
            _RESIZE_MARGIN_PX, _RESIZE_MARGIN_PX, _RESIZE_MARGIN_PX, _RESIZE_MARGIN_PX
        )
        layout.setSpacing(0)

        # Integrated full-width draggable SmartNote menu bar at the top of the editor window
        self._menu_bar = EditorIntegratedMenuBar(self)
        self._menu_bar.closeEditorRequested.connect(self.cancel_and_close)
        layout.addWidget(self._menu_bar)

        self._view = QWebEngineView(self)
        settings = self._view.page().settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)

        self._bridge = _EditorBridge(self)
        self._bridge.previewRequested.connect(self._on_preview_requested)
        self._bridge.commitTriggered.connect(self._on_js_commit)
        self._bridge.dragRequested.connect(self._on_js_start_drag)
        self._bridge.resizeRequested.connect(self._on_js_start_resize)

        self._channel = QWebChannel(self._view.page())
        self._channel.registerObject("pyBridge", self._bridge)
        self._view.page().setWebChannel(self._channel)

        layout.addWidget(self._view, 1)
        self._apply_window_theme("light")
        self._load_editor_page()

    @property
    def menu_bar(self) -> EditorIntegratedMenuBar:
        """Return the integrated top menu bar embedded in this editor window."""
        return self._menu_bar

    @property
    def is_editing(self) -> bool:
        return self._is_editing

    @property
    def blur_commit_enabled(self) -> bool:
        return self._blur_commit_enabled

    def set_blur_commit_enabled(self, enabled: bool) -> None:
        """Toggle automatic commit on WindowDeactivate (disabled by default)."""
        self._blur_commit_enabled = bool(enabled)

    def _apply_window_theme(self, theme: str) -> None:
        normalized = "dark" if theme == "dark" else "light"
        if normalized == self._current_theme and self.styleSheet():
            return
        self._current_theme = normalized
        border = "#475569" if normalized == "dark" else "#94a3b8"
        bg = "#0f172a" if normalized == "dark" else "#f8fafc"
        self.setStyleSheet(
            f"QWidget#SmartNoteFloatingEditor {{ background: {bg}; border: 1px solid {border}; }}"
        )
        self._menu_bar.set_theme(normalized)

    def _on_js_start_drag(self) -> None:
        wh = self.windowHandle()
        if wh is not None:
            wh.startSystemMove()

    def _on_js_start_resize(self, edges_spec: str) -> None:
        wh = self.windowHandle()
        if wh is None:
            return
        tokens = {tok.strip().lower() for tok in edges_spec.replace("_", "-").split("-") if tok.strip()}
        qt_edges = Qt.Edge(0)
        if "left" in tokens:
            qt_edges |= Qt.Edge.LeftEdge
        if "right" in tokens:
            qt_edges |= Qt.Edge.RightEdge
        if "top" in tokens:
            qt_edges |= Qt.Edge.TopEdge
        if "bottom" in tokens:
            qt_edges |= Qt.Edge.BottomEdge
        if qt_edges == Qt.Edge(0):
            qt_edges = Qt.Edge.RightEdge | Qt.Edge.BottomEdge
        wh.startSystemResize(qt_edges)

    def _edges_at_pos(self, pos: QPoint) -> Qt.Edge:
        """Detect which outer resize border(s) contain local point `pos`."""
        m = _RESIZE_MARGIN_PX
        c = _CORNER_HIT_PX
        x, y = pos.x(), pos.y()
        w, h = self.width(), self.height()

        on_left = x <= m
        on_right = x >= w - 1 - m
        on_top = y <= m
        on_bottom = y >= h - 1 - m

        edges = Qt.Edge(0)
        if on_left:
            edges |= Qt.Edge.LeftEdge
            if y <= c:
                edges |= Qt.Edge.TopEdge
            elif y >= h - 1 - c:
                edges |= Qt.Edge.BottomEdge
        elif on_right:
            edges |= Qt.Edge.RightEdge
            if y <= c:
                edges |= Qt.Edge.TopEdge
            elif y >= h - 1 - c:
                edges |= Qt.Edge.BottomEdge

        if on_top:
            edges |= Qt.Edge.TopEdge
            if x <= c:
                edges |= Qt.Edge.LeftEdge
            elif x >= w - 1 - c:
                edges |= Qt.Edge.RightEdge
        elif on_bottom:
            edges |= Qt.Edge.BottomEdge
            if x <= c:
                edges |= Qt.Edge.LeftEdge
            elif x >= w - 1 - c:
                edges |= Qt.Edge.RightEdge

        return edges

    def _update_resize_cursor(self, edges: Qt.Edge) -> None:
        left = bool(edges & Qt.Edge.LeftEdge)
        right = bool(edges & Qt.Edge.RightEdge)
        top = bool(edges & Qt.Edge.TopEdge)
        bottom = bool(edges & Qt.Edge.BottomEdge)
        if (top and left) or (bottom and right):
            self.setCursor(Qt.CursorShape.SizeFDiagCursor)
        elif (top and right) or (bottom and left):
            self.setCursor(Qt.CursorShape.SizeBDiagCursor)
        elif left or right:
            self.setCursor(Qt.CursorShape.SizeHorCursor)
        elif top or bottom:
            self.setCursor(Qt.CursorShape.SizeVerCursor)
        else:
            self.unsetCursor()

    def nativeEvent(self, event_type: bytes, message: int):  # type: ignore[override]
        """Enable native Windows 8-way edge/corner resizing on the frameless outer border."""
        if sys.platform == "win32" and event_type == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == _WM_NCHITTEST:
                x = ctypes.c_short(msg.lParam & 0xFFFF).value
                y = ctypes.c_short((msg.lParam >> 16) & 0xFFFF).value
                rect = wintypes.RECT()
                user32 = ctypes.windll.user32
                user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT)]
                user32.GetWindowRect.restype = wintypes.BOOL
                if user32.GetWindowRect(ctypes.c_void_p(int(self.winId())), ctypes.byref(rect)):
                    dpr = max(1.0, float(self.devicePixelRatioF()))
                    border = max(_RESIZE_MARGIN_PX, int(round(_RESIZE_MARGIN_PX * dpr)))
                    corner = max(_CORNER_HIT_PX, int(round(_CORNER_HIT_PX * dpr)))

                    on_left = rect.left <= x < rect.left + border
                    on_right = rect.right - border <= x <= rect.right
                    on_top = rect.top <= y < rect.top + border
                    on_bottom = rect.bottom - border <= y <= rect.bottom

                    if (on_top and x < rect.left + corner) or (on_left and y < rect.top + corner):
                        return True, _HTTOPLEFT
                    if (on_top and x >= rect.right - corner) or (on_right and y < rect.top + corner):
                        return True, _HTTOPRIGHT
                    if (on_bottom and x < rect.left + corner) or (
                        on_left and y >= rect.bottom - corner
                    ):
                        return True, _HTBOTTOMLEFT
                    if (on_bottom and x >= rect.right - corner) or (
                        on_right and y >= rect.bottom - corner
                    ):
                        return True, _HTBOTTOMRIGHT
                    if on_left:
                        return True, _HTLEFT
                    if on_right:
                        return True, _HTRIGHT
                    if on_top:
                        return True, _HTTOP
                    if on_bottom:
                        return True, _HTBOTTOM
        return super().nativeEvent(event_type, message)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            edges = self._edges_at_pos(event.position().toPoint())
            if edges != Qt.Edge(0):
                self._resize_edges = edges
                self._resize_start_global = event.globalPosition().toPoint()
                self._resize_start_geom = self.geometry()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._resize_edges != Qt.Edge(0) and (event.buttons() & Qt.MouseButton.LeftButton):
            delta = event.globalPosition().toPoint() - self._resize_start_global
            geom = QRect(self._resize_start_geom)
            min_w = self.minimumWidth()
            min_h = self.minimumHeight()

            if self._resize_edges & Qt.Edge.LeftEdge:
                new_left = min(geom.left() + delta.x(), geom.right() - min_w + 1)
                geom.setLeft(new_left)
            if self._resize_edges & Qt.Edge.RightEdge:
                new_right = max(geom.right() + delta.x(), geom.left() + min_w - 1)
                geom.setRight(new_right)
            if self._resize_edges & Qt.Edge.TopEdge:
                new_top = min(geom.top() + delta.y(), geom.bottom() - min_h + 1)
                geom.setTop(new_top)
            if self._resize_edges & Qt.Edge.BottomEdge:
                new_bottom = max(geom.bottom() + delta.y(), geom.top() + min_h - 1)
                geom.setBottom(new_bottom)

            self.setGeometry(geom)
            event.accept()
            return

        self._update_resize_cursor(self._edges_at_pos(event.position().toPoint()))
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._resize_edges != Qt.Edge(0) and event.button() == Qt.MouseButton.LeftButton:
            self._resize_edges = Qt.Edge(0)
            self._update_resize_cursor(self._edges_at_pos(event.position().toPoint()))
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self._last_visible:
            self._last_visible = True
            self.visibilityChanged.emit(True)

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        if self._last_visible:
            self._last_visible = False
            self.visibilityChanged.emit(False)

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
        self.apply_locale()

    def apply_locale(self, lang: str | None = None) -> None:
        """Apply the active (or specified) language to the integrated header bar and web editor."""
        self._menu_bar.retranslate_ui()
        if self._page_ready:
            locale_dict = get_editor_locale_dict(lang)
            self._view.page().runJavaScript(
                f"window.SmartNoteApp.applyLocale({json.dumps(locale_dict, ensure_ascii=False)});"
            )

    def retranslate_ui(self) -> None:
        self.apply_locale()

    def insert_text(self, text: str) -> None:
        """Insert a template or syntax snippet at the cursor in the active CodeMirror 6 editor."""
        if not self._page_ready or not text:
            return
        self._view.page().runJavaScript(
            f"window.SmartNoteApp.insertEditorText({json.dumps(text, ensure_ascii=False)});"
        )

    def _run_js(self, script: str, timeout_ms: int = 3000) -> Any:
        loop = QEventLoop()
        out: list[Any] = [None]
        done = [False]

        def _cb(val: Any) -> None:
            out[0] = val
            done[0] = True
            self._pending_js_callbacks.discard(_cb)
            if loop.isRunning():
                loop.quit()

        # Keep strong reference until Chromium actually invokes `_cb` (prevents shiboken6 UAF)
        self._pending_js_callbacks.add(_cb)
        self._view.page().runJavaScript(script, _cb)
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(timeout_ms)
        if not done[0]:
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
        bg_mode: str | None = None,
        transparent_bg: bool | None = None,
        screen_pos: tuple[int, int] | None = None,
    ) -> None:
        """Open the floating editor pre-populated with `source` and live schematic components."""
        self._active_note_id = note_id
        self._active_x_mm = float(x_mm)
        self._active_y_mm = float(y_mm)
        self._components = dict(components)
        self._committing = False
        resolved_bg = normalize_bg_mode(bg_mode, transparent_bg)
        self._current_bg_mode = resolved_bg
        self._menu_bar.set_bg_mode_checked(resolved_bg)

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
                window.SmartNoteApp.applyLocale({json.dumps(get_editor_locale_dict(), ensure_ascii=False)});
                window.SmartNoteApp.setTheme({json.dumps(theme)});
                window.SmartNoteApp.setBgMode({json.dumps(resolved_bg)});
                window.SmartNoteApp.setNoteName({json.dumps(name)});
                window.SmartNoteApp.setComponents({json.dumps(catalog)});
                window.SmartNoteApp.setEditorValue({json.dumps(source)});
            }})()"""
        )

        # Render initial live preview synchronously
        self._on_preview_requested(source, theme, resolved_bg)

        # Position near cursor / card when freshly opening; keep user's dragged spot if already visible
        if not self.isVisible():
            self._position_near(screen_pos)
        self._is_editing = True
        self.show()
        self.raise_()
        self.activateWindow()
        self._view.setFocus()
        self._run_js("window.SmartNoteApp.focusEditor();")

    def set_bg_mode(self, bg_mode: str) -> None:
        """Switch the active card background style live from the menu without closing the editor."""
        resolved_bg = normalize_bg_mode(bg_mode)
        changed = resolved_bg != self._current_bg_mode
        self._current_bg_mode = resolved_bg
        self._menu_bar.set_bg_mode_checked(resolved_bg)
        if not self._page_ready or not changed:
            return
        # Fire-and-forget JS update avoids nested QEventLoop re-entrancy inside QWebChannel slots
        script = f"window.SmartNoteApp.setBgMode({json.dumps(resolved_bg)});"
        if self._is_editing:
            script += "window.SmartNoteApp.triggerLivePreview();"
        self._view.page().runJavaScript(script)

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

    def _on_preview_requested(self, source: str, theme: str, bg_mode: str) -> None:
        self._apply_window_theme(theme)
        resolved_bg = normalize_bg_mode(bg_mode)
        if resolved_bg != self._current_bg_mode:
            self._current_bg_mode = resolved_bg
            self._menu_bar.set_bg_mode_checked(resolved_bg)
            # Defer signal emission out of the QWebChannel IPC slot to avoid re-entrant JS calls
            QTimer.singleShot(0, lambda m=resolved_bg: self.bgModeChanged.emit(m))

        eval_res = render_template(source, self._components)
        if not eval_res.ok:
            status_type = "error"
            status_text = f"⚠ {len(eval_res.errors)} Error(s)"
            error_badge = eval_res.errors[0]
        else:
            status_type = "synced"
            status_text = ""
            error_badge = ""

        payload = {
            "markdown": eval_res.rendered,
            "theme": theme,
            "bgMode": resolved_bg,
            "transparentBg": resolved_bg == "transparent",
            "statusType": status_type,
            "statusText": status_text,
            "errorBadge": error_badge,
        }
        self._view.page().runJavaScript(
            f"window.SmartNoteApp.renderPreview({json.dumps(payload)});"
        )

    def _on_js_commit(
        self, source: str, theme: str, bg_mode: str, name: str = ""
    ) -> None:
        resolved_bg = normalize_bg_mode(bg_mode)
        # Defer out of the QWebChannel IPC slot so downstream CardRenderer.render()
        # never runs a nested QEventLoop re-entrantly inside QtWebEngine's IPC dispatcher.
        QTimer.singleShot(
            0,
            lambda s=source, t=theme, bg=resolved_bg, n=name: self._finish_edit(
                source=s, theme=t, bg_mode=bg, name=n
            ),
        )

    def cancel_and_close(self) -> None:
        """Close/hide the floating editor without committing or rendering."""
        self._is_editing = False
        self._committing = False
        self.hide()

    def commit_and_close(self) -> None:
        """Pull current editor state from CodeMirror 6, emit commit, and hide window."""
        if not self._is_editing or self._committing:
            return
        state = self._run_js_json("window.SmartNoteApp.getEditorState()") or {}
        resolved_bg = normalize_bg_mode(
            state.get("bgMode"),
            state.get("transparentBg") if "bgMode" not in state else None,
        )
        self._finish_edit(
            source=str(state.get("source", "")),
            theme=str(state.get("theme", "light")),
            bg_mode=resolved_bg,
            name=str(state.get("name", "")),
        )

    def _finish_edit(
        self, *, source: str, theme: str, bg_mode: str = DEFAULT_BG_MODE, name: str = ""
    ) -> None:
        if not self._is_editing or self._committing:
            return
        self._committing = True
        self._is_editing = False
        resolved_bg = normalize_bg_mode(bg_mode)
        payload = EditorCommitPayload(
            note_id=self._active_note_id,
            name=name.strip(),
            source=source,
            theme=theme,
            bg_mode=resolved_bg,
            transparent_bg=(resolved_bg == "transparent"),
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
        if (
            self._is_editing
            and self._blur_commit_enabled
            and not self.isActiveWindow()
            and not self._committing
        ):
            self.commit_and_close()
