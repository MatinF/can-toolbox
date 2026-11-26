# ruff: noqa: F811  (fixtures imported from test_logview_window)
"""The Channels tab of Statistics: counts, rates and the estimated bus load per channel."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402

from can_toolbox.canlog.bitrate import Bitrate  # noqa: E402
from can_toolbox.canlog.busstats import channel_statistics  # noqa: E402
from tests.test_logview_window import (  # noqa: E402, F401  (fixtures)
    _load,
    app,
    legacy,
    log_files,
    settings,
    wait_until,
    window,
)

pytestmark = pytest.mark.gui

COLUMNS = ("Chn", "Frames", "Frames/s avg", "Frames/s max (1 s)", "Errors", "Remote", "CAN FD", "BRS", "First (s)",
           "Last (s)", "Bitrate", "Bus load avg %", "Bus load max % (1 s)")


def _show_channels(window) -> None:
    window.open_panel(window.statistics_dock)
    window.statistics_tabs.setCurrentWidget(window.channel_panel)
    wait_until(lambda: window.channel_statistics.rowCount() > 0 and window.channel_worker is not None
               and not window.channel_worker.isRunning())


def _cell(window, row: int, column: str):
    item = window.channel_statistics.item(row, COLUMNS.index(column))
    return item.data(Qt.ItemDataRole.DisplayRole) if item.data(Qt.ItemDataRole.DisplayRole) is not None else ""


def _rows(window) -> list[tuple]:
    table = window.channel_statistics
    return [tuple(table.item(row, column).text() for column in range(table.columnCount()))
            for row in range(table.rowCount())]


def test_the_tab_shows_what_the_engine_counts(window, log_files):
    _load(window, log_files[0])
    window.set_bitrates({1: Bitrate(500_000), 2: Bitrate(250_000)})
    _show_channels(window)
    expected = channel_statistics(window.view, window.effective_bitrates())
    table = window.channel_statistics
    assert table.rowCount() == len(expected) >= 2
    for row, stats in enumerate(expected):
        assert _cell(window, row, "Chn") == stats.channel
        assert _cell(window, row, "Frames") == stats.frames
        assert _cell(window, row, "Errors") == stats.error_frames
        assert _cell(window, row, "Frames/s max (1 s)") == stats.rate_max
        assert _cell(window, row, "Bus load avg %") == pytest.approx(stats.load_avg, abs=1e-3)
        assert _cell(window, row, "Bus load max % (1 s)") == pytest.approx(stats.load_max, abs=1e-3)
    assert _cell(window, 0, "Bitrate") == "500 kbit/s"
    assert window.statistics_tabs.tabText(0) == "Messages" and window.statistics_tabs.tabText(1) == "Channels"


def test_a_channel_without_a_bitrate_has_an_empty_load_and_a_tooltip(window, log_files):
    _load(window, log_files[0])
    _show_channels(window)
    table = window.channel_statistics
    for row in range(table.rowCount()):
        for column in ("Bus load avg %", "Bus load max % (1 s)"):
            item = table.item(row, COLUMNS.index(column))
            assert item.text() == "" and item.toolTip() == "no bitrate"
    header = table.horizontalHeaderItem(COLUMNS.index("Bus load avg %"))
    assert header.toolTip().startswith("Estimated:")


def test_typing_a_bitrate_updates_the_load(window, log_files):
    _load(window, log_files[0])
    _show_channels(window)
    assert _rows(window)[0][COLUMNS.index("Bus load avg %")] == ""
    window.set_bitrates({1: Bitrate(500_000)})
    wait_until(lambda: window.channel_worker is not None and not window.channel_worker.isRunning()
               and _rows(window)[0][COLUMNS.index("Bus load avg %")] != "")
    assert float(_rows(window)[0][COLUMNS.index("Bus load avg %")]) > 0


def test_the_trace_filter_does_not_change_the_channels_tab(window, log_files):
    _load(window, log_files[0])
    window.set_bitrates({1: Bitrate(500_000)})
    _show_channels(window)
    before = _rows(window)
    window.filters.filter_input.setText("100")
    window.filters.filter_input.returnPressed.emit()
    wait_until(lambda: not window.is_busy())
    assert window.model.rowCount() != 0 and not window._channels_dirty
    assert _rows(window) == before


def test_the_tab_is_not_computed_while_it_is_hidden(window, log_files):
    _load(window, log_files[0])
    window.open_panel(window.statistics_dock)
    window.statistics_tabs.setCurrentWidget(window.statistics)
    window.set_bitrates({1: Bitrate(500_000)})
    assert window.channel_statistics.rowCount() == 0 and window._channels_dirty
    window.statistics_tabs.setCurrentWidget(window.channel_panel)
    wait_until(lambda: window.channel_statistics.rowCount() > 0)


def test_the_bitrates_button_opens_the_dialog(window, log_files, monkeypatch):
    _load(window, log_files[0])
    opened = []
    monkeypatch.setattr(type(window), "edit_bitrates", lambda self: opened.append(True))
    window.channel_panel.bitrates_button.click()
    assert opened == [True]


def test_both_themes_render_the_tab(app, window, log_files, tmp_path):
    from can_toolbox.ui import theme as app_theme

    _load(window, log_files[0])
    window.set_bitrates({1: Bitrate(500_000, 2_000_000), 2: Bitrate(250_000)})
    _show_channels(window)
    window.resize(1300, 700)
    for mode in ("light", "dark"):
        app_theme.manager.apply(app, mode)
        for _ in range(20):
            app.processEvents()
        image = window.statistics_dock.grab()
        assert not image.isNull()
        image.save(str(tmp_path / f"channels_{mode}.png"))
    app_theme.manager.apply(app, "light")


def test_the_dbc_bitrate_feeds_the_load(app, settings, legacy, tmp_path, log_files):
    from tests.test_bitrate_window import _close, _window

    viewer = _window(app, settings, legacy, tmp_path, log_files)
    try:
        _show_channels(viewer)
        assert _rows(viewer)[0][COLUMNS.index("Bitrate")] == "500 / 2000 kbit/s"
        assert _cell(viewer, 0, "Bus load avg %") != ""
    finally:
        _close(app, viewer)
