"""KiCad SmartNote — Parametric engineering calculation & rich-text annotation system for KiCad 9/10."""

from __future__ import annotations

__version__ = "0.5.1"

GITHUB_REPO_URL = "https://github.com/KK0571/KiCadSmartNote"
GITHUB_RELEASES_URL = f"{GITHUB_REPO_URL}/releases"
GITHUB_LATEST_RELEASE_API = "https://api.github.com/repos/KK0571/KiCadSmartNote/releases/latest"

__all__ = [
    "GITHUB_LATEST_RELEASE_API",
    "GITHUB_RELEASES_URL",
    "GITHUB_REPO_URL",
    "__version__",
]
