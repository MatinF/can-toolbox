"""Hardware configuration for a live capture: validation, python-can arguments, driver errors, detection."""

from __future__ import annotations

import subprocess
import sys

import can
import pytest

from can_toolbox.canlog import live
from can_toolbox.canlog.live import CaptureError, HardwareChannel, HardwareConfig, bus_kwargs


def _channel(**changes) -> HardwareChannel:
    base = {"app_channel": 1, "interface": "vector", "channel": "0"}
    return HardwareChannel(**{**base, **changes})


def test_the_module_imports_neither_python_can_nor_a_gui():
    code = ("import sys, can_toolbox.canlog.live;"
            "bad=[m for m in ('can','PySide6','numba','cantools','scipy') if m in sys.modules];"
            "sys.exit(1 if bad else 0)")
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


def test_vector_classic_arguments_are_exact():
    assert bus_kwargs(_channel(serial=1234, bitrate=250_000)) == {
        "interface": "vector", "channel": 0, "app_name": "CAN Toolbox", "receive_own_messages": False,
        "listen_only": True, "serial": 1234, "bitrate": 250_000}
    assert bus_kwargs(_channel(channel="3", listen_only=False))["listen_only"] is False
    assert "serial" not in bus_kwargs(_channel())


def test_vector_fd_uses_an_80_mhz_timing():
    arguments = bus_kwargs(_channel(fd=True, bitrate=500_000, data_bitrate=2_000_000))
    assert arguments["fd"] is True and "bitrate" not in arguments
    assert arguments["timing"] == can.BitTimingFd.from_sample_point(
        f_clock=80_000_000, nom_bitrate=500_000, nom_sample_point=80, data_bitrate=2_000_000, data_sample_point=80)


def test_pcan_arguments_listen_only_is_passive():
    assert bus_kwargs(_channel(interface="pcan", channel="PCAN_USBBUS1", bitrate=500_000)) == {
        "interface": "pcan", "channel": "PCAN_USBBUS1", "state": can.BusState.PASSIVE, "bitrate": 500_000}
    assert bus_kwargs(_channel(interface="pcan", channel="PCAN_USBBUS2", listen_only=False))["state"] \
        == can.BusState.ACTIVE
    fd = bus_kwargs(_channel(interface="pcan", channel="PCAN_USBBUS1", fd=True, data_bitrate=2_000_000))
    assert "timing" in fd and "bitrate" not in fd


def test_virtual_arguments():
    assert bus_kwargs(_channel(interface="virtual", channel="demo")) == {
        "interface": "virtual", "channel": "demo", "receive_own_messages": False}


def test_problems_name_every_reason():
    ok = HardwareConfig((_channel(), _channel(app_channel=2, channel="1")))
    assert ok.problems() == []
    assert HardwareConfig().problems()
    duplicate = HardwareConfig((_channel(), _channel(channel="1")))
    assert any("CAN 1 is used more than once" in text for text in duplicate.problems())
    same_hardware = HardwareConfig((_channel(), _channel(app_channel=2)))
    assert any("more than once" in text for text in same_hardware.problems())
    mixed = HardwareConfig((_channel(), _channel(app_channel=2, interface="pcan", channel="PCAN_USBBUS1")))
    assert any("one kind of interface" in text for text in mixed.problems())
    assert any("PCAN supports only" in text for text in
               HardwareConfig((_channel(interface="pcan", channel="PCAN_USBBUS1", bitrate=300_000),)).problems())
    assert any("data bitrate" in text for text in HardwareConfig((_channel(fd=True),)).problems())
    assert any("bitrate must be positive" in text for text in HardwareConfig((_channel(bitrate=0),)).problems())
    assert any("a number" in text for text in HardwareConfig((_channel(channel="PCAN_USBBUS1"),)).problems())
    assert any("unknown interface" in text for text in HardwareConfig((_channel(interface="socketcan"),)).problems())
    assert any("not a PCAN channel name" in text for text in
               HardwareConfig((_channel(interface="pcan", channel="USB1"),)).problems())
    assert HardwareConfig((_channel(interface="pcan", channel="PCAN_USBBUS16"),)).problems() == []


def test_a_vector_serial_of_zero_is_a_serial():
    detected = live._detected("vector", {"channel": 1, "serial": 0, "supports_fd": False})
    assert detected.serial == 0 and "serial 0" in detected.label


def test_json_round_trip_and_errors():
    config = HardwareConfig((_channel(serial=7, fd=True, data_bitrate=2_000_000), _channel(app_channel=3, channel="2")))
    assert HardwareConfig.from_json(config.to_json()) == config
    with pytest.raises(ValueError, match="version"):
        HardwareConfig.from_json('{"version": 2, "channels": []}')
    with pytest.raises(ValueError, match="not valid JSON"):
        HardwareConfig.from_json("{")
    with pytest.raises(ValueError, match="Unknown channel setting"):
        HardwareConfig.from_json('{"version": 1, "channels": [{"app_channel": 1, "interface": "vector", '
                                 '"channel": "0", "speed": 1}]}')


@pytest.mark.parametrize("error, kind", [
    (can.CanInterfaceNotImplementedError("The Vector API has not been loaded"), "driver_missing"),
    (OSError("PCANBasic library not found"), "driver_missing"),
    (can.CanInitializationError("channel not found", error_code=129), "device_not_found"),
    (can.CanInitializationError("something else"), "init_failed"),
    (PermissionError("denied"), "init_failed"),
    (KeyError("PCAN_USBBUS99"), "init_failed"),
    (ValueError("bad timing"), "init_failed"),
])
def test_open_bus_maps_driver_errors(monkeypatch, error, kind):
    def broken(**_):
        raise error

    monkeypatch.setattr(can, "Bus", broken)
    with pytest.raises(CaptureError) as caught:
        live._open_bus({"interface": "vector", "channel": 0})
    assert caught.value.kind == kind
    if kind == "driver_missing":
        assert "driver" in str(caught.value).lower()


def test_detection_reports_a_missing_driver_as_a_problem_not_an_empty_list(monkeypatch):
    def configs(interfaces=None, **_):
        return {"vector": [{"interface": "vector", "channel": 0, "serial_number": 99, "supports_fd": True,
                            "name": "VN1640A"}],
                "pcan": [{"interface": "pcan", "channel": "PCAN_USBBUS1", "supports_fd": False,
                          "device_name": "PCAN-USB", "channel_condition": 2},
                         {"interface": "pcan", "channel": "PCAN_USBBUS2", "supports_fd": True,
                          "device_name": "PCAN-USB FD", "channel_condition": 1}]}[interfaces[0]]

    monkeypatch.setattr(can, "detect_available_configs", configs)
    monkeypatch.setattr(live, "_detect_one", lambda name: [live._detected(name, c) for c in configs([name])])
    found, problems = live.detect_channels(("vector", "pcan"))
    assert problems == {}
    assert [(d.interface, d.channel, d.serial, d.supports_fd, d.available) for d in found] == [
        ("vector", "0", 99, True, True), ("pcan", "PCAN_USBBUS1", None, False, False),
        ("pcan", "PCAN_USBBUS2", None, True, True)]

    def missing(name):
        raise CaptureError("driver_missing", "The Vector XL driver (vxlapi64.dll) was not found.")

    monkeypatch.setattr(live, "_detect_one", missing)
    found, problems = live.detect_channels(("vector",))
    assert found == [] and "vxlapi64" in problems["vector"]

    def broken(name):
        raise RuntimeError("boom")

    monkeypatch.setattr(live, "_detect_one", broken)
    assert "RuntimeError: boom" in live.detect_channels(("pcan",))[1]["pcan"]


def test_detection_gives_up_on_a_driver_that_does_not_answer(monkeypatch):
    import threading

    gate = threading.Event()
    monkeypatch.setattr(live, "_detect_one", lambda name: gate.wait(5) or [])
    found, problems = live.detect_channels(("pcan",), timeout=0.05)
    gate.set()
    assert found == [] and "did not answer" in problems["pcan"]


def test_opening_a_channel_turns_argument_errors_into_a_capture_error():
    bad = _channel(fd=True, data_bitrate=None, interface="pcan", channel="PCAN_USBBUS1")
    with pytest.raises(CaptureError) as caught:
        live._open_channel(bad)
    assert caught.value.kind == "init_failed" and "CAN 1" in str(caught.value)
