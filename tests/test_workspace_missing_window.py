"""A workspace whose logs are gone still opens: the rest is restored and the logs are listed as missing."""

from __future__ import annotations

import json
import shutil

import pytest

pytest.importorskip("PySide6.QtCore")
from PySide6.QtWidgets import QApplication  # noqa: E402

from can_toolbox.canlog.bitrate import Bitrate  # noqa: E402
from tests.test_logview_window import (  # noqa: E402, F401  (fixtures and helpers)
    _load,
    app,
    legacy,
    log_files,
    settings,
    wait_until,
    window,
)

pytestmark = pytest.mark.gui


def _settled(viewer):
    for _ in range(3):
        QApplication.processEvents()
        wait_until(lambda: not viewer.is_busy() and not viewer.is_decoding())


def _saved_workspace(window, log_files, tmp_path):  # noqa: F811
    """A workspace with a DBC, a filter, a plotted signal and a group, saved next to ``drive.blf``."""
    from can_toolbox.canlog.refs import SignalRef

    _load(window, log_files[0])
    window.filters.filter_input.setText("engine")
    window.filters.filter_input.returnPressed.emit()
    window.plot_signal(SignalRef(1, 0x100, "Engine", "Gear"))
    window.signals.new_group("Powertrain")
    window.bitrates = {1: Bitrate(500_000)}
    path = tmp_path / "session.cantoolbox.json"
    window.save_workspace(path)
    assert path.is_file()
    return path


def _sources(path):
    document = json.loads(path.read_text(encoding="utf-8"))
    return document["measurement"]["sources"]


def test_a_workspace_without_its_logs_opens_with_everything_else(window, log_files, tmp_path):  # noqa: F811
    saved = _saved_workspace(window, log_files, tmp_path)
    stored = _sources(saved)
    expected_dbcs = list(window.dbc_assignments)
    log_files[0].unlink()  # the log is gone

    window._reset_workspace()
    window.open_workspace(saved)
    _settled(window)

    assert window.view is None and window.model.rowCount() == 0 and window.graph._plots == []
    assert window.dbc_assignments == expected_dbcs
    assert window.filters.filter_input.text() == "engine"
    assert [entry.ref.signal for entry in window.signals.entries()] == ["Gear"]
    assert window.bitrates == {1: Bitrate(500_000)}
    assert [item.name for item in window.logs.missing] == [log_files[0].name]
    assert window.logs.missing[0].reason == "not_found" and not window.logs.entries
    assert window._workspace_path == saved and not window.is_dirty()
    assert "not found" in window.status_label.text()

    # Saving keeps the missing log exactly as it was stored.
    again = tmp_path / "again.cantoolbox.json"
    window.save_workspace(again)
    assert _sources(again) == stored


def test_a_present_log_opens_beside_a_missing_one(window, log_files, tmp_path):  # noqa: F811
    saved = _saved_workspace(window, log_files, tmp_path)
    document = json.loads(saved.read_text(encoding="utf-8"))
    ghost = dict(document["measurement"]["sources"][0], path=str(tmp_path / "ghost.blf"), enabled=False)
    document["measurement"]["sources"].append(ghost)
    saved.write_text(json.dumps(document), encoding="utf-8")

    window._reset_workspace()
    window.open_workspace(saved)
    wait_until(lambda: window.view is not None and not window.is_busy())
    _settled(window)

    assert [entry.name for entry in window.logs.entries] == [log_files[0].name]
    assert [item.name for item in window.logs.missing] == ["ghost.blf"]
    assert window.model.rowCount() > 0


def test_an_unreadable_log_is_a_missing_log_and_the_workspace_still_opens(window, log_files, tmp_path):  # noqa: F811
    saved = _saved_workspace(window, log_files, tmp_path)
    log_files[0].write_bytes(b"this is not a BLF file at all" * 50)

    window._reset_workspace()
    window.open_workspace(saved)
    wait_until(lambda: window.logs.missing and not window.is_busy())
    _settled(window)

    assert window.logs.missing[0].reason == "unreadable" and window.logs.missing[0].error
    assert window.filters.filter_input.text() == "engine"
    assert [entry.ref.signal for entry in window.signals.entries()] == ["Gear"]
    assert window._workspace_path == saved and not window.is_dirty()


def test_closing_the_workspace_forgets_the_missing_logs(window, log_files, tmp_path):  # noqa: F811
    saved = _saved_workspace(window, log_files, tmp_path)
    shutil.move(log_files[0], tmp_path / "moved.blf")
    window._reset_workspace()
    window.open_workspace(saved)
    _settled(window)
    assert window.logs.missing
    window._reset_workspace()
    assert not window.logs.missing
