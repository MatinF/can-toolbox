"""Stored Y ranges: Auto/Fixed per signal or one-lane group, Store/Restore, Default All Y, Fit Y."""
# ruff: noqa: F811 - the window fixtures are imported from test_graph_view and requested by name

from __future__ import annotations

import pytest

pytest.importorskip("PySide6.QtCore")
from PySide6.QtWidgets import QApplication, QMenu  # noqa: E402

from can_toolbox.canlog.workspace import YRange  # noqa: E402
from tests.test_graph_view import (  # noqa: E402, F401 - fixtures
    GEAR,
    RPM,
    _one_lane_group,
    _plot,
    app,
    legacy,
    long_log,
    settings,
    window,
)

pytestmark = pytest.mark.gui


def _lane_y(window, owner):
    low, high = window.graph.lane_view_y(owner)
    return round(low, 6), round(high, 6)


def _menu_actions(window, owner):
    """The Y Range commands of ``owner`` by their English text."""
    from can_toolbox.ui.logview.signal_panel import build_y_range_menu

    menu = QMenu()
    build_y_range_menu(menu, owner, window.signals, window.graph, window._binder)
    return menu, {action.text(): action for action in menu.actions() if action.text()}


def test_a_fixed_range_shows_exactly_low_to_high_and_fit_y_leaves_it_alone(window):
    _plot(window, RPM, GEAR)
    rpm, gear = window.signals.entries()
    window.signals.set_y_range(rpm, YRange("fixed", 10.0, 20.0))
    QApplication.processEvents()
    assert _lane_y(window, rpm) == (10.0, 20.0)
    window.graph.fit_y()
    assert _lane_y(window, rpm) == (10.0, 20.0)  # fixed: untouched
    assert _lane_y(window, gear) != (10.0, 20.0)  # automatic lanes still fit
    window.graph.fit_y(include_fixed=True)
    assert _lane_y(window, rpm) != (10.0, 20.0)


def test_fit_y_including_fixed_fits_one_lane_only(window):
    _plot(window, RPM, GEAR)
    rpm, gear = window.signals.entries()
    window.signals.set_y_range(rpm, YRange("fixed", -1000.0, 1000.0))
    window.signals.set_y_range(gear, YRange("fixed", -1000.0, 1000.0))
    QApplication.processEvents()
    _menu, actions = _menu_actions(window, rpm)
    actions["Fit Y Including Fixed"].trigger()
    assert _lane_y(window, rpm) != (-1000.0, 1000.0)
    assert _lane_y(window, gear) == (-1000.0, 1000.0)
    assert window.signals.entries()[0].y_range.mode == "fixed"  # fitting does not change the stored mode


def test_store_current_scaling_keeps_the_view_after_a_manual_zoom(window):
    _plot(window, RPM)
    (rpm,) = window.signals.entries()
    window.graph._order[0].plot.setYRange(2.0, 7.0, padding=0)
    _menu, actions = _menu_actions(window, rpm)
    actions["Store Current Scaling"].trigger()
    QApplication.processEvents()
    assert rpm.y_range == YRange("fixed", 2.0, 7.0)
    assert _lane_y(window, rpm) == (2.0, 7.0)


def test_restore_brings_the_stored_range_back_after_a_y_zoom(window):
    _plot(window, RPM)
    (rpm,) = window.signals.entries()
    window.signals.set_y_range(rpm, YRange("fixed", 3.0, 9.0))
    QApplication.processEvents()
    window.graph._order[0].plot.setYRange(0.0, 100.0, padding=0)
    _menu, actions = _menu_actions(window, rpm)
    assert actions["Restore"].isEnabled()
    window.graph._order[0].plot.setYRange(0.0, 100.0, padding=0)
    actions["Restore"].trigger()
    QApplication.processEvents()
    assert rpm.y_range == YRange("fixed", 3.0, 9.0)
    assert _lane_y(window, rpm) == (3.0, 9.0)


def test_restore_is_off_until_a_range_was_stored(window):
    _plot(window, RPM)
    (rpm,) = window.signals.entries()
    _menu, actions = _menu_actions(window, rpm)
    assert not actions["Restore"].isEnabled()
    assert actions["Auto"].isChecked() and not actions["Fixed…"].isChecked()


def test_default_all_y_goes_back_to_auto_but_keeps_the_stored_range(window):
    _plot(window, RPM, GEAR)
    rpm, gear = window.signals.entries()
    window.signals.set_y_range(rpm, YRange("fixed", 5.0, 6.0))
    window.signals.set_y_range(gear, YRange("fixed", 0.0, 1.0))
    window.default_all_y_action.trigger()
    QApplication.processEvents()
    assert rpm.y_range == YRange("auto", 5.0, 6.0) and gear.y_range == YRange("auto", 0.0, 1.0)
    assert _lane_y(window, rpm) != (5.0, 6.0)  # follows the data again
    _menu, actions = _menu_actions(window, rpm)
    assert actions["Restore"].isEnabled()


def test_auto_undoes_a_manual_y_zoom(window):
    _plot(window, RPM)
    (rpm,) = window.signals.entries()
    window.graph._order[0].plot.setYRange(-500.0, 500.0, padding=0)
    _menu, actions = _menu_actions(window, rpm)
    actions["Auto"].trigger()
    assert _lane_y(window, rpm) != (-500.0, 500.0)


def test_fixed_asks_for_the_range_and_a_cancel_changes_nothing(window, monkeypatch):
    from can_toolbox.ui.logview import signal_panel

    _plot(window, RPM)
    (rpm,) = window.signals.entries()
    asked = []
    monkeypatch.setattr(signal_panel, "_ask_y_range", lambda parent, binder, low, high: asked.append((low, high)))
    _menu, actions = _menu_actions(window, rpm)
    actions["Fixed…"].trigger()
    assert rpm.y_range == YRange() and asked and asked[0][0] is not None  # offered the current view
    monkeypatch.setattr(signal_panel, "_ask_y_range", lambda *args: (1.5, 4.5))
    actions["Fixed…"].trigger()
    QApplication.processEvents()
    assert rpm.y_range == YRange("fixed", 1.5, 4.5) and _lane_y(window, rpm) == (1.5, 4.5)


def test_the_dialog_rejects_a_minimum_that_is_not_below_the_maximum(app, window):
    from can_toolbox.ui.logview.dialogs import YRangeDialog

    dialog = YRangeDialog(window, window._binder, 1.0, 2.0)
    for low, high in (("5", "5"), ("6", "5"), ("a", "5"), ("", ""), ("nan", "5"), ("0", "inf")):
        dialog.low_input.setText(low)
        dialog.high_input.setText(high)
        dialog._accept()
        assert dialog.result() == 0 and dialog.error_label.text(), (low, high)
    dialog.low_input.setText("-2.5")
    dialog.high_input.setText("40")
    dialog._accept()
    assert dialog.values() == (-2.5, 40.0)
    dialog.deleteLater()


def test_a_one_lane_group_uses_the_range_of_the_group(window):
    group = _one_lane_group(window, RPM, GEAR)
    window.signals.set_y_range(group, YRange("fixed", 0.0, 50.0))
    # A signal's own range is ignored while its group draws one lane.
    window.signals.entries()[0].y_range = YRange("fixed", 1.0, 2.0)
    window.signals.changed.emit()
    QApplication.processEvents()
    assert _lane_y(window, group) == (0.0, 50.0)
    _menu, actions = _menu_actions(window, group)
    assert actions["Fixed…"].isChecked()


def test_the_signal_list_offers_y_range_for_one_signal_or_one_lane_group_only(window):
    _plot(window, RPM, GEAR)
    panel = window.signal_panel
    rpm, gear = window.signals.entries()
    assert panel._y_range_owner([rpm], []) is rpm
    assert panel._y_range_owner([rpm, gear], []) is None
    group = window.signals.new_group("G")
    assert panel._y_range_owner([], [group]) is None  # separate lanes: no lane of its own
    from can_toolbox.canlog.workspace import LAYOUT_ONE_LANE

    window.signals.set_layout(group, LAYOUT_ONE_LANE)
    assert panel._y_range_owner([], [group]) is group
    window.signals.move([rpm], group)
    assert panel._y_range_owner([rpm], []) is None  # drawn in the group's lane


def test_a_right_click_in_a_lane_opens_the_menu_of_that_lane(window):
    _plot(window, RPM)
    (rpm,) = window.signals.entries()
    seen = []
    window._exec_lane_menu = lambda menu, point: seen.append(([a.text() for a in menu.actions()], point))
    window.graph._order[0].plot.vb.raiseContextMenu(_FakeClick())
    assert seen and "Store Current Scaling" in seen[0][0] and "Fit Y Including Fixed" in seen[0][0]
    assert rpm.y_range == YRange()


def test_the_workspace_keeps_the_mode_and_the_range(window, tmp_path):
    from can_toolbox.canlog.workspace import load_workspace

    _plot(window, RPM, GEAR)
    rpm, gear = window.signals.entries()
    window.signals.set_y_range(rpm, YRange("fixed", 1.0, 3.0))
    window.signals.set_y_range(gear, YRange("auto", 0.0, 7.0))
    path = tmp_path / "w.cantoolbox.json"
    window.save_workspace(path)
    loaded = load_workspace(path)
    assert [signal.y_range for signal in loaded.graphics[0].signals] == [YRange("fixed", 1.0, 3.0), YRange("auto", 0.0, 7.0)]


class _FakeClick:
    """What ``raiseContextMenu`` needs from a mouse event."""

    def screenPos(self):
        from PySide6.QtCore import QPointF

        return QPointF(10.0, 20.0)
