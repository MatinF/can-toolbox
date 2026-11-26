"""The bus load as a signal of a SignalSource (Qt-free): catalog, has_signal and the series."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from can_toolbox.canlog.bitrate import Bitrate
from can_toolbox.canlog.busstats import BusLoadError, frame_seconds
from can_toolbox.canlog.reader import LogFile
from can_toolbox.canlog.refs import BUS_KEY, BUS_LOAD_SIGNAL, BUS_MESSAGE, SignalRef, bus_load_ref
from can_toolbox.canlog.signals import SignalSource
from can_toolbox.canlog.table import FLAG_BRS, FLAG_FD, FrameTable
from can_toolbox.canlog.view import LogView


def _table(frames) -> FrameTable:
    """``frames``: (channel, flags, time_ns)."""
    count = len(frames)
    return FrameTable(
        time_ns=np.array([item[2] for item in frames], np.int64),
        arbitration_id=np.full(count, 0x123, np.uint32),
        channel=np.array([item[0] for item in frames], np.uint16),
        dlc=np.full(count, 8, np.uint8),
        flags=np.array([item[1] for item in frames], np.uint8),
        offsets=np.arange(count + 1, dtype=np.int64) * 8,
        payload=np.arange(count * 8, dtype=np.uint8),
    )


def _view(frames) -> LogView:
    return LogView(LogFile(Path("bus.blf"), _table(frames), "BLF"))


def _traffic():
    return [(1 + index % 2, 0, index * 5_000_000) for index in range(400)]


def test_the_ref_is_a_bus_signal_that_no_message_can_have():
    ref = bus_load_ref(2)
    assert ref == SignalRef(2, BUS_KEY, BUS_MESSAGE, BUS_LOAD_SIGNAL) and BUS_KEY < 0
    assert ref.label == "Bus load (Bus, CAN 2)"


def test_the_catalog_offers_the_bus_load_only_for_channels_with_a_bitrate():
    view = _view(_traffic())
    assert SignalSource(view).catalog() == []
    source = SignalSource(view, {1: Bitrate(500_000), 3: Bitrate(500_000)})
    (entry,) = source.catalog()  # channel 3 has a bitrate but no frames
    assert (entry.channel, entry.key, entry.message, entry.signals, entry.frames) == (1, BUS_KEY, "Bus", ("Bus load",), 200)


def test_has_signal_needs_a_bitrate_and_frames():
    source = SignalSource(_view(_traffic()), {1: Bitrate(500_000)})
    assert source.has_signal(bus_load_ref(1))
    assert not source.has_signal(bus_load_ref(2))  # frames, no bitrate
    assert not source.has_signal(bus_load_ref(3))  # neither
    assert not source.has_signal(SignalRef(1, BUS_KEY, "Bus", "Other"))
    source.bitrates = {}
    assert not source.has_signal(bus_load_ref(1))


def test_the_series_area_is_the_bus_time_and_its_shape_follows_the_signal_contract():
    view = _view(_traffic())
    source = SignalSource(view, {1: Bitrate(500_000)})
    series = source.series(bus_load_ref(1))
    assert series.unit == "%" and series.period is None and (series.minimum, series.maximum) == (0.0, 100.0)
    assert series.time[0] == 0.0 and series.time[1] == pytest.approx(0.1)
    on_bus = view.frames.channel == 1
    seconds = frame_seconds(view.frames, {1: Bitrate(500_000)})[on_bus].sum()
    assert float(np.sum(series.values)) / 100.0 * 0.1 == pytest.approx(float(seconds), rel=1e-9)
    assert series.value_at(0.05) == pytest.approx(float(series.values[0]))
    assert source.series(bus_load_ref(1)).values.tolist() == series.values.tolist()  # deterministic


def test_a_channel_without_a_bitrate_or_frames_is_a_key_error_with_the_reason():
    source = SignalSource(_view(_traffic()), {1: Bitrate(500_000)})
    with pytest.raises(KeyError, match="no bitrate"):
        source.series(bus_load_ref(2))
    with pytest.raises(KeyError, match="no frames"):
        SignalSource(_view(_traffic()), {5: Bitrate(500_000)}).series(bus_load_ref(5))
    with pytest.raises(KeyError):
        source.series(SignalRef(1, BUS_KEY, "Bus", "Nope"))


def test_can_fd_brs_frames_without_a_data_bitrate_are_an_error_not_a_zero():
    view = _view([(1, FLAG_FD | FLAG_BRS, index * 1_000_000) for index in range(10)])
    with pytest.raises(BusLoadError, match="data bitrate"):
        SignalSource(view, {1: Bitrate(500_000)}).series(bus_load_ref(1))
    assert SignalSource(view, {1: Bitrate(500_000, 2_000_000)}).series(bus_load_ref(1)).values.max() > 0


def test_a_dbc_message_is_unaffected_and_the_bus_ref_is_not_a_dbc_signal():
    source = SignalSource(_view(_traffic()), {1: Bitrate(500_000)})
    with pytest.raises(KeyError):
        source.frame_values(bus_load_ref(1))  # a condition cannot name the bus load
