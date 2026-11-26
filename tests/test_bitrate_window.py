# ruff: noqa: F811  (fixtures imported from test_logview_window)
"""Bitrates in the window: from the DBC or typed in, the dialog, Log Info notes and workspaces."""

from __future__ import annotations

import json

import pytest

pytest.importorskip("PySide6")

from can_toolbox.canlog.bitrate import Bitrate  # noqa: E402
from tests.test_logview_window import (  # noqa: E402, F401  (fixtures)
    MainWindow,
    QSettings,
    _load,
    app,
    legacy,
    log_files,
    settings,
    wait_until,
)

pytestmark = pytest.mark.gui

_DBC = """VERSION ""
NS_ :
 BA_DEF_
 BA_
BS_:
BU_: ECU
BO_ 256 Engine: 8 ECU
 SG_ Rpm : 0|16@1+ (0.25,0) [0|16383] "rpm" ECU
BA_DEF_ "Baudrate" INT 0 1000000;
BA_DEF_ "BaudrateCANFD" INT 0 16000000;
BA_ "Baudrate" {baudrate};
BA_ "BaudrateCANFD" 2000000;
"""


def _window(app, settings, legacy, tmp_path, log_files, baudrate=500_000, name="bus.dbc"):
    dbc = tmp_path / name
    dbc.write_text(_DBC.format(baudrate=baudrate), encoding="ascii")
    settings.setValue("logview/dbc_assignments", json.dumps([[str(dbc), 0]]))
    viewer = MainWindow(settings, legacy=legacy)
    _load(viewer, log_files[0])
    return viewer


def _close(app, viewer):
    viewer.wait_for_workers()
    viewer.close()
    viewer.deleteLater()
    app.processEvents()


def test_the_dbc_gives_the_bitrate_of_every_channel_and_the_user_wins(app, settings, legacy, tmp_path, log_files):
    viewer = _window(app, settings, legacy, tmp_path, log_files)
    try:
        channels = viewer.bus_channels()
        assert 1 in channels and 2 in channels
        effective = viewer.effective_bitrates()
        assert effective[1] == Bitrate(500_000, 2_000_000, "bus.dbc") and effective[2] == effective[1]
        assert 0 not in effective  # "no channel" is never guessed
        viewer.set_bitrates({1: Bitrate(250_000)})
        effective = viewer.effective_bitrates()
        # The empty Data cell keeps the DBC's data rate; the nominal one is the typed one.
        assert effective[1] == Bitrate(250_000, 2_000_000) and effective[2].origin == "bus.dbc"
        viewer.set_bitrates({})  # the dialog cleared channel 1's cells: the DBC applies again
        assert viewer.effective_bitrates()[1].origin == "bus.dbc"
    finally:
        _close(app, viewer)


def test_a_bitrate_the_dbc_got_wrong_is_explained_in_log_info(app, settings, legacy, tmp_path, log_files):
    viewer = _window(app, settings, legacy, tmp_path, log_files, baudrate=500, name="body.dbc")
    try:
        text = viewer.info.toPlainText()
        assert "[!] body.dbc: Baudrate 500 is outside 10000-1000000 bit/s; enter it in Measurement → Bitrates…" in text
        assert viewer.effective_bitrates() == {}
    finally:
        _close(app, viewer)


def test_the_dialog_takes_kbit_s_and_an_empty_cell_means_the_dbc(app, settings, legacy, tmp_path, log_files):
    from can_toolbox.ui.logview.bitrate_dialog import BitrateDialog

    viewer = _window(app, settings, legacy, tmp_path, log_files)
    try:
        channels = viewer.bus_channels()
        declared = viewer.effective_bitrates()
        dialog = BitrateDialog(viewer, viewer._binder, channels, {2: Bitrate(1_000_000)}, declared)
        row = channels.index(1)
        assert dialog.nominal_inputs[1].placeholderText() == "500"  # what the DBC says
        assert dialog.table.item(row, 3).text() == "bus.dbc"
        assert dialog.nominal_inputs[2].text() == "1000" and dialog.table.item(channels.index(2), 3).text() == "user"
        dialog.nominal_inputs[1].setText("250")
        dialog.data_inputs[1].setText("2000")
        dialog.nominal_inputs[2].setText("")
        dialog._accept()
        assert dialog.bitrates() == {1: Bitrate(250_000, 2_000_000)}
        dialog.deleteLater()
    finally:
        _close(app, viewer)


def test_the_dialog_keeps_a_wrong_entry_open_with_a_message(app, settings, legacy, tmp_path, log_files):
    from can_toolbox.ui.logview.bitrate_dialog import BitrateDialog

    viewer = _window(app, settings, legacy, tmp_path, log_files)
    try:
        dialog = BitrateDialog(viewer, viewer._binder, [1], {}, {})
        for nominal, data in (("5", ""), ("2000", ""), ("abc", ""), ("", "2000"), ("500", "250"), ("500", "20000")):
            dialog.error_label.clear()
            dialog.nominal_inputs[1].setText(nominal)
            dialog.data_inputs[1].setText(data)
            dialog._accept()
            assert dialog.result() == 0 and dialog.error_label.text(), (nominal, data)
        dialog.nominal_inputs[1].setText("83,333")  # a decimal comma is fine
        dialog.data_inputs[1].setText("")
        dialog._accept()
        assert dialog.bitrates() == {1: Bitrate(83_333)}
        dialog.deleteLater()
    finally:
        _close(app, viewer)


def test_the_channel_dialog_offers_the_bitrates_button(app, settings, legacy, tmp_path, log_files):
    from can_toolbox.ui.logview.dialogs import ChannelDialog

    viewer = _window(app, settings, legacy, tmp_path, log_files)
    try:
        opened = []
        dialog = ChannelDialog(viewer, viewer._binder, "x.blf", {1: 3}, None, None, None,
                               on_bitrates=lambda: opened.append(True))
        dialog.bitrates_button.click()
        assert opened == [True]
        assert ChannelDialog(viewer, viewer._binder, "x.blf", {1: 3}, None, None).bitrates_button is None
    finally:
        _close(app, viewer)


def test_bitrates_are_saved_in_the_workspace_and_new_workspace_clears_them(app, settings, legacy, tmp_path,
                                                                           log_files):
    from can_toolbox.canlog.workspace import load_workspace

    viewer = _window(app, settings, legacy, tmp_path, log_files)
    other = None
    try:
        viewer.set_bitrates({1: Bitrate(250_000, 4_000_000)})
        assert viewer.current_workspace().bitrates == ((1, Bitrate(250_000, 4_000_000)),)
        path = tmp_path / "b.cantoolbox.json"
        viewer.save_workspace(path)
        assert load_workspace(path).bitrates == ((1, Bitrate(250_000, 4_000_000)),)

        other = MainWindow(QSettings(str(tmp_path / "other.ini"), QSettings.Format.IniFormat), legacy=legacy)
        other.open_workspace(path)
        wait_until(lambda: other.view is not None and not other.is_busy() and not other.is_decoding())
        assert other.bitrates == {1: Bitrate(250_000, 4_000_000)}
        other.new_workspace()
        assert other.bitrates == {}
    finally:
        _close(app, viewer)
        if other is not None:
            _close(app, other)


def test_a_bus_load_decoded_under_the_old_bitrates_is_dropped(app, settings, legacy, tmp_path, log_files):
    from can_toolbox.canlog.refs import bus_load_ref

    viewer = _window(app, settings, legacy, tmp_path, log_files)
    try:
        ref = bus_load_ref(1)
        source = viewer.source
        generation = source.bitrate_generation
        stale = source.series(ref)
        viewer.set_bitrates({1: Bitrate(250_000)})
        assert source.bitrate_generation == generation + 1
        # A batch that started before the change lands now: its bus load is not kept.
        viewer._on_decoded(viewer.logs.current, source, generation, {ref: stale}, {})
        assert ref not in viewer.logs.current.series
        viewer._on_decoded(viewer.logs.current, source, source.bitrate_generation, {ref: stale}, {})
        assert viewer.logs.current.series[ref] is stale
    finally:
        _close(app, viewer)


def test_a_huge_number_in_the_dialog_is_an_error_not_an_exception(app, settings, legacy, tmp_path, log_files):
    from can_toolbox.ui.logview.bitrate_dialog import BitrateDialog

    viewer = _window(app, settings, legacy, tmp_path, log_files)
    try:
        dialog = BitrateDialog(viewer, viewer._binder, [1], {}, {})
        dialog.nominal_inputs[1].setText("1e306")
        dialog._accept()
        assert dialog.result() == 0 and dialog.error_label.text()
        dialog.deleteLater()
    finally:
        _close(app, viewer)


def test_a_data_rate_typed_alone_takes_the_nominal_rate_of_the_dbc(app, settings, legacy, tmp_path, log_files):
    from can_toolbox.ui.logview.bitrate_dialog import BitrateDialog

    viewer = _window(app, settings, legacy, tmp_path, log_files)
    try:
        declared = viewer.effective_bitrates()
        dialog = BitrateDialog(viewer, viewer._binder, [1], {}, declared)
        dialog.data_inputs[1].setText("4000")
        dialog._accept()
        assert dialog.bitrates() == {1: Bitrate(500_000, 4_000_000)}
        dialog.deleteLater()
    finally:
        _close(app, viewer)
