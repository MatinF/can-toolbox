"""The exe build must carry what python-can loads by name at run time."""

from __future__ import annotations

import importlib.util
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "build.py"
_spec = importlib.util.spec_from_file_location("build_script", _SCRIPT)
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)


def test_the_capture_interfaces_are_hidden_imports():
    assert {"can.interfaces.vector", "can.interfaces.pcan", "can.interfaces.virtual"} <= set(build._HIDDEN_IMPORTS)
    assert {"can.interfaces.vector", "can.interfaces.pcan"} <= set(build._COLLECTED_SUBMODULES)


def test_every_interface_the_app_can_open_is_named():
    from can_toolbox.canlog.live import INTERFACES

    assert all(f"can.interfaces.{name}" in build._HIDDEN_IMPORTS for name in INTERFACES)
