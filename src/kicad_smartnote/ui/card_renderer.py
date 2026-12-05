"""High-DPI (4x / ~384 DPI) offline transparent PNG card renderer powered by Qt WebEngine.

Renders Markdown + GFM Tables + KaTeX math using 100% local vendor assets
(`editor.html`, `cad_theme.css`, `renderer.js`, `vendor/*`) with zero CDN
dependencies, computes exact KiCad schematic scale factors matching KiCad's
native 1.27 mm (50 mil) annotation font height, and embeds SmartNote JSON
metadata inside the output PNG's `tEXt` chunk.
"""

from __future__ import annotations

import json
import logging
import math
import os
import struct
import sys
import time
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

# Disable ClearType RGB subpixel AA on transparent Chromium backing stores so
# high-DPI transparent PNG glyphs are razor-sharp grayscale AA with zero color fringe.
_existing_flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
if "--disable-lcd-text" not in _existing_flags:
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (
        f"{_existing_flags} --disable-lcd-text".strip()
    )

from PySide6.QtCore import (  # noqa: E402
    QEventLoop,
    QRect,
    QTimer,
    Qt,
    QUrl,
)
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWebEngineCore import (  # noqa: E402
    QWebEnginePage,
    QWebEngineProfile,
    QWebEngineSettings,
)
from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from kicad_smartnote.engine.evaluator import ComponentInfo, TemplateResult, render_template  # noqa: E402
from kicad_smartnote.kicad_bridge.sexpr_parser import (  # noqa: E402
    DEFAULT_BG_MODE,
    PNG_SIGNATURE,
    SMARTNOTE_PNG_KEYWORD,
    SmartNoteMeta,
    build_png_chunk,
    normalize_bg_mode,
)

def _resolve_web_assets_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        for rel in (Path("kicad_smartnote") / "ui" / "web_assets", Path("ui") / "web_assets"):
            frozen_dir = Path(sys._MEIPASS) / rel
            if frozen_dir.is_dir():
                return frozen_dir
    return Path(__file__).parent / "web_assets"


WEB_ASSETS_DIR = _resolve_web_assets_dir()
EDITOR_HTML_PATH = WEB_ASSETS_DIR / "editor.html"

# KiCad schematic (image ...) nodes default to 300 DPI at (scale 1.0)
KICAD_IMAGE_BASE_DPI = 300.0
CSS_BASE_DPI = 96.0


def compute_kicad_scale(
    *,
    dpr: float = 4.0,
    font_size_px: float = 14.0,
    target_cap_height_mm: float = 1.27,
    cap_height_ratio: float = 0.72,
) -> float:
    """Compute KiCad `(image (scale ...))` so card body text matches KiCad's 1.27mm label size."""
    css_cap_px = font_size_px * cap_height_ratio
    png_cap_px = css_cap_px * dpr
    mm_at_scale_1 = (png_cap_px / KICAD_IMAGE_BASE_DPI) * 25.4
    return target_cap_height_mm / mm_at_scale_1


def compute_physical_size_mm(
    width_px: int,
    height_px: int,
    kicad_scale: float,
) -> tuple[float, float]:
    """Return `(width_mm, height_mm)` of an image rendered in KiCad at `kicad_scale`."""
    factor = (25.4 / KICAD_IMAGE_BASE_DPI) * kicad_scale
    return width_px * factor, height_px * factor


@dataclass(frozen=True)
class RenderedCard:
    """Output of the offscreen 4x transparent PNG card renderer."""

    png_bytes: bytes
    width_px: int
    height_px: int
    css_width: int
    css_height: int
    dpr: float
    dpi: int
    kicad_scale: float
    width_mm: float
    height_mm: float
    render_time_ms: float


LOG = logging.getLogger("kicad_smartnote")


def _image_has_visible_pixels(image: QImage) -> bool:
    """Fast check whether a grabbed QImage contains any non-transparent pixels."""
    if image.isNull() or image.width() <= 0 or image.height() <= 0:
        return False
    rgba = (
        image
        if image.format() == QImage.Format.Format_RGBA8888
        else image.convertToFormat(QImage.Format.Format_RGBA8888)
    )
    buf = rgba.constBits()
    mv = memoryview(buf).cast("B")
    try:
        # Fast coarse stride check first (<0.1 ms on normal non-blank cards)
        if any(mv[3::64]):
            return True
        return any(mv[3::4])
    finally:
        mv.release()


def _image_covers_card_quadrants(image: QImage) -> bool:
    """Verify all 9 interior grid points (3x3) of a solid/translucent card are painted.

    Catches Chromium offscreen compositor partial-tile frames (e.g., only top-left 1/4
    or a single center strip painted while remaining tiles are still transparent).
    """
    w, h = image.width(), image.height()
    if image.isNull() or w < 16 or h < 16:
        return False
    for yf in (0.15, 0.50, 0.85):
        y = max(0, min(h - 1, int(h * yf)))
        for xf in (0.15, 0.50, 0.85):
            x = max(0, min(w - 1, int(w * xf)))
            if image.pixelColor(x, y).alpha() == 0:
                return False
    return True


def _encode_qimage_png_fast(
    image: QImage,
    meta: SmartNoteMeta | None = None,
) -> bytes:
    """Fast lossless RGBA PNG encoder using C-speed zlib(level=1), optionally injecting SmartNote tEXt."""
    rgba_img = (
        image
        if image.format() == QImage.Format.Format_RGBA8888
        else image.convertToFormat(QImage.Format.Format_RGBA8888)
    )
    w, h = rgba_img.width(), rgba_img.height()
    row_bytes = w * 4
    bpl = rgba_img.bytesPerLine()
    raw_buf = bytes(rgba_img.constBits())

    if bpl == row_bytes:
        scanlines = b"\x00" + b"\x00".join(
            raw_buf[i : i + row_bytes] for i in range(0, h * row_bytes, row_bytes)
        )
    else:
        scanlines = b"".join(
            b"\x00" + raw_buf[y * bpl : y * bpl + row_bytes] for y in range(h)
        )

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    idat = zlib.compress(scanlines, level=1)

    parts = [
        PNG_SIGNATURE,
        build_png_chunk(b"IHDR", ihdr),
        build_png_chunk(b"IDAT", idat),
    ]
    if meta is not None:
        payload_json = json.dumps(
            meta.to_dict(), ensure_ascii=True, separators=(",", ":")
        ).encode("ascii")
        parts.append(
            build_png_chunk(
                b"tEXt", SMARTNOTE_PNG_KEYWORD.encode("latin-1") + b"\x00" + payload_json
            )
        )
    parts.append(build_png_chunk(b"IEND", b""))
    return b"".join(parts)


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


class CardRenderer:
    """Persistent offscreen QWebEngineView renderer for fast (<150ms) 4x transparent PNG export.

    Uses a frameless non-activating Tool window positioned far off-screen with
    compensating Chromium zoom (`target_dpr / screen_dpr`) so physical output
    resolution is strictly `target_dpr` (4x / 384 DPI) across all Windows display
    scaling settings (100%, 125%, 150%, 200%) without per-render viewport churn.
    """

    def __init__(self, html_path: Path | None = None, dpr: float = 4.0) -> None:
        self._app = _ensure_qapp()
        self._html_path = html_path or EDITOR_HTML_PATH
        if not self._html_path.is_file():
            raise FileNotFoundError(f"Offline editor.html not found: {self._html_path}")

        self._default_dpr = float(dpr)
        self._current_dpr: float | None = None
        self._pending_js_callbacks: set[Any] = set()
        self._rendering: bool = False
        self._view = QWebEngineView()
        # Use a dedicated off-the-record profile so Chromium's per-origin HostZoomMap
        # is completely isolated from FloatingEditorWindow (which loads the same file://
        # editor.html and may be zoomed by the user via Ctrl+Wheel / Ctrl+±).
        self._profile = QWebEngineProfile()
        self._page = QWebEnginePage(self._profile, self._view)
        self._view.setPage(self._page)

        self._view.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self._view.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self._view.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._view.setStyleSheet("background: transparent;")

        page = self._page
        page.setBackgroundColor(QColor(0, 0, 0, 0))

        settings = page.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.ShowScrollBars, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)

        # Position far off-screen so Chromium composites live GPU frames invisibly
        self._view.move(-20_000, -20_000)
        self._view.resize(1600, 1200)
        self._view.show()

        self._load_page()
        # Pre-allocate the full standard height (1200 CSS px) at startup so the first
        # real render never triggers an offscreen QWebEngineView resize mid-capture.
        self._configure_zoom_canvas(self._default_dpr, min_css_w=720, min_css_h=1200)

    def _load_page(self) -> None:
        loop = QEventLoop()
        load_ok = [False]

        def _on_loaded(ok: bool) -> None:
            load_ok[0] = ok
            loop.quit()

        self._view.loadFinished.connect(_on_loaded)
        self._view.load(QUrl.fromLocalFile(str(self._html_path.resolve())))

        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(10_000)
        loop.exec()
        timer.stop()

        if not load_ok[0]:
            raise RuntimeError(f"Failed to load offline renderer page: {self._html_path}")

        self._run_js("window.SmartNoteApp.setMode('render');")
        self._wait_fonts_ready()

    def _configure_zoom_canvas(
        self, target_dpr: float, min_css_w: int, min_css_h: int
    ) -> tuple[float, bool]:
        """Keep Chromium zoom fixed at `target_dpr / screen_dpr` and ensure canvas fits the card."""
        screen_dpr = max(1.0, float(self._view.devicePixelRatioF()))
        effective_zoom = target_dpr / screen_dpr
        changed = False
        if (
            self._current_dpr != target_dpr
            or abs(float(self._view.zoomFactor()) - effective_zoom) > 1e-3
        ):
            self._view.setZoomFactor(effective_zoom)
            self._current_dpr = target_dpr
            changed = True

        need_w = int(math.ceil(min_css_w * effective_zoom))
        need_h = int(math.ceil(min_css_h * effective_zoom))
        if self._view.width() < need_w or self._view.height() < need_h:
            self._view.resize(max(self._view.width(), need_w), max(self._view.height(), need_h))
            changed = True
        return effective_zoom, changed

    def _run_js(self, script: str, timeout_ms: int = 5000) -> Any:
        loop = QEventLoop()
        result: list[Any] = [None]
        done = [False]

        def _cb(value: Any) -> None:
            result[0] = value
            done[0] = True
            self._pending_js_callbacks.discard(_cb)
            if loop.isRunning():
                loop.quit()

        # Keep a strong reference until invoked to prevent PySide6 callback GC
        self._pending_js_callbacks.add(_cb)
        self._view.page().runJavaScript(script, _cb)

        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(timeout_ms)
        if not done[0]:
            loop.exec()
        timer.stop()
        return result[0]

    def _run_js_json(self, expr: str, timeout_ms: int = 5000) -> Any:
        """Evaluate a JS expression and safely marshal structured results back via JSON."""
        raw = self._run_js(f"JSON.stringify({expr})", timeout_ms=timeout_ms)
        if isinstance(raw, str) and raw:
            return json.loads(raw)
        return None

    def _wait_fonts_ready(self) -> None:
        deadline = time.perf_counter() + 2.0
        while time.perf_counter() < deadline:
            ready = self._run_js("(!document.fonts || document.fonts.status === 'loaded')")
            if ready:
                break
            self._wait_ms(15)

    def _wait_ms(self, ms: int) -> None:
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def _trigger_paint_fence(self) -> None:
        self._run_js(
            """(() => {
                window.__snPainted = false;
                requestAnimationFrame(() => requestAnimationFrame(() => {
                    window.__snPainted = true;
                }));
            })()"""
        )

    def _wait_painted(self, timeout_ms: int = 600, settle_ms: int = 18) -> None:
        """Wait for Chromium's 2x requestAnimationFrame paint fence + compositor commit."""
        deadline = time.perf_counter() + (timeout_ms / 1000.0)
        while time.perf_counter() < deadline:
            if self._run_js("window.__snPainted === true"):
                break
            self._wait_ms(4)
        # Allow compositor swap to commit the painted Chromium texture to Qt
        self._wait_ms(settle_ms)
        self._app.processEvents()

    def verify_offline_assets(self) -> dict[str, Any]:
        """Verify Marked, KaTeX, and CodeMirror 6 loaded cleanly from local disk."""
        info = self._run_js_json("window.SmartNoteApp.measureCard()")
        return dict(info or {})

    def render(
        self,
        markdown: str,
        *,
        theme: str = "light",
        bg_mode: str | None = None,
        transparent_bg: bool | None = None,
        status_type: str = "synced",
        status_text: str = "",
        error_badge: str = "",
        dpr: float | None = None,
        max_width_px: int = 680,
        target_cap_height_mm: float = 1.27,
        meta: SmartNoteMeta | None = None,
    ) -> RenderedCard:
        """Render evaluated Markdown + KaTeX into a crisp 4x transparent PNG."""
        resolved_bg = normalize_bg_mode(bg_mode, transparent_bg)
        # Guard against re-entrant render calls triggered from nested QEventLoops
        wait_deadline = time.perf_counter() + 3.0
        while self._rendering and time.perf_counter() < wait_deadline:
            self._wait_ms(10)

        self._rendering = True
        try:
            return self._render_impl(
                markdown=markdown,
                theme=theme,
                bg_mode=resolved_bg,
                status_type=status_type,
                status_text=status_text,
                error_badge=error_badge,
                dpr=dpr,
                max_width_px=max_width_px,
                target_cap_height_mm=target_cap_height_mm,
                meta=meta,
            )
        finally:
            self._rendering = False

    def _render_impl(
        self,
        *,
        markdown: str,
        theme: str,
        bg_mode: str,
        status_type: str,
        status_text: str,
        error_badge: str,
        dpr: float | None,
        max_width_px: int,
        target_cap_height_mm: float,
        meta: SmartNoteMeta | None,
    ) -> RenderedCard:
        t0 = time.perf_counter()
        scale_dpr = float(dpr if dpr is not None else self._default_dpr)
        expect_content = bool(markdown.strip())
        effective_zoom, zoom_changed = self._configure_zoom_canvas(
            scale_dpr, min_css_w=max_width_px + 40, min_css_h=1200
        )
        if zoom_changed:
            self._wait_ms(25)
            self._app.processEvents()

        payload = {
            "markdown": markdown,
            "theme": theme,
            "bgMode": bg_mode,
            "transparentBg": bg_mode == "transparent",
            "statusType": status_type,
            "statusText": status_text,
            "errorBadge": error_badge,
            "maxWidthPx": max_width_px,
        }
        render_script = f"""(() => {{
            const d = window.SmartNoteApp.renderCard({json.dumps(payload)});
            window.__snPainted = false;
            requestAnimationFrame(() => requestAnimationFrame(() => {{
                window.__snPainted = true;
            }}));
            return d;
        }})()"""

        def _dims_valid(dims: Any) -> bool:
            if not isinstance(dims, dict):
                return False
            if dims.get("width", 0) <= 10 or dims.get("height", 0) <= 10:
                return False
            if expect_content and not dims.get("hasContent", True):
                return False
            return True

        stage_dims = self._run_js_json(render_script)

        # Retry renderCard() if the first call timed out or DOM body was empty
        for _ in range(2):
            if _dims_valid(stage_dims):
                break
            self._wait_ms(20)
            stage_dims = self._run_js_json(render_script)

        # Last-resort recovery if Chromium's offscreen process was throttled or recycled
        if not _dims_valid(stage_dims):
            self._load_page()
            self._current_dpr = None
            effective_zoom, _ = self._configure_zoom_canvas(
                scale_dpr, min_css_w=max_width_px + 40, min_css_h=1200
            )
            stage_dims = self._run_js_json(render_script)

        if not _dims_valid(stage_dims):
            raise RuntimeError("CardRenderer failed to measure rendered DOM card bounds")

        css_w = max(1, int(math.ceil(float(stage_dims["width"]))))
        css_h = max(1, int(math.ceil(float(stage_dims["height"]))))

        # Expand canvas only if a very tall card exceeds current offscreen buffer height
        effective_zoom, resized = self._configure_zoom_canvas(
            scale_dpr, min_css_w=css_w + 16, min_css_h=css_h + 16
        )
        if resized:
            self._trigger_paint_fence()
        self._wait_painted(settle_ms=50 if (zoom_changed or resized) else 22)

        logical_w = max(1, int(math.ceil(css_w * effective_zoom)))
        logical_h = max(1, int(math.ceil(css_h * effective_zoom)))
        target_w = max(1, int(round(css_w * scale_dpr)))
        target_h = max(1, int(round(css_h * scale_dpr)))

        def _grab_card() -> QImage:
            pix = self._view.grab(QRect(0, 0, logical_w, logical_h))
            img: QImage = pix.toImage()
            if img.width() > target_w or img.height() > target_h:
                img = img.copy(0, 0, min(target_w, img.width()), min(target_h, img.height()))
            return img

        def _frame_complete(img: QImage) -> bool:
            if not expect_content:
                return True
            if bg_mode in ("solid", "translucent"):
                return _image_covers_card_quadrants(img)
            return _image_has_visible_pixels(img)

        image = _grab_card()

        # Guard against Chromium offscreen compositor returning blank or partial-tile frames
        if not _frame_complete(image):
            LOG.warning(
                "CardRenderer grabbed incomplete frame (%dx%d bg=%s); retrying compositor sync",
                image.width(),
                image.height(),
                bg_mode,
            )
            for retry_ms in (35, 65, 100, 150, 220):
                self._view.update()
                self._trigger_paint_fence()
                self._wait_painted(timeout_ms=600, settle_ms=retry_ms)
                image = _grab_card()
                if _frame_complete(image):
                    break

        if not _frame_complete(image):
            LOG.warning(
                "CardRenderer frame still incomplete after retries (%dx%d bg=%s); reloading page",
                image.width(),
                image.height(),
                bg_mode,
            )
            # Full offscreen page reload recovery if Chromium backing store was lost
            self._load_page()
            self._current_dpr = None
            effective_zoom, _ = self._configure_zoom_canvas(
                scale_dpr, min_css_w=css_w + 16, min_css_h=css_h + 16
            )
            self._wait_ms(30)
            self._run_js_json(render_script)
            self._wait_painted(timeout_ms=800, settle_ms=80)
            image = _grab_card()

        png_bytes = _encode_qimage_png_fast(image, meta=meta)

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        kicad_scale = compute_kicad_scale(
            dpr=scale_dpr,
            font_size_px=14.0,
            target_cap_height_mm=target_cap_height_mm,
        )
        width_mm, height_mm = compute_physical_size_mm(image.width(), image.height(), kicad_scale)

        return RenderedCard(
            png_bytes=png_bytes,
            width_px=image.width(),
            height_px=image.height(),
            css_width=css_w,
            css_height=css_h,
            dpr=scale_dpr,
            dpi=int(round(CSS_BASE_DPI * scale_dpr)),
            kicad_scale=kicad_scale,
            width_mm=width_mm,
            height_mm=height_mm,
            render_time_ms=elapsed_ms,
        )

    def render_smartnote(
        self,
        source: str,
        components: Mapping[str, ComponentInfo],
        *,
        note_id: str = "",
        name: str = "",
        theme: str = "light",
        bg_mode: str | None = None,
        transparent_bg: bool | None = None,
        dpr: float | None = None,
        max_width_px: int = 680,
        show_status: bool = True,
        changed_refs: list[str] | None = None,
    ) -> tuple[RenderedCard, SmartNoteMeta, TemplateResult]:
        """Full Phase 1 + Phase 2 pipeline: evaluate expressions -> render 4x PNG -> embed tEXt meta."""
        eval_res = render_template(source, components)
        scale_dpr = float(dpr if dpr is not None else self._default_dpr)
        resolved_bg = normalize_bg_mode(bg_mode, transparent_bg)

        if not eval_res.ok:
            status_type = "error"
            status_text = f"⚠ {len(eval_res.errors)} Error(s)" if show_status else ""
            error_badge = eval_res.errors[0]
            meta_status = "error"
        elif changed_refs:
            status_type = "stale"
            status_text = f"⚠ {', '.join(changed_refs)} Changed" if show_status else ""
            error_badge = ""
            meta_status = "stale"
        else:
            status_type = "synced"
            status_text = ""
            error_badge = ""
            meta_status = "synced"

        meta = SmartNoteMeta(
            note_id=note_id,
            name=name.strip(),
            source=source,
            theme=theme,
            bg_mode=resolved_bg,
            dpi=int(round(CSS_BASE_DPI * scale_dpr)),
            referenced_refs=list(eval_res.referenced_refs),
            last_values={
                ref: components[ref].value
                for ref in eval_res.referenced_refs
                if ref in components
            },
            status=meta_status,
            errors=list(eval_res.errors),
        )

        rendered = self.render(
            eval_res.rendered,
            theme=theme,
            bg_mode=resolved_bg,
            status_type=status_type,
            status_text=status_text,
            error_badge=error_badge,
            dpr=scale_dpr,
            max_width_px=max_width_px,
            meta=meta,
        )
        return rendered, meta, eval_res

    def close(self) -> None:
        """Release the offscreen QWebEngineView and its isolated profile cleanly."""
        self._view.close()
        if getattr(self, "_page", None) is not None:
            self._page.deleteLater()
            self._page = None
        self._view.deleteLater()
        self._app.processEvents()
        if getattr(self, "_profile", None) is not None:
            self._profile.deleteLater()
            self._profile = None
            self._app.processEvents()
