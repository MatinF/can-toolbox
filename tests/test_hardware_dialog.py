# ruff: noqa: F811  (fixtures imported from test_logview_window)
"""Measurement → Hardware Configuration…: the table, validation, scanning and the stored settings."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QMainWindow  # noqa: E402

from can_toolbox.canlog.live import DetectedChannel, HardwareChannel, HardwareConfig  # noqa: E402
from can_toolbox.ui.logview.hardware_dialog import HardwareDialog  # noqa: E402
from can_toolbox.ui.widgets import TextBinder  # noqa: E402
from tests.test_logview_window import MainWindow, app, legacy, settings, wait_until  # noqa: E402, F401

pytestmark = pytest.mark.gui


@pytest.fixture(autouse=True)
def _no_widgets_left_behind(app):
    """Delete the windows and dialogs a test made: top-level widgets that outlive it slow every later theme change
    (it restyles them all), and a window destroyed while its warm-up thread runs aborts the process."""
    before = set(QApplication.topLevelWidgets())
    yield
    for widget in set(QApplication.topLevelWidgets()) - before:
        if not isinstance(widget, (QMainWindow, QDialog)) or widget.parent() is not None:
            continue  # a menu, a popup or a part a window owns: the window deletes it
        if hasattr(widget, "wait_for_workers"):  # a window's kernel warm-up must end before it is destroyed
            widget.wait_for_workers()
        widget.close()
        widget.deleteLater()
    QApplication.processEvents()


def _dialog(config=HardwareConfig(), folder="C:/captures", **kwargs):
    return HardwareDialog(None, TextBinder("en"), config, folder, **kwargs)


def _ok(dialog) -> bool:
    return dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).isEnabled()


def test_an_empty_configuration_cannot_be_accepted(app):
    dialog = _dialog()
    assert not _ok(dialog) and "No channel" in dialog.problem_label.text()
    dialog.add_button.click()
    assert dialog.table.rowCount() == 1 and _ok(dialog) and not dialog.problem_label.text()


def test_the_table_round_trips_a_configuration(app):
    config = HardwareConfig((
        HardwareChannel(1, "vector", "0", serial=12345, bitrate=500_000, fd=True, data_bitrate=2_000_000,
                        sample_point=0.75, data_sample_point=0.7, app_name="Mine"),
        HardwareChannel(2, "vector", "1", serial=12345, bitrate=250_000),
    ))
    dialog = _dialog(config)
    assert dialog.config() == config and _ok(dialog)
    dialog.table.selectRow(0)
    dialog.remove_button.click()
    assert dialog.config().channels == config.channels[1:]


def test_a_problem_is_shown_and_disables_ok(app):
    dialog = _dialog(HardwareConfig((HardwareChannel(1, "pcan", "PCAN_USBBUS1", bitrate=500_000),)))
    assert _ok(dialog)
    dialog.table.cellWidget(0, 4).setText("123")  # PCAN knows a fixed set of bitrates
    assert not _ok(dialog) and "PCAN supports only" in dialog.problem_label.text()
    dialog.table.cellWidget(0, 4).setText("500")
    dialog.add_button.click()  # the second row takes the next channel; typing the first one's name clashes
    assert _ok(dialog) and dialog.table.cellWidget(1, 2).text() == "PCAN_USBBUS2"
    dialog.table.cellWidget(1, 2).setText("PCAN_USBBUS1")
    assert not _ok(dialog) and "more than once" in dialog.problem_label.text()
    dialog.folder_input.setText("")
    assert "folder" in dialog.problem_label.text()


def test_can_fd_enables_the_data_bitrate_and_requires_it(app):
    dialog = _dialog(HardwareConfig((HardwareChannel(1, "vector", "0", serial=1),)))
    fd, data = dialog.table.cellWidget(0, 5), dialog.table.cellWidget(0, 6)
    assert not data.isEnabled()
    fd.setChecked(True)
    assert data.isEnabled() and not _ok(dialog) and "data bitrate" in dialog.problem_label.text()
    data.setText("2000")
    assert _ok(dialog) and dialog.config().channels[0].data_bitrate == 2_000_000


def test_the_virtual_interface_is_offered_only_when_allowed(app):
    assert [dialog.table.cellWidget(0, 1).count()
            for dialog in (_dialog(HardwareConfig((HardwareChannel(1, "vector", "0"),))),
                           _dialog(HardwareConfig((HardwareChannel(1, "vector", "0"),)), allow_virtual=True))] == [2, 3]


def test_scan_lists_channels_and_a_double_click_adds_one(app, monkeypatch):
    found = [DetectedChannel("vector", "0", 4711, "VN1640A channel 0 (serial 4711)", True),
             DetectedChannel("vector", "1", 4711, "VN1640A channel 1 (serial 4711)", True),
             DetectedChannel("pcan", "PCAN_USBBUS1", None, "PCAN-USB (PCAN_USBBUS1)", False, available=False)]
    monkeypatch.setattr("can_toolbox.canlog.live.detect_channels", lambda interfaces: (found, {}))
    dialog = _dialog()
    dialog.scan_button.click()
    wait_until(lambda: dialog.scan_button.isEnabled() and dialog.detected.count() == 3)
    assert "CAN FD" in dialog.detected.item(0).text() and "in use" in dialog.detected.item(2).text()
    dialog._use_detected(dialog.detected.item(1))
    channel = dialog.config().channels[0]
    assert (channel.app_channel, channel.interface, channel.channel, channel.serial, channel.fd) == (
        1, "vector", "1", 4711, True)
    assert channel.data_bitrate == 2_000_000


def test_scan_reports_a_missing_driver_per_interface(app, monkeypatch):
    monkeypatch.setattr("can_toolbox.canlog.live.detect_channels",
                        lambda interfaces: ([], {"vector": "The Vector XL driver (vxlapi64.dll) was not found."}))
    dialog = _dialog()
    dialog.scan_button.click()
    wait_until(lambda: dialog.scan_button.isEnabled() and "vxlapi64" in dialog.scan_label.text())
    assert dialog.scan_label.text().startswith("Vector:") and dialog.detected.count() == 0


def test_the_window_keeps_the_configuration_in_its_settings(app, settings, legacy, tmp_path, monkeypatch):
    window = MainWindow(settings, legacy=legacy)
    assert window.hardware_config() == HardwareConfig() and window.capture_folder().endswith("Captures")
    config = HardwareConfig((HardwareChannel(1, "pcan", "PCAN_USBBUS1"),))
    window.set_hardware(config, str(tmp_path))
    other = MainWindow(settings, legacy=legacy)
    assert other.hardware_config() == config and other.capture_folder() == str(tmp_path)
    settings.setValue("live/hardware", '{"version": 99}')
    assert other.hardware_config() == HardwareConfig()  # a configuration from another version is ignored, not a crash

    seen = {}

    class _Dialog(HardwareDialog):
        def exec(self):
            seen["rows"] = self.table.rowCount()
            self.folder_input.setText(str(tmp_path / "new"))
            self.add_button.click()
            return 1

    monkeypatch.setattr("can_toolbox.ui.logview.hardware_dialog.HardwareDialog", _Dialog)
    window.set_hardware(config, str(tmp_path))
    window.edit_hardware()
    assert seen["rows"] == 1
    assert len(window.hardware_config().channels) == 2 and window.capture_folder() == str(tmp_path / "new")


@pytest.mark.parametrize("text", [
    '{"version": 1, "channels": [{"app_channel": 1}]}',
    '{"version": 1, "channels": 5}',
    '{"version": 1, "channels": [{"app_channel": "1", "interface": "pcan", "channel": "PCAN_USBBUS1"}]}',
    '{"version": 1, "channels": [{"app_channel": true, "interface": "pcan", "channel": "PCAN_USBBUS1"}]}',
    "not json",
])
def test_a_damaged_stored_configuration_is_reported_not_lost_silently(app, settings, legacy, text):
    window = MainWindow(settings, legacy=legacy)
    settings.setValue("live/hardware", text)
    assert window.hardware_config() == HardwareConfig() and window.hardware_problem()


def test_the_dialog_says_when_the_stored_configuration_will_be_replaced(app, settings, legacy, monkeypatch):
    window = MainWindow(settings, legacy=legacy)
    settings.setValue("live/hardware", '{"version": 99}')
    seen = {}

    class _Dialog(HardwareDialog):
        def exec(self):
            seen["notice"] = self.scan_label.text()
            return 0

    monkeypatch.setattr("can_toolbox.ui.logview.hardware_dialog.HardwareDialog", _Dialog)
    window.edit_hardware()
    assert "cannot be used" in seen["notice"] and "version" in seen["notice"]
    assert settings.value("live/hardware") == '{"version": 99}'  # Cancel keeps it


@pytest.mark.parametrize("text", ["inf", "1e400", "nan", "-5", "abc"])
def test_a_bitrate_that_is_not_a_number_is_a_problem_not_an_exception(app, text):
    dialog = _dialog(HardwareConfig((HardwareChannel(1, "vector", "0"),)))
    dialog.table.cellWidget(0, 4).setText(text)
    assert not _ok(dialog) and dialog.config().channels[0].bitrate <= 0


@pytest.mark.parametrize("serial", ["12a45", "²"])
def test_a_serial_that_is_not_a_number_is_a_problem(app, serial):
    dialog = _dialog(HardwareConfig((HardwareChannel(1, "vector", "0", serial=1),)))
    dialog.table.cellWidget(0, 3).setText(serial)
    assert not _ok(dialog) and "serial" in dialog.problem_label.text()
    assert dialog.config().channels[0].serial is None  # reading the table never raises


def test_closing_the_dialog_during_a_scan_does_not_wait_for_the_driver(app, monkeypatch):
    import threading
    import time

    release = threading.Event()
    monkeypatch.setattr("can_toolbox.canlog.live.detect_channels",
                        lambda interfaces: (release.wait(5) and [], {}))
    dialog = _dialog()
    dialog.scan_button.click()
    started = time.perf_counter()
    dialog.reject()
    assert time.perf_counter() - started < 1.0
    release.set()
    time.sleep(0.3)  # the thread answers a dialog that is gone: nothing listens, nothing fails
    QApplication.processEvents()


def test_there_is_room_for_64_channels_and_no_more(app):
    dialog = _dialog(HardwareConfig(tuple(HardwareChannel(n, "vector", str(n - 1)) for n in range(1, 65))))
    assert dialog.table.rowCount() == 64 and not dialog.add_button.isEnabled()
    dialog.add_button.click()
    dialog._add_row()
    assert dialog.table.rowCount() == 64
    dialog.table.selectRow(0)
    dialog.remove_button.click()
    assert dialog.add_button.isEnabled()
