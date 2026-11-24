"""CANoe-style graph behaviour on long logs: stable lanes, bounded views, cursor shortcuts."""
# ruff: noqa: F811 - the window fixtures are imported from test_logview_window and requested by name

from __future__ import annotations

import pytest

pytest.importorskip("PySide6.QtCore")
import can  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from can_toolbox.canlog.refs import SignalRef  # noqa: E402
from tests.test_logview_window import (  # noqa: E402, F401 - fixtures
    _DBC,
    _load,
    app,
    legacy,
    settings,
    wait_until,
)

pytestmark = pytest.mark.gui

RPM = SignalRef(1, 0x100, "Engine", "Rpm")
GEAR = SignalRef(1, 0x100, "Engine", "Gear")


@pytest.fixture
def long_log(tmp_path):
    """1500 s of Engine frames, one every 0.5 s, on channel 1."""
    dbc = tmp_path / "engine.dbc"
    dbc.write_text(_DBC, encoding="ascii")
    blf = tmp_path / "long.blf"
    with can.BLFWriter(blf) as writer:
        for index in range(3001):
            writer.on_message_received(can.Message(
                timestamp=1_700_000_000 + index * 0.5, arbitration_id=0x100, is_extended_id=False,
                data=bytes([index % 256, 0x1F, index % 2, 0, 0, 0, 0, 0]), channel=0,
            ))
    return blf, dbc


@pytest.fixture
def window(app, settings, legacy, long_log):
    import json

    from can_toolbox.ui.main_window import MainWindow

    settings.setValue("logview/dbc_assignments", json.dumps([[str(long_log[1]), 0]]))
    viewer = MainWindow(settings, legacy=legacy)
    viewer.resize(1200, 800)
    viewer.show()
    _load(viewer, long_log[0])
    yield viewer
    viewer.wait_for_workers()
    viewer.close()
    viewer.deleteLater()
    app.processEvents()


def _plot(window, *refs):
    for ref in refs:
        window.plot_signal(ref)
    wait_until(lambda: not window.is_decoding())
    QApplication.processEvents()


def test_a_long_log_opens_on_its_last_50_seconds_with_cursor_1_at_the_end(window):
    graph = window.graph
    low, high = graph.x_range()
    assert low == pytest.approx(1450.0) and 1500.0 < high < 1500.0 + 25
    assert graph.cursor_time[0] == pytest.approx(1500.0)
    _plot(window, RPM)
    assert graph.x_range() == (low, high)  # the first lane opens where the view already is
    assert graph.time_scrollbar.isVisible()
    assert graph.time_scrollbar.value() == round(low * 1000)


def test_adding_hiding_and_removing_signals_keeps_lanes_range_and_cursors(window, monkeypatch):
    from can_toolbox.canlog import signals as signals_module

    decoded = []
    series = signals_module.SignalSource.series
    monkeypatch.setattr(signals_module.SignalSource, "series",
                        lambda self, ref: decoded.append(ref) or series(self, ref))
    graph = window.graph
    _plot(window, RPM)
    graph.set_x_range(700.0, 760.0)
    graph.set_cursor(730.0)
    rpm_plot = graph._plots[0]

    _plot(window, GEAR)
    assert graph._plots[0] is rpm_plot and len(graph._plots) == 2
    assert graph.x_range() == pytest.approx((700.0, 760.0)) and graph.cursor_time[0] == 730.0

    entry = window.signals.entry_for(RPM)
    window.signals.set_visible(entry, False)
    QApplication.processEvents()
    gear_plot = graph._plots[0]
    assert len(graph._plots) == 1 and graph.x_range() == pytest.approx((700.0, 760.0))
    window.signals.set_visible(entry, True)
    QApplication.processEvents()
    assert graph._plots[1] is gear_plot and graph.x_range() == pytest.approx((700.0, 760.0))

    window.signals.remove([window.signals.entry_for(GEAR)])
    QApplication.processEvents()
    assert len(graph._plots) == 1 and graph.x_range() == pytest.approx((700.0, 760.0))
    # Ticking a row again draws it from what was decoded: one decode per signal.
    assert sorted(ref.signal for ref in decoded) == ["Gear", "Rpm"]


def test_every_listed_signal_is_decoded_even_when_unticked(window):
    _plot(window, RPM)
    window.signals.set_visible(window.signals.entry_for(RPM), False)
    window.reload_log(window.logs.active)
    wait_until(lambda: not window.is_busy() and not window.is_decoding())
    assert RPM in window.logs.active.series and not window.graph._plots


def test_plotting_never_decodes_on_the_gui_thread(window, monkeypatch):
    import threading

    from can_toolbox.canlog import signals as signals_module

    threads = []
    series = signals_module.SignalSource.series
    monkeypatch.setattr(signals_module.SignalSource, "series",
                        lambda self, ref: threads.append(threading.current_thread()) or series(self, ref))
    window.plot_signal(RPM)
    assert window.signals.entry_for(RPM) is not None  # the row is there before its lane
    wait_until(lambda: not window.is_decoding() and window.graph._plots)
    assert threads and threading.main_thread() not in threads


def test_the_time_axis_never_auto_ranges_after_loading(window):
    graph = window.graph
    _plot(window, RPM, GEAR)
    changes = []
    graph._plots[0].sigXRangeChanged.connect(lambda *_args: changes.append(1))
    for _ in range(20):
        QApplication.processEvents()
    assert not changes
    for plot in graph._plots:
        assert not plot.vb.autoRangeEnabled()[0]


def test_fit_and_zoom_out_stop_at_the_fit_limit_around_the_view(window):
    graph = window.graph
    _plot(window, RPM)
    graph.set_x_range(300.0, 310.0)
    window.fit_x_action.trigger()
    low, high = graph.x_range()
    pad = 0.02 * 1000
    assert high - low == pytest.approx(1000 + 2 * pad)
    assert low == pytest.approx(-pad)  # centred on 305 s, pushed inside the log
    graph.set_x_range(1400.0, 1410.0)
    window.fit_action.trigger()
    low, high = graph.x_range()
    assert high == pytest.approx(1500 + pad) and high - low == pytest.approx(1000 + 2 * pad)
    # Zooming out (wheel or button) never shows more than the limit either.
    for _ in range(10):
        window.zoom_out_action.trigger()
    low, high = graph.x_range()
    assert high - low <= 1000 + 2 * pad + 1e-6
    assert graph._plots[0].vb.state["limits"]["xRange"][1] == pytest.approx(1000 + 2 * pad)


def test_the_scroll_bar_moves_the_view_along_the_log(window):
    graph = window.graph
    _plot(window, RPM)
    graph.set_x_range(100.0, 150.0)
    bar = graph.time_scrollbar
    assert bar.value() == 100_000 and bar.pageStep() == 50_000
    bar.setValue(600_000)
    assert graph.x_range() == pytest.approx((600.0, 650.0))


def test_shortcuts_switch_between_one_two_and_no_cursor(window):
    graph = window.graph
    assert window.cursor_mode_one_action.shortcut().toString() == "Ctrl+."
    assert window.cursor_mode_two_action.shortcut().toString() == "Ctrl+,"
    assert graph.cursor_mode() == "one"
    window.cursor_mode_two_action.trigger()
    assert graph.cursor_mode() == "two" and window.cursor2_action.isChecked() and graph.measuring
    window.cursor_mode_one_action.trigger()
    assert graph.cursor_mode() == "one" and not window.cursor2_action.isChecked()
    window.cursor_mode_one_action.trigger()
    assert graph.cursor_mode() == "none"
    assert not window.cursor1_action.isChecked() and not window.cursor2_action.isChecked()
    window.cursor_mode_two_action.trigger()
    window.cursor_mode_two_action.trigger()
    assert graph.cursor_mode() == "none"
    # Cursor 2 alone is no shortcut mode: Ctrl+, brings both, it does not hide them.
    window.cursor2_action.setChecked(True)
    assert graph.cursor_mode() == "second"
    window.cursor_mode_two_action.trigger()
    assert graph.cursor_mode() == "two" and window.cursor1_action.isChecked()


def test_graph_settings_change_the_initial_window_and_fit_limit(window, settings, long_log):
    from can_toolbox.ui.settings_dialog import SettingsDialog, fit_limit_s, initial_window_s

    assert initial_window_s(settings) == 50 and fit_limit_s(settings) == 1000
    dialog = SettingsDialog(window, window._binder, gui_language="en", report_language="gui", mode="system",
                            matlab="", initial_window=20, fit_limit=300)
    try:
        assert dialog.values()["initial_window"] == "20" and dialog.values()["fit_limit"] == "300"
    finally:
        dialog.deleteLater()
    settings.setValue("graph/initial_window_s", 20)
    settings.setValue("graph/fit_limit_s", 300)
    window.apply_graph_settings()
    window.fit_x_action.trigger()
    low, high = window.graph.x_range()
    assert high - low == pytest.approx(300 + 2 * 6)
    window.close_logs(list(window.logs))
    _load(window, long_log[0])
    low, _high = window.graph.x_range()
    assert low == pytest.approx(1480.0)


def test_switching_logs_brings_back_each_log_view(window, long_log, tmp_path):
    second = tmp_path / "second.blf"
    second.write_bytes(long_log[0].read_bytes())
    graph = window.graph
    graph.set_x_range(200.0, 260.0)
    graph.set_cursor(230.0)
    first = window.logs.active
    window.open_log(str(second))
    wait_until(lambda: not window.is_busy() and len(window.logs) == 2)
    assert graph.x_range()[0] == pytest.approx(1450.0)
    window.logs.set_active(first)
    assert graph.x_range() == pytest.approx((200.0, 260.0)) and graph.cursor_time[0] == 230.0


def test_reloading_the_log_on_screen_keeps_its_view_and_cursors(window):
    graph = window.graph
    _plot(window, RPM)
    graph.set_x_range(500.0, 560.0)
    graph.set_cursor(530.0)
    window.reload_log(window.logs.active)
    wait_until(lambda: not window.is_busy() and not window.is_decoding() and graph._plots)
    assert graph.x_range() == pytest.approx((500.0, 560.0)) and graph.cursor_time[0] == 530.0


def test_reloading_another_log_leaves_the_view_of_the_one_on_screen(window, long_log, tmp_path):
    second = tmp_path / "second.blf"
    second.write_bytes(long_log[0].read_bytes())
    graph = window.graph
    window.open_log(str(second))
    wait_until(lambda: not window.is_busy() and len(window.logs) == 2)
    graph.set_x_range(300.0, 340.0)
    graph.set_cursor(320.0)
    window.reload_log(window.logs.entries[0])
    wait_until(lambda: not window.is_busy())
    assert window.logs.active.name == "second.blf"
    assert graph.x_range() == pytest.approx((300.0, 340.0)) and graph.cursor_time[0] == 320.0


def test_a_signal_that_fails_to_decode_is_reported_once(window, monkeypatch):
    from can_toolbox.canlog import signals as signals_module

    calls = []

    def broken(self, ref):
        calls.append(ref)
        raise RuntimeError("bad layout")

    monkeypatch.setattr(signals_module.SignalSource, "series", broken)
    window.plot_signal(RPM)
    wait_until(lambda: not window.is_decoding())
    for _ in range(20):
        QApplication.processEvents()
    assert calls == [RPM] and not window.is_decoding()
    assert "bad layout" in window.status_label.text() and not window.graph._plots


def test_closing_waits_for_a_running_decode(window, monkeypatch):
    import time

    from can_toolbox.canlog import signals as signals_module

    series = signals_module.SignalSource.series
    monkeypatch.setattr(signals_module.SignalSource, "series",
                        lambda self, ref: time.sleep(0.5) or series(self, ref))
    window.plot_signal(RPM)
    window.close()
    assert window.decode_worker.isFinished()


def test_a_fit_limit_below_the_initial_window_still_opens_at_the_end(window, settings, long_log):
    settings.setValue("graph/fit_limit_s", 10)
    window.close_logs(list(window.logs))
    _load(window, long_log[0])
    low, high = window.graph.x_range()
    assert low <= window.graph.cursor_time[0] <= high
    assert high == pytest.approx(1500.0 + 0.2) and high - low <= 10 + 0.4 + 1e-9
