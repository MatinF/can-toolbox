"""Locations of bundled resources and user configuration, frozen or from source."""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Repository root in a source checkout.
_SOURCE_ROOT = Path(__file__).resolve().parents[2]


def _is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_path(filename: str) -> Path:
    """Return a file under ``resources/`` in the PyInstaller bundle or the checkout."""
    if _is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "resources" / filename
    return _SOURCE_ROOT / "resources" / filename


def changelog_path() -> Path:
    """Use packaged release history, or the full changelog in a source checkout."""
    bundled = resource_path("CHANGELOG.md")
    if bundled.is_file():
        return bundled
    return _SOURCE_ROOT / "CHANGELOG.md"


def application_directory() -> Path:
    """Folder searched for user configuration such as ``signal_mapping.yaml``.

    The executable's folder when frozen, otherwise the current working directory.
    """
    if _is_frozen():
        return Path(sys.executable).resolve().parent
    return Path.cwd()


CACHE_DIRECTORY_ENV = "CAN_TOOLBOX_CACHE_DIR"


def cache_directory() -> Path:
    """Folder for the frame cache of opened logs (``CAN_TOOLBOX_CACHE_DIR`` overrides it)."""
    override = os.environ.get(CACHE_DIRECTORY_ENV, "").strip()
    if override:
        return Path(override)
    local = os.environ.get("LOCALAPPDATA", "").strip()
    base = Path(local) if local else Path.home() / ".cache"
    return base / "CAN Toolbox" / "cache"
