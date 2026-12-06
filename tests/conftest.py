"""Pytest session bootstrap for cross-platform & headless packaging environments.

In headless Linux environments (e.g. Arch Linux chroot, Docker, CI runners without
an X11/Wayland display), Qt aborts with `SIGABRT` unless `QT_QPA_PLATFORM=offscreen`
is configured before `QApplication` is created. Setting it automatically here allows
downstream packagers to run plain `pytest` cleanly without extra environment flags.
"""

from __future__ import annotations

import os
import sys

if (
    sys.platform.startswith("linux")
    and not os.environ.get("QT_QPA_PLATFORM")
    and not os.environ.get("DISPLAY")
    and not os.environ.get("WAYLAND_DISPLAY")
):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
