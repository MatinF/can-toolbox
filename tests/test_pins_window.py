# ruff: noqa: F811  (fixtures imported from test_logview_window)
"""Pinned events: the strip above the trace, jumping to a pin, and pins surviving filters, offsets and workspaces."""

from __future__ import annotations

import json

import pytest

pytest.importorskip("PySide6.QtCore")
from PySide6.QtCore import QSettings  # noqa: E402

from can_toolbox.canlog.events import EventKey  # noqa: E402
from can_toolbox.ui.main_window import MainWindow  # noqa: E402
from tests.test_logview_window import (  # noqa: E402,F401
    _load,
    app,
    legacy,
    log_files,
    settings,
    wait_until,
    window,
)
from tests.test_measurement_window import _settled, _two_logs  # noqa: E402

pytestmark = pytest.mark.gui


def _chronological(window):
    window.filters.mode_input.setCurrentIndex(window.filters.mode_input.findData("chronological"))
    wait_until(lambda: window.filters.mode() == "chronological" and window.model.rows is not None)


def _pin(window, *positions):
    """Select the frames at ``positions`` of the chronological trace and pin them."""
    selection = window.trace.selectionModel()
    selection.clearSelection()
    for position in positions:
        index = window.model.top_index(position)
        selection.select(index, selection.SelectionFlag.Select | selection.SelectionFlag.Rows)
    window.pin_selection()


def _panel_times(window):
    model = window.pinned_panel.model
    return [model.index(row, 0).data() for row in range(model.rowCount())]


def test_pinned_frames_show_in_time_order_and_the_strip_hides_without_pins(window, log_files):
    _load(window, log_files[0])
    _chronological(window)
    assert window.pinned_panel.isHidden()
    _pin(window, 30, 5)
    assert not window.pinned_panel.isHidden()
    assert _panel_times(window) == [window.model.index(window.model.top_index(5).row(), 0).data(),
                                    window.model.index(window.model.top_index(30).row(), 0).data()]
    assert window.pinned_panel.title.text() == "Pinned (2)"
    _pin(window, 5)  # already pinned: nothing changes
    assert len(window.pins) == 2
    window.pinned_panel.unpin_all_requested.emit()
    assert window.pinned_panel.isHidden() and not window.pins


def test_choosing_a_pinned_frame_moves_cursor_1_and_selects_it_in_the_trace(window, log_files):
    _load(window, log_files[0])
    _chronological(window)
    _pin(window, 4, 20)
    expected = window.view.frames.time_ns[window.view.rows[20]] - window.view.origin_ns
    window.pinned_panel.trace.setCurrentIndex(window.pinned_panel.model.index(1, 0))
    assert window.graph.cursor_time[0] == pytest.approx(expected / 1e9)
    current = window.trace.currentIndex()
    assert window.model.locate(current)[0] == 20


def test_a_pin_the_filter_hides_says_so(window, log_files):
    _load(window, log_files[0])
    _chronological(window)
    _pin(window, 4)
    window.filters.filter_input.setText("18FF0001")  # hides Engine frames
    window.filters.filter_input.returnPressed.emit()
    wait_until(lambda: window.model.top_count() < 81)
    assert len(window.pinned_panel.model.index(0, 0).data()) > 0  # still pinned and listed
    window.pinned_panel.trace.setCurrentIndex(window.pinned_panel.model.index(0, 0))
    assert "hidden by the trace filter" in window.status_label.text()


def test_pins_follow_their_frames_through_offsets_and_unticked_sources(window, log_files, tmp_path):
    first, second = _two_logs(window, log_files, tmp_path)
    _chronological(window)
    other_position = next(position for position in range(window.model.top_count())
                          if window.view.source_of(int(window.view.rows[position])) == 1)
    _pin(window, other_position, 2)
    assert len(window.pins) == 2 and window.pinned_panel.model.rowCount() == 2
    pinned = [window.view.frames.time_ns[row] for row in window.pinned_panel.model.rows]

    window.set_source_offset(second, 250_000_000)
    _settled(window)
    shifted = {int(window.view.frames.time_ns[row]) for row in window.pinned_panel.model.rows}
    assert window.pinned_panel.model.rowCount() == 2 and int(pinned[0]) in shifted  # the first log's frame stayed
    assert any(time == int(pinned[1]) + 250_000_000 or time == int(pinned[0]) + 250_000_000 for time in shifted)

    window.set_source_enabled(second, False)
    _settled(window)
    assert window.pinned_panel.model.rowCount() == 1
    assert "1 not in this view" in window.pinned_panel.title.text()
    window.set_source_enabled(second, True)
    _settled(window)
    assert window.pinned_panel.model.rowCount() == 2
    assert "not in this view" not in window.pinned_panel.title.text()


def test_pins_are_saved_in_the_workspace_and_found_again(window, legacy, log_files, tmp_path):
    _load(window, log_files[0])
    _chronological(window)
    _pin(window, 3, 12)
    pins = list(window.pins)
    window.save_workspace(tmp_path / "pins.json")
    saved = tmp_path / "pins.cantoolbox.json"
    assert len(json.loads(saved.read_text(encoding="utf-8"))["trace"]["pins"]) == 2

    other = MainWindow(QSettings(str(tmp_path / "other.ini"), QSettings.Format.IniFormat), legacy=legacy)
    try:
        other.open_workspace(saved)
        wait_until(lambda: other.view is not None and not other.is_busy())
        wait_until(lambda: len(other.pins) == 2)
        assert [pin.time_ns for pin in other.pins] == [pin.time_ns for pin in pins]
        assert other.pinned_panel.model.rowCount() == 2 and not other.pinned_panel.isHidden()
    finally:
        other.wait_for_workers()
        other.close()
        other.deleteLater()


def test_new_workspace_unpins_everything(window, log_files):
    _load(window, log_files[0])
    _chronological(window)
    _pin(window, 3)
    window.new_workspace()
    assert not window.pins and window.pinned_panel.isHidden()


def test_the_pin_limit_is_reported(window, log_files, monkeypatch):
    from can_toolbox.ui.logview import window as window_module

    monkeypatch.setattr(window_module, "MAX_PINS", 2)
    _load(window, log_files[0])
    _chronological(window)
    _pin(window, 1, 2, 3)
    assert len(window.pins) == 2
    assert "At most 2 events" in window.status_label.text()


def test_a_pin_of_a_log_that_was_never_opened_counts_as_missing(window, log_files):
    _load(window, log_files[0])
    window.pins = [EventKey("nowhere.blf", 1, 256, 5)]
    window._refresh_pins()
    assert "1 not in this view" in window.pinned_panel.title.text() and window.pinned_panel.model.rowCount() == 0
    assert not window.pinned_panel.isHidden()
