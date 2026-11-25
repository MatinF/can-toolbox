"""Log viewer: window, dockable panels, trace model and background tasks.

``LogViewerWindow`` is imported on first use, so Qt-free helpers such as
``trace_layout`` load without PySide6.
"""

from __future__ import annotations

__all__ = ["LogViewerWindow"]


def __getattr__(name: str):
    if name == "LogViewerWindow":
        from can_toolbox.ui.logview.window import LogViewerWindow

        return LogViewerWindow
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
